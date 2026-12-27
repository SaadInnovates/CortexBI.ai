"""Groq implementation of :class:`LLMProvider` (the default provider).

Groq serves open-weight models over an OpenAI-style Chat Completions API.
Constraints this adapter works within (per Groq's docs):

* Structured outputs (``response_format: json_schema``) cannot be combined
  with streaming or tools, so narrative calls are single non-streaming
  requests. Strict, constrained decoding is only offered on some models
  (``STRICT_SCHEMA_MODELS``); other models get JSON-object mode with the schema
  in the prompt, and the caller validates the result either way.
* Tool calls arrive with arguments as a JSON string (streamed as fragments);
  they are parsed here, and invalid JSON is handed to the agent as an input
  that fails validation, so the model sees the error and can retry.
* ``reasoning_effort`` supports low/medium/high; higher levels map to high.
* Free plans have small per-model, per-minute token limits. A 429 that comes
  with a short ``retry-after`` is waited out and retried (before any text has
  streamed, so nothing is shown twice); longer waits fail fast.
* Several keys can be given, comma-separated (``GROQ_API_KEY=gsk_a,gsk_b``). When one
  hits a rate limit, or is rejected, the request moves to the next key at once, and
  later requests keep using the key that worked. Groq counts limits per organisation,
  so this only adds capacity when the keys belong to different organisations.
* Groq checks a request against the per-minute limit as prompt tokens *plus the
  reply space requested* (``max_completion_tokens``). On a small plan a large
  reservation is refused outright (413) however short the real reply would be,
  so with ``tokens_per_minute`` set the reservation is capped to what fits.

The client is created lazily: ``AsyncGroq()`` raises if ``GROQ_API_KEY`` is
unset, and a missing key must degrade the AI features, not crash the API.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import groq

from .llm import (
    Effort,
    LLMError,
    LLMResponse,
    StopReason,
    TextCallback,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
)

DEFAULT_MODEL = "openai/gpt-oss-120b"
STRICT_SCHEMA_MODELS = frozenset({"openai/gpt-oss-120b", "openai/gpt-oss-20b"})
MAX_COMPLETION_TOKENS = 65_536
_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}
_STOP: dict[str, StopReason] = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens"}
_STATE_TAG = "groq"
RATE_LIMIT_RETRIES = 2
MAX_RATE_LIMIT_WAIT = 30.0  # seconds; a longer wait is reported instead of blocking the user
CHARS_PER_TOKEN = 3  # deliberately low (JSON and tool schemas tokenize densely): over-estimates prompts
MIN_REPLY_TOKENS = 1024
TOO_LARGE = (
    "This request is larger than the Groq plan allows per minute. Start a new conversation "
    "(shorter history), wait a minute, or move the Groq account to a higher tier."
)

log = logging.getLogger(__name__)


def split_keys(value: str | None) -> list[str]:
    """``"gsk_a, gsk_b,"`` -> ``["gsk_a", "gsk_b"]``; empty entries and duplicates are dropped."""
    keys = [part.strip() for part in (value or "").split(",")]
    return list(dict.fromkeys(key for key in keys if key))


class GroqProvider:
    name = "groq"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        client: groq.AsyncGroq | None = None,
        api_key: str | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        tokens_per_minute: int | None = None,
        make_client: Callable[[str | None], groq.AsyncGroq] | None = None,
    ) -> None:
        self.model = model
        # One key or several, comma-separated. None: the GROQ_API_KEY environment variable.
        # An injected client (tests) is the only one used.
        env_key = os.environ.get("GROQ_API_KEY") if client is None else None
        self._keys = split_keys(api_key if api_key is not None else env_key)
        self._key = 0  # index of the key in use; stays on the last one that worked
        self._refused: set[int] = set()  # keys whose account Groq refused: skipped from then on
        self._clients: dict[int, groq.AsyncGroq] = {0: client} if client is not None else {}
        self._make_client = make_client or (lambda key: groq.AsyncGroq(api_key=key))
        self._sleep = sleep
        self._tokens_per_minute = tokens_per_minute  # the plan's per-model limit; None: no cap

    @property
    def key_count(self) -> int:
        return max(len(self._keys), 1)

    def _get_client(self) -> groq.AsyncGroq:
        if self._key not in self._clients:
            key = self._keys[self._key] if self._keys else None
            try:
                self._clients[self._key] = self._make_client(key)
            except groq.GroqError as error:
                raise LLMError("Groq credentials are missing (set GROQ_API_KEY)") from error
        return self._clients[self._key]

    def _can_switch(self, switches: int) -> bool:
        """Whether another usable key is left to try for this request (each is tried once)."""
        others = any(i != self._key and i not in self._refused for i in range(self.key_count))
        return others and switches + 1 < self.key_count

    def _next_key(self, reason: str) -> None:
        # Keys are logged by position only, never by value.
        previous = self._key
        for step in range(1, self.key_count):
            if (candidate := (previous + step) % self.key_count) not in self._refused:
                self._key = candidate
                break
        log.warning(
            "Groq key %d of %d %s on %s; switching to key %d",
            previous + 1,
            self.key_count,
            reason,
            self.model,
            self._key + 1,
        )

    async def complete(
        self,
        *,
        system: str,
        turns: Sequence[Turn],
        tools: Sequence[ToolSpec] = (),
        output_schema: dict[str, Any] | None = None,
        effort: Effort = "medium",
        max_tokens: int = 64_000,
        on_text: TextCallback | None = None,
    ) -> LLMResponse:
        messages = [{"role": "system", "content": system}]
        for turn in turns:
            messages.extend(_to_messages(turn))
        params: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": min(max_tokens, MAX_COMPLETION_TOKENS),
        }
        if self.model.startswith("openai/gpt-oss"):
            params["reasoning_effort"] = _EFFORT[effort]
            params["include_reasoning"] = False  # not shown to users and not replayed

        if output_schema is None and tools:
            params["tools"] = [_to_tool(t) for t in tools]
            params["tool_choice"] = "auto"
        if self._tokens_per_minute:
            params["max_completion_tokens"] = self._reply_budget(params, self._tokens_per_minute)
        switches = 0  # moves to another key for this request; each key is tried once
        attempt = 0
        while True:
            streamed = False

            async def tracked(delta: str) -> None:
                nonlocal streamed
                streamed = True
                if on_text is not None:
                    await on_text(delta)

            try:
                return await self._send(params, output_schema, tracked if on_text else None)
            except groq.AuthenticationError as error:
                if self._can_switch(switches):
                    switches += 1
                    self._next_key("was rejected")
                    continue
                raise LLMError("Groq credentials are missing or invalid") from error
            except _AccountRefusedError as refused:
                # Not counted as a switch: the refused key leaves the rotation, so this ends.
                self._refused.add(self._key)
                if not streamed and self._can_switch(0):
                    self._next_key("belongs to an account Groq refused")
                    continue
                raise LLMError("Groq refused this account; check its keys") from refused.error
            except groq.RateLimitError as error:
                if not streamed and self._can_switch(switches):
                    switches += 1
                    self._next_key("hit a rate limit")
                    continue
                wait = _retry_after(error, attempt)
                if streamed or attempt == RATE_LIMIT_RETRIES or wait > MAX_RATE_LIMIT_WAIT:
                    # Logged (provider text stays server-side): tells a per-minute limit from a daily one.
                    log.warning(
                        "Groq rate limit on %s, giving up after %d attempts (retry-after %.1fs): %s",
                        self.model,
                        attempt + 1,
                        wait,
                        _error_message(error),
                    )
                    raise LLMError("Groq rate limit reached; try again shortly") from error
                log.warning("Groq rate limit on %s; retrying in %.1fs", self.model, wait)
                await self._sleep(wait)
                attempt += 1

    def _reply_budget(self, params: dict[str, Any], tokens_per_minute: int) -> int:
        """Largest reply reservation that, with the prompt, fits the per-minute limit."""
        prompt_chars = len(json.dumps(params["messages"], default=str)) + len(
            json.dumps(params.get("tools", []))
        )
        room = tokens_per_minute - prompt_chars // CHARS_PER_TOKEN - 256  # 256: framing overhead
        return int(min(params["max_completion_tokens"], max(MIN_REPLY_TOKENS, room)))

    async def _send(
        self, params: dict[str, Any], output_schema: dict[str, Any] | None, on_text: TextCallback | None
    ) -> LLMResponse:
        """One request; maps every provider failure except rate limits (retried by the caller)."""
        messages = params["messages"]
        try:
            if output_schema is not None:
                return await self._structured(params, output_schema)
            return await self._stream(params, on_text)
        except (groq.RateLimitError, groq.AuthenticationError):
            raise  # handled by the caller, which can move to another key
        except groq.APIStatusError as error:
            if _account_refused(error):
                log.warning("Groq refused the account on %s: %s", self.model, _error_message(error))
                raise _AccountRefusedError(error) from error  # the caller tries the next key
            # The provider's own text can name the account (organisation IDs, plan details): log it,
            # and give callers, which may show the message to end users, only the status and code.
            log.warning(
                "Groq API error %s: %s (messages=%d, prompt_chars=%d, max_completion_tokens=%s)",
                error.status_code,
                _error_message(error),
                len(messages),
                len(json.dumps(params.get("messages", []), default=str))
                + len(json.dumps(params.get("tools", []))),
                params["max_completion_tokens"],
            )
            if error.status_code == 413:
                raise LLMError(TOO_LARGE) from error
            code = _error_code(error)
            raise LLMError(f"Groq API error ({error.status_code}{f', {code}' if code else ''})") from error
        except groq.APIConnectionError as error:
            raise LLMError("Could not reach the Groq API") from error

    async def _structured(self, params: dict[str, Any], schema: dict[str, Any]) -> LLMResponse:
        if self.model in STRICT_SCHEMA_MODELS:
            params["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "strict": True, "schema": schema},
            }
        else:
            params["response_format"] = {"type": "json_object"}
            params["messages"][0]["content"] += (
                "\n\nRespond with one JSON object that matches this JSON schema exactly:\n"
                + json.dumps(schema)
            )
        completion = await self._get_client().chat.completions.create(**params)
        choice = completion.choices[0]
        text = choice.message.content or ""
        return LLMResponse(
            turn=Turn(
                role="assistant", text=text, provider_state=_state({"role": "assistant", "content": text})
            ),
            stop_reason=_STOP.get(str(choice.finish_reason), "other"),
            usage=_usage(completion.model, completion.usage),
            model=completion.model,
        )

    async def _stream(self, params: dict[str, Any], on_text: TextCallback | None) -> LLMResponse:
        stream = await self._get_client().chat.completions.create(**params, stream=True)
        text: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        finish: str | None = None
        usage: Any = None
        model = self.model
        async for chunk in stream:
            model = chunk.model or model
            if chunk.x_groq is not None and chunk.x_groq.usage is not None:
                usage = chunk.x_groq.usage
            elif chunk.usage is not None:
                usage = chunk.usage
            for choice in chunk.choices:
                delta = choice.delta
                if delta.content:
                    text.append(delta.content)
                    if on_text is not None:
                        await on_text(delta.content)
                for fragment in delta.tool_calls or ():
                    call = calls.setdefault(fragment.index, {"id": "", "name": "", "arguments": ""})
                    if fragment.id:
                        call["id"] = fragment.id
                    if fragment.function is not None:
                        call["name"] += fragment.function.name or ""
                        call["arguments"] += fragment.function.arguments or ""
                if choice.finish_reason:
                    finish = choice.finish_reason

        stop = _STOP.get(str(finish), "other")
        tool_calls = tuple(
            ToolCall(id=c["id"], name=c["name"], input=_parse_arguments(c["arguments"]))
            for _, c in sorted(calls.items())
        )
        if stop == "max_tokens" and tool_calls:
            raise LLMError("Tool input was truncated (max_tokens); not executing it")
        content = "".join(text)
        message: dict[str, Any] = {"role": "assistant", "content": content or None}
        if tool_calls:
            message["tool_calls"] = [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": c["arguments"]},
                }
                for _, c in sorted(calls.items())
            ]
        return LLMResponse(
            turn=Turn(role="assistant", text=content, tool_calls=tool_calls, provider_state=_state(message)),
            stop_reason="tool_use" if tool_calls else stop,
            usage=_usage(model, usage),
            model=model,
        )


def _state(message: dict[str, Any]) -> dict[str, Any]:
    return {"provider": _STATE_TAG, "message": message}


def _to_tool(tool: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": tool.name, "description": tool.description, "parameters": tool.input_schema},
    }


def _to_messages(turn: Turn, *, extras: bool = False) -> list[dict[str, Any]]:
    """OpenAI-shaped messages for ``turn``. ``extras`` keeps provider-specific fields on tool
    calls (Gemini's thought signatures); other providers may reject them, so they are dropped."""
    if turn.role == "assistant":
        state = turn.provider_state
        if isinstance(state, dict) and state.get("provider") == _STATE_TAG:
            replay = state["message"]
            if not extras and any("extra_content" in call for call in replay.get("tool_calls") or ()):
                calls = [
                    {k: v for k, v in call.items() if k != "extra_content"} for call in replay["tool_calls"]
                ]
                replay = {**replay, "tool_calls": calls}
            return [replay]
        # History written by another provider: rebuild from the neutral parts.
        message: dict[str, Any] = {"role": "assistant", "content": turn.text or None}
        if turn.tool_calls:
            message["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": json.dumps(c.input)},
                }
                for c in turn.tool_calls
            ]
        return [message]

    messages: list[dict[str, Any]] = [
        {
            "role": "tool",
            "tool_call_id": r.tool_call_id,
            "content": f"Error: {r.content}" if r.is_error else r.content,
        }
        for r in turn.tool_results
    ]
    if turn.text:
        messages.append({"role": "user", "content": turn.text})
    return messages


def _parse_arguments(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        value = None
    # Anything that is not a JSON object fails the tool's input validation downstream,
    # which returns an error result to the model instead of running the tool.
    return value if isinstance(value, dict) else {"_invalid_arguments": raw}


def _usage(model: str, usage: Any) -> Usage:
    if usage is None:
        return Usage(calls=1)
    prompt = int(usage.prompt_tokens or 0)
    details = getattr(usage, "prompt_tokens_details", None)
    cached = int(getattr(details, "cached_tokens", 0) or 0)
    return Usage.priced(
        model,
        input_tokens=prompt - cached,
        output_tokens=int(usage.completion_tokens or 0),
        cache_read=cached,
        cache_write=0,
    )


def _retry_after(error: groq.APIStatusError, attempt: int) -> float:
    """Seconds to wait before retrying: Groq's ``retry-after`` header, else a short backoff."""
    header = error.response.headers.get("retry-after") if error.response is not None else None
    try:
        return max(0.0, float(header)) if header else 2.0 * (attempt + 1)
    except ValueError:
        return 2.0 * (attempt + 1)


class _AccountRefusedError(Exception):
    """A key whose account can't be used (restricted, forbidden): another key may still work."""

    def __init__(self, error: groq.APIStatusError) -> None:
        super().__init__(error.status_code)
        self.error = error


def _account_refused(error: groq.APIStatusError) -> bool:
    # Groq answers 400 "Organization has been restricted" (no stable code yet) or 403 for these.
    if error.status_code == 403 or _error_code(error) == "organization_restricted":
        return True
    return error.status_code == 400 and "organization has been restricted" in _error_message(error).lower()


def _error_code(error: groq.APIStatusError) -> str:
    body = error.body if isinstance(error.body, dict) else {}
    detail = body.get("error", {}) if isinstance(body.get("error"), dict) else {}
    code = detail.get("code")
    return code if isinstance(code, str) and code.replace("_", "").isalnum() else ""


def _error_message(error: groq.APIStatusError) -> str:
    body = error.body if isinstance(error.body, dict) else {}
    detail = body.get("error", {}) if isinstance(body.get("error"), dict) else {}
    return str(detail.get("message") or error.message)[:300]

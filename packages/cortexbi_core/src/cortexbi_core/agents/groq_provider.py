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
    ) -> None:
        self.model = model
        self._client = client
        self._api_key = api_key  # None: the SDK falls back to the GROQ_API_KEY environment variable
        self._sleep = sleep
        self._tokens_per_minute = tokens_per_minute  # the plan's per-model limit; None: no cap

    def _get_client(self) -> groq.AsyncGroq:
        if self._client is None:
            try:
                self._client = groq.AsyncGroq(api_key=self._api_key)
            except groq.GroqError as error:
                raise LLMError("Groq credentials are missing (set GROQ_API_KEY)") from error
        return self._client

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
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            streamed = False

            async def tracked(delta: str) -> None:
                nonlocal streamed
                streamed = True
                if on_text is not None:
                    await on_text(delta)

            try:
                return await self._send(params, output_schema, tracked if on_text else None)
            except groq.RateLimitError as error:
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
        raise AssertionError("unreachable: the last attempt returns or raises")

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
        except groq.RateLimitError:
            raise
        except groq.AuthenticationError as error:
            raise LLMError("Groq credentials are missing or invalid") from error
        except groq.APIStatusError as error:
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


def _to_messages(turn: Turn) -> list[dict[str, Any]]:
    if turn.role == "assistant":
        state = turn.provider_state
        if isinstance(state, dict) and state.get("provider") == _STATE_TAG:
            return [state["message"]]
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


def _error_code(error: groq.APIStatusError) -> str:
    body = error.body if isinstance(error.body, dict) else {}
    detail = body.get("error", {}) if isinstance(body.get("error"), dict) else {}
    code = detail.get("code")
    return code if isinstance(code, str) and code.replace("_", "").isalnum() else ""


def _error_message(error: groq.APIStatusError) -> str:
    body = error.body if isinstance(error.body, dict) else {}
    detail = body.get("error", {}) if isinstance(body.get("error"), dict) else {}
    return str(detail.get("message") or error.message)[:300]

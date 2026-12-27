""":class:`LLMProvider` for any OpenAI-compatible Chat Completions API.

Used as the fallback behind the main provider: OpenRouter by default, or any service that
speaks the same API (Cerebras, Google Gemini's OpenAI endpoint, a self-hosted vLLM, ...).
Messages, tools and history use the same OpenAI shape as the Groq adapter, so a
conversation started on Groq continues here unchanged.

* Structured output: strict ``json_schema`` on the gpt-oss models, JSON-object mode with the
  schema in the prompt otherwise; the caller validates the result either way.
* A 429 with a short ``retry-after`` is waited out and retried before any text has streamed;
  longer waits fail fast so the caller can report them.
* The provider's own error text can name the account, so it is logged, never returned.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import openai

from .groq_provider import (
    _EFFORT,
    _STOP,
    MAX_COMPLETION_TOKENS,
    STRICT_SCHEMA_MODELS,
    _parse_arguments,
    _state,
    _to_messages,
    _to_tool,
    _usage,
)
from .llm import Effort, LLMError, LLMResponse, TextCallback, ToolCall, ToolSpec, Turn

OPENROUTER_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"
# Gemini 3 models sign each tool call and require the signature back with the history. Calls
# made by another provider have none; Google documents this placeholder for that case.
GEMINI_HOST = "generativelanguage.googleapis.com"
SKIP_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}
RATE_LIMIT_RETRIES = 2
MAX_RATE_LIMIT_WAIT = 30.0

log = logging.getLogger(__name__)


class OpenAICompatProvider:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        api_key: str | None = None,
        base_url: str = OPENROUTER_URL,
        name: str = "openrouter",
        client: openai.AsyncOpenAI | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.model = model
        self.name = name
        self._api_key = api_key
        self._base_url = base_url
        self._client = client
        self._sleep = sleep

    def _get_client(self) -> openai.AsyncOpenAI:
        if self._client is None:
            if not self._api_key:
                raise LLMError(f"{self.name} credentials are missing (check its API key)")
            self._client = openai.AsyncOpenAI(api_key=self._api_key, base_url=self._base_url, max_retries=0)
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
            messages.extend(_to_messages(turn, extras=True))
        if GEMINI_HOST in self._base_url:
            messages = [_signed(message) for message in messages]
        params: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": min(max_tokens, MAX_COMPLETION_TOKENS),
        }
        if "gpt-oss" in self.model:
            params["reasoning_effort"] = _EFFORT[effort]
        if output_schema is None and tools:
            params["tools"] = [_to_tool(t) for t in tools]
            params["tool_choice"] = "auto"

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
            except openai.RateLimitError as error:
                wait = _retry_after(error, attempt)
                if streamed or attempt == RATE_LIMIT_RETRIES or wait > MAX_RATE_LIMIT_WAIT:
                    log.warning(
                        "%s rate limit on %s, giving up after %d attempts: %s",
                        self.name,
                        self.model,
                        attempt + 1,
                        _error_message(error),
                    )
                    raise LLMError(f"{self.name} rate limit reached; try again shortly") from error
                log.warning("%s rate limit on %s; retrying in %.1fs", self.name, self.model, wait)
                await self._sleep(wait)
                attempt += 1

    async def _send(
        self, params: dict[str, Any], output_schema: dict[str, Any] | None, on_text: TextCallback | None
    ) -> LLMResponse:
        try:
            if output_schema is not None:
                return await self._structured(params, output_schema)
            return await self._stream(params, on_text)
        except openai.RateLimitError:
            raise  # retried by the caller
        except openai.APIStatusError as error:
            log.warning(
                "%s API error %s on %s: %s", self.name, error.status_code, self.model, _error_message(error)
            )
            if error.status_code in (401, 403):
                raise LLMError(f"{self.name} credentials are invalid or refused") from error
            if error.status_code == 402:
                raise LLMError(f"{self.name} account has no credit left") from error
            raise LLMError(f"{self.name} API error ({error.status_code})") from error
        except openai.APIConnectionError as error:
            raise LLMError(f"Could not reach the {self.name} API") from error

    async def _structured(self, params: dict[str, Any], schema: dict[str, Any]) -> LLMResponse:
        if params["model"] in STRICT_SCHEMA_MODELS:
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
        if not completion.choices:
            raise LLMError(f"{self.name} returned no answer")
        choice = completion.choices[0]
        text = choice.message.content or ""
        return LLMResponse(
            turn=Turn(
                role="assistant", text=text, provider_state=_state({"role": "assistant", "content": text})
            ),
            stop_reason=_STOP.get(str(choice.finish_reason), "other"),
            usage=_usage(completion.model or self.model, completion.usage),
            model=completion.model or self.model,
        )

    async def _stream(self, params: dict[str, Any], on_text: TextCallback | None) -> LLMResponse:
        stream = await self._get_client().chat.completions.create(
            **params, stream=True, stream_options={"include_usage": True}
        )
        text: list[str] = []
        calls: list[dict[str, Any]] = []
        by_index: dict[int, dict[str, Any]] = {}
        finish: str | None = None
        usage: Any = None
        model = self.model
        async for chunk in stream:
            model = chunk.model or model
            if chunk.usage is not None:
                usage = chunk.usage
            for choice in chunk.choices:
                delta = choice.delta
                if delta.content:
                    text.append(delta.content)
                    if on_text is not None:
                        await on_text(delta.content)
                for fragment in delta.tool_calls or ():
                    call = _call_for(fragment, calls, by_index)
                    if fragment.id:
                        call["id"] = fragment.id
                    if extra := (fragment.model_extra or {}).get("extra_content"):
                        call["extra_content"] = extra  # Gemini's thought signature, replayed as-is
                    if fragment.function is not None:
                        call["name"] += fragment.function.name or ""
                        call["arguments"] += fragment.function.arguments or ""
                if choice.finish_reason:
                    finish = choice.finish_reason

        stop = _STOP.get(str(finish), "other")
        tool_calls = tuple(
            ToolCall(id=c["id"], name=c["name"], input=_parse_arguments(c["arguments"])) for c in calls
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
                    **({"extra_content": c["extra_content"]} if "extra_content" in c else {}),
                }
                for c in calls
            ]
        return LLMResponse(
            turn=Turn(role="assistant", text=content, tool_calls=tool_calls, provider_state=_state(message)),
            stop_reason="tool_use" if tool_calls else stop,
            usage=_usage(model, usage),
            model=model,
        )


def _call_for(
    fragment: Any, calls: list[dict[str, Any]], by_index: dict[int, dict[str, Any]]
) -> dict[str, Any]:
    """The call a streamed fragment belongs to, in the order the calls arrived.

    OpenAI-style streams number each call; Gemini sends whole calls with no index, so there a
    fragment that names a call (id or function name) starts a new one.
    """
    if fragment.index is not None and fragment.index in by_index:
        return by_index[fragment.index]
    names_call = bool(fragment.id or (fragment.function is not None and fragment.function.name))
    if fragment.index is None and calls and not names_call:
        return calls[-1]
    call: dict[str, Any] = {"id": "", "name": "", "arguments": ""}
    calls.append(call)
    if fragment.index is not None:
        by_index[fragment.index] = call
    return call


def _signed(message: dict[str, Any]) -> dict[str, Any]:
    """``message`` with a placeholder signature on tool calls that have none (made elsewhere)."""
    calls = message.get("tool_calls")
    if not calls or all("extra_content" in call for call in calls):
        return message
    return {**message, "tool_calls": [{"extra_content": SKIP_SIGNATURE, **call} for call in calls]}


def _retry_after(error: openai.APIStatusError, attempt: int) -> float:
    header = error.response.headers.get("retry-after") if error.response is not None else None
    try:
        return max(0.0, float(header)) if header else 2.0 * (attempt + 1)
    except ValueError:
        return 2.0 * (attempt + 1)


def _error_message(error: openai.APIStatusError) -> str:
    body: Any = error.body
    if isinstance(body, list) and body:  # Gemini wraps the error object in a list
        body = body[0]
    body = body if isinstance(body, dict) else {}
    detail = body.get("error", body) if isinstance(body.get("error", body), dict) else {}
    return str(detail.get("message") or error.message)[:300]

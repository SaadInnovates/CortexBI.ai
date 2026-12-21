"""Claude implementation of :class:`LLMProvider` (alternative to the default Groq provider).

* Streams every request (``messages.stream`` + ``get_final_message``) so long
  outputs never hit HTTP timeouts, and so chat can forward text deltas.
* Adaptive thinking with an explicit effort level per call site.
* Prompt caching: the system prompt (dataset schema, semantic model) is the
  stable prefix and carries a cache breakpoint; top-level automatic caching
  covers the growing conversation in tool loops.
* Structured output via ``output_config.format`` (JSON schema); tools are
  ``strict`` so inputs match their schema. Forced ``tool_choice`` is not
  supported on this model, so tool use is steered by the prompt.
* Server-side refusal fallbacks (``fallbacks="default"``) are enabled.
* Assistant content is kept verbatim (``provider_state``) and replayed as-is,
  which keeps thinking blocks valid across turns.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import anthropic

from .llm import (
    Effort,
    LLMError,
    LLMRefusalError,
    LLMResponse,
    StopReason,
    TextCallback,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
JSON_RETRIES = 2


class ClaudeProvider:
    name = "anthropic"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        client: anthropic.AsyncAnthropic | None = None,
        use_fallbacks: bool = True,
    ) -> None:
        self.model = model
        # Credentials resolve from the environment (ANTHROPIC_API_KEY or an `ant auth login` profile).
        self._client = client or anthropic.AsyncAnthropic()
        self._use_fallbacks = use_fallbacks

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
        output_config: dict[str, Any] = {"effort": effort}
        if output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": output_schema}
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [_to_message(turn) for turn in turns],
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
            "cache_control": {"type": "ephemeral"},
        }
        if tools:
            params["tools"] = [_to_tool(tool) for tool in tools]
        if self._use_fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"

        message = await self._stream(params, on_text)
        return _to_response(message)

    async def _stream(self, params: dict[str, Any], on_text: TextCallback | None) -> Any:
        attempts = 0
        while True:
            try:
                async with self._client.beta.messages.stream(**params) as stream:
                    async for event in stream:
                        if event.type == "text" and on_text is not None:
                            await on_text(event.text)
                    return await stream.get_final_message()
            except ValueError as error:
                # Tool input JSON the SDK could not parse (eager input streaming): re-issue the turn.
                attempts += 1
                if attempts > JSON_RETRIES:
                    raise LLMError("Model produced unparseable tool input") from error
            except anthropic.RateLimitError as error:
                raise LLMError("Claude rate limit reached; try again shortly") from error
            except anthropic.AuthenticationError as error:
                raise LLMError("Claude credentials are missing or invalid") from error
            except anthropic.APIStatusError as error:
                raise LLMError(f"Claude API error ({error.status_code})") from error
            except anthropic.APIConnectionError as error:
                raise LLMError("Could not reach the Claude API") from error
            except TypeError as error:
                # Raised by the SDK at request time when no API key or sign-in can be resolved.
                if "authentication" not in str(error).lower():
                    raise
                raise LLMError(
                    "Claude credentials are missing (set ANTHROPIC_API_KEY or run `ant auth login`)"
                ) from error


def _to_tool(tool: ToolSpec) -> dict[str, Any]:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
        "strict": True,
        "eager_input_streaming": True,
    }


def _to_message(turn: Turn) -> dict[str, Any]:
    if turn.role == "assistant":
        if isinstance(turn.provider_state, list):  # Claude's own content blocks; other providers store dicts
            return {"role": "assistant", "content": turn.provider_state}
        content: list[dict[str, Any]] = []
        if turn.text:
            content.append({"type": "text", "text": turn.text})
        content.extend(
            {"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in turn.tool_calls
        )
        return {"role": "assistant", "content": content}

    blocks: list[dict[str, Any]] = [
        {"type": "tool_result", "tool_use_id": r.tool_call_id, "content": r.content, "is_error": r.is_error}
        for r in turn.tool_results
    ]
    if turn.text:
        blocks.append({"type": "text", "text": turn.text})
    return {"role": "user", "content": blocks}


_STOP: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "refusal": "refusal",
}


def _to_response(message: Any) -> LLMResponse:
    stop = _STOP.get(str(message.stop_reason), "other")
    if stop == "refusal":
        category = getattr(getattr(message, "stop_details", None), "category", None)
        raise LLMRefusalError(f"Claude declined the request ({category or 'unspecified'})")

    text_parts: list[str] = []
    calls: list[ToolCall] = []
    for block in message.content:
        if block.type == "text":
            text_parts.append(block.text)
        elif block.type == "tool_use":
            arguments = block.input if isinstance(block.input, dict) else json.loads(str(block.input))
            calls.append(ToolCall(id=block.id, name=block.name, input=arguments))
    if stop == "max_tokens" and calls:
        raise LLMError("Tool input was truncated (max_tokens); not executing it")

    usage = message.usage
    return LLMResponse(
        turn=Turn(
            role="assistant",
            text="".join(text_parts),
            tool_calls=tuple(calls),
            provider_state=[block.to_dict() for block in message.content],
        ),
        stop_reason=stop,
        usage=Usage.priced(
            message.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read=usage.cache_read_input_tokens or 0,
            cache_write=usage.cache_creation_input_tokens or 0,
        ),
        model=message.model,
    )

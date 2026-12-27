"""Deterministic provider for tests, CI and offline demos.

Each call pops the next scripted reply. A reply is either a string (final
text), a dict (structured output, serialised to JSON), a list of
:class:`ToolCall` (tool use), or a callable that builds one of those from the
request, so tests can react to what the agent actually sent.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .llm import (
    Effort,
    LLMError,
    LLMResponse,
    TextCallback,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
)

Reply = str | dict[str, Any] | list[ToolCall] | Exception | LLMResponse
Script = Reply | Callable[["Request"], Reply]


@dataclass(frozen=True, slots=True)
class Request:
    system: str
    turns: tuple[Turn, ...]
    tools: tuple[ToolSpec, ...]
    output_schema: dict[str, Any] | None
    effort: Effort
    max_tokens: int = 64_000


@dataclass
class ScriptedProvider:
    script: list[Script] = field(default_factory=list)
    name: str = "fake"
    model: str = "scripted"
    requests: list[Request] = field(default_factory=list)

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
        request = Request(system, tuple(turns), tuple(tools), output_schema, effort, max_tokens)
        self.requests.append(request)
        if not self.script:
            raise LLMError("ScriptedProvider ran out of replies")
        item = self.script.pop(0)
        reply = item(request) if callable(item) else item
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, LLMResponse):  # a whole response, e.g. one cut off at max_tokens
            return reply

        usage = Usage(input_tokens=100, output_tokens=50, cost_usd=0.0, calls=1)
        if isinstance(reply, list):
            return LLMResponse(Turn(role="assistant", tool_calls=tuple(reply)), "tool_use", usage, self.model)
        text = json.dumps(reply) if isinstance(reply, dict) else reply
        if on_text is not None:
            for word in text.split(" "):
                await on_text(word + " ")
        return LLMResponse(Turn(role="assistant", text=text), "end_turn", usage, self.model)

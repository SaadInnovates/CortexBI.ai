"""Provider-neutral LLM interface.

The agents talk to :class:`LLMProvider` only. A provider adapts this small
surface (one completion, streamed where the provider allows, with optional
tools and an optional JSON output schema) to its own SDK. Implementations:
Groq (:mod:`.groq_provider`, the default), Claude (:mod:`.claude`), and a
scripted provider for tests and offline runs (:mod:`.fake`).

Assistant turns keep an opaque ``provider_state``: the provider's own message,
replayed verbatim on the next request (Claude, for one, requires its thinking
blocks back unchanged). Each provider replays only its own state and rebuilds
turns written by another provider from the neutral parts, so a conversation
survives a change of provider.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Role = Literal["user", "assistant"]
TextCallback = Callable[[str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class Turn:
    role: Role
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_results: tuple[ToolResult, ...] = ()
    provider_state: Any = None  # provider-native content, replayed verbatim by the same provider


@dataclass(frozen=True, slots=True)
class Price:
    """USD per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float


# First-party list prices (USD / 1M tokens). Cache writes use the 5-minute TTL rate (1.25x input).
PRICES: dict[str, Price] = {
    "claude-opus-5-5": Price(4.00, 20.00, 0.20, 5.00),
    "claude-opus-5": Price(5.00, 25.00, 0.50, 6.25),
    "claude-opus-4-8": Price(5.00, 25.00, 0.50, 6.25),
    "claude-sonnet-5-5": Price(2.00, 10.00, 0.10, 2.50),
    "claude-sonnet-5": Price(2.00, 10.00, 0.20, 2.50),
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01, 0.125),
    # Groq list prices; cached prompt tokens are billed at the input rate here (a conservative bound).
    "openai/gpt-oss-120b": Price(0.33, 0.71, 0.33, 0.0),
    "openai/gpt-oss-20b": Price(0.17, 0.36, 0.17, 0.0),
    "qwen/qwen3.8-27b": Price(0.80, 4.00, 0.80, 0.0),
    # Gemini paid-tier list prices (the free tier costs nothing). The "-latest" aliases follow
    # whichever model Google points them at, so they take the highest current price in their
    # family; Flash uses its rate from 1 January 2027. Cached tokens are billed at the input rate.
    "gemini-flash-latest": Price(1.50, 7.50, 1.50, 0.0),
    "gemini-3.8-flash": Price(1.50, 7.50, 1.50, 0.0),
    "gemini-flash-lite-latest": Price(0.30, 2.50, 0.30, 0.0),
    "gemini-3.5-flash-lite": Price(0.30, 2.50, 0.30, 0.0),
    "gemini-3.1-flash-lite": Price(0.25, 1.50, 0.25, 0.0),
    # Cohere's Command A+ is free on API keys up to the rate limit, so it stays unpriced.
}


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0

    @classmethod
    def priced(
        cls, model: str, *, input_tokens: int, output_tokens: int, cache_read: int, cache_write: int
    ) -> Usage:
        price = PRICES.get(model)
        cost = (
            (
                input_tokens * price.input
                + output_tokens * price.output
                + cache_read * price.cache_read
                + cache_write * price.cache_write
            )
            / 1_000_000
            if price
            else 0.0
        )
        return cls(input_tokens, output_tokens, cache_read, cache_write, round(cost, 6), 1)

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
            round(self.cost_usd + other.cost_usd, 6),
            self.calls + other.calls,
        )

    def as_dict(self) -> dict[str, float | int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cost_usd": self.cost_usd,
            "calls": self.calls,
        }


StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "other"]


@dataclass(frozen=True, slots=True)
class LLMResponse:
    turn: Turn
    stop_reason: StopReason
    usage: Usage
    model: str

    @property
    def text(self) -> str:
        return self.turn.text

    @property
    def tool_calls(self) -> tuple[ToolCall, ...]:
        return self.turn.tool_calls


class LLMError(RuntimeError):
    """Provider failure the caller can degrade around (fallback narrative, error message)."""


class LLMRefusalError(LLMError):
    pass


Effort = Literal["low", "medium", "high", "xhigh", "max"]


class LLMProvider(Protocol):
    name: str
    model: str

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
    ) -> LLMResponse: ...


@dataclass
class UsageMeter:
    """Accumulates usage across the calls of one run or one chat turn."""

    total: Usage = field(default_factory=Usage)

    def add(self, usage: Usage) -> None:
        self.total = self.total + usage


def turn_to_json(turn: Turn) -> dict[str, Any]:
    """JSON-safe form for storage; ``provider_state`` must already be JSON (it is for every provider here)."""
    return {
        "role": turn.role,
        "text": turn.text,
        "tool_calls": [{"id": c.id, "name": c.name, "input": c.input} for c in turn.tool_calls],
        "tool_results": [
            {"tool_call_id": r.tool_call_id, "content": r.content, "is_error": r.is_error}
            for r in turn.tool_results
        ],
        "provider_state": turn.provider_state,
    }


def turn_from_json(data: dict[str, Any]) -> Turn:
    return Turn(
        role=data["role"],
        text=data.get("text", ""),
        tool_calls=tuple(ToolCall(**c) for c in data.get("tool_calls", [])),
        tool_results=tuple(ToolResult(**r) for r in data.get("tool_results", [])),
        provider_state=data.get("provider_state"),
    )

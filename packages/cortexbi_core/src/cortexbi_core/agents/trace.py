"""Per-call trace of an AI answer: which agent called which model, for how long, at what cost.

Wrapping a provider with :meth:`Trace.wrap` records one :class:`TraceEntry` per
``complete`` call without changing the agents themselves. The entries become
part of what the API stores and shows ("how this answer was made"), and the
usage page aggregates them by agent and by model.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from .llm import Effort, LLMError, LLMProvider, LLMResponse, TextCallback, ToolSpec, Turn
from .tracing import traced_model_call


@dataclass(frozen=True, slots=True)
class TraceEntry:
    agent: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: int
    status: str  # "ok" | "error"
    tool_calls: tuple[str, ...] = ()
    started_ms: int = 0  # offset from the start of the trace, for timelines

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tool_calls"] = list(self.tool_calls)
        return data


@dataclass
class Trace:
    entries: list[TraceEntry] = field(default_factory=list)
    _origin: float = field(default_factory=time.monotonic)

    def wrap(self, provider: LLMProvider, agent: str) -> LLMProvider:
        return _Traced(provider, agent, self)

    def as_list(self) -> list[dict[str, Any]]:
        return [entry.as_dict() for entry in self.entries]

    def as_tuple(self) -> tuple[dict[str, Any], ...]:
        return tuple(self.as_list())


class _Traced:
    def __init__(self, inner: LLMProvider, agent: str, trace: Trace) -> None:
        self._inner = inner
        self._agent = agent
        self._trace = trace
        self.name = inner.name
        self.model = inner.model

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
        start = time.monotonic()
        offset = int((start - self._trace._origin) * 1000)
        try:
            # Also a LangSmith run when tracing is configured (see .tracing); otherwise a plain call.
            response = await traced_model_call(
                lambda: self._inner.complete(
                    system=system,
                    turns=turns,
                    tools=tools,
                    output_schema=output_schema,
                    effort=effort,
                    max_tokens=max_tokens,
                    on_text=on_text,
                ),
                agent=self._agent,
                provider=self.name,
                model=self.model,
                system=system,
                turns=turns,
                tools=tools,
            )
        except LLMError:
            self._trace.entries.append(
                TraceEntry(self._agent, self.model, 0, 0, 0.0, _ms_since(start), "error", started_ms=offset)
            )
            raise
        usage = response.usage
        self._trace.entries.append(
            TraceEntry(
                agent=self._agent,
                model=response.model or self.model,
                input_tokens=usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd,
                duration_ms=_ms_since(start),
                status="ok",
                tool_calls=tuple(call.name for call in response.tool_calls),
                started_ms=offset,
            )
        )
        return response


def _ms_since(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


def summarize(entries: Sequence[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """Totals per ``key`` ("agent" or "model"), largest cost first."""
    totals: dict[str, dict[str, Any]] = {}
    for entry in entries:
        row = totals.setdefault(
            str(entry.get(key) or "unknown"),
            {
                key: str(entry.get(key) or "unknown"),
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "duration_ms": 0,
            },
        )
        row["calls"] += 1
        row["input_tokens"] += int(entry.get("input_tokens", 0))
        row["output_tokens"] += int(entry.get("output_tokens", 0))
        row["cost_usd"] = round(row["cost_usd"] + float(entry.get("cost_usd", 0.0)), 6)
        row["duration_ms"] += int(entry.get("duration_ms", 0))
    return sorted(totals.values(), key=lambda r: (-r["cost_usd"], r[key]))

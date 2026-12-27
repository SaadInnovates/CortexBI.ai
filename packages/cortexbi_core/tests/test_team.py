"""Multi-agent team: delegation, parallelism, tool scoping, failure handling."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd
import pytest

from cortexbi_core.agents.fake import ScriptedProvider
from cortexbi_core.agents.llm import (
    Effort,
    LLMError,
    LLMResponse,
    TextCallback,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
)
from cortexbi_core.agents.sql import Sandbox
from cortexbi_core.agents.team import ANALYST, CHART_DESIGNER, TeamAgent

FRAME = pd.DataFrame({"region": ["North", "South", "North", "West"], "revenue": [100.0, 250.0, 50.0, 75.0]})


@dataclass
class Routed:
    """Sends each agent's calls to its own script, keyed by the start of its system prompt."""

    lead: ScriptedProvider
    analyst: ScriptedProvider = field(default_factory=ScriptedProvider)
    designer: ScriptedProvider = field(default_factory=ScriptedProvider)
    name: str = "fake"
    model: str = "scripted"
    in_flight: int = 0
    max_in_flight: int = 0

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
        target = (
            self.analyst
            if system.startswith(ANALYST.prompt[:40])
            else self.designer
            if system.startswith(CHART_DESIGNER.prompt[:40])
            else self.lead
        )
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0.01)  # lets concurrent delegations overlap
            return await target.complete(
                system=system,
                turns=turns,
                tools=tools,
                output_schema=output_schema,
                effort=effort,
                max_tokens=max_tokens,
                on_text=on_text,
            )
        finally:
            self.in_flight -= 1


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, kind: str, payload: dict[str, Any]) -> None:
        self.items.append((kind, payload))

    def kinds(self) -> list[str]:
        return [k for k, _ in self.items]


def _agent(provider: Any) -> TeamAgent:
    return TeamAgent(provider, Sandbox.from_frame(FRAME), row_count=len(FRAME))


async def test_lead_delegates_in_parallel_and_answers_from_reports() -> None:
    provider = Routed(
        lead=ScriptedProvider(
            [
                [
                    ToolCall("d1", "ask_data_analyst", {"task": "Revenue by region, highest first"}),
                    ToolCall("d2", "ask_chart_designer", {"task": "Bar chart of revenue by region"}),
                ],
                "South leads with 250 in revenue.",
            ]
        ),
        analyst=ScriptedProvider(
            [
                [
                    ToolCall(
                        "s1",
                        "run_sql",
                        {
                            "sql": "SELECT region, SUM(revenue) r FROM data GROUP BY 1 ORDER BY 2 DESC",
                            "purpose": "rank regions",
                        },
                    )
                ],
                "South: 250 (top), North: 150, West: 75.",
            ]
        ),
        designer=ScriptedProvider(
            [
                [
                    ToolCall(
                        "c1",
                        "make_chart",
                        {
                            "kind": "bar",
                            "title": "Revenue by region",
                            "sql": "SELECT region, SUM(revenue) r FROM data GROUP BY 1",
                            "x": "region",
                            "y": ["r"],
                        },
                    )
                ],
                "Bar chart of revenue by region.",
            ]
        ),
    )
    events = Events()
    outcome = await _agent(provider).answer([], "Which region sells most?", events)

    assert outcome.answer == "South leads with 250 in revenue."
    assert not outcome.stopped_early
    assert provider.max_in_flight == 2  # both specialists ran at the same time
    # Both specialists' work is collected for the UI, tagged with who did it.
    assert len(outcome.artifacts.queries) == 1
    assert len(outcome.artifacts.charts) == 1
    tagged = {(kind, p.get("agent")) for kind, p in events.items if kind in {"sql", "result", "chart"}}
    assert tagged == {("sql", "data_analyst"), ("result", "data_analyst"), ("chart", "chart_designer")}
    lifecycle = [(p["agent"], p["status"]) for k, p in events.items if k == "agent"]
    assert sorted(lifecycle) == sorted(
        [
            ("data_analyst", "started"),
            ("chart_designer", "started"),
            ("data_analyst", "finished"),
            ("chart_designer", "finished"),
        ]
    )
    # Usage covers every model call: 2 lead + 2 analyst + 2 designer.
    assert outcome.usage.calls == 6

    # The lead saw the analyst's report, not raw rows; its turns are the conversation memory.
    report = next(r for r in outcome.new_turns[2].tool_results if r.tool_call_id == "d1")
    assert report.content == "South: 250 (top), North: 150, West: 75."
    assert [t.role for t in outcome.new_turns] == ["user", "assistant", "user", "assistant"]

    # Tool scoping: each agent only saw its own tools.
    assert {t.name for t in provider.lead.requests[0].tools} == {"ask_data_analyst", "ask_chart_designer"}
    assert {t.name for t in provider.analyst.requests[0].tools} == {"run_sql", "get_findings"}
    assert {t.name for t in provider.designer.requests[0].tools} == {"run_sql", "make_chart"}
    # Specialists start from a fresh context: just their task.
    assert provider.analyst.requests[0].turns[0].text == "Revenue by region, highest first"


async def test_specialist_cannot_use_tools_outside_its_scope() -> None:
    provider = Routed(
        lead=ScriptedProvider([[ToolCall("d1", "ask_data_analyst", {"task": "t"})], "done"]),
        analyst=ScriptedProvider(
            [
                [
                    ToolCall(
                        "x",
                        "make_chart",
                        {"kind": "bar", "title": "t", "sql": "SELECT 1 a", "x": "a", "y": ["a"]},
                    )
                ],
                "I could not chart.",
            ]
        ),
    )
    outcome = await _agent(provider).answer([], "q", Events())
    refused = provider.analyst.requests[1].turns[-1].tool_results[0]
    assert refused.is_error
    assert "not available" in refused.content
    assert outcome.artifacts.charts == []


async def test_specialist_failure_is_reported_to_the_lead_not_the_user() -> None:
    provider = Routed(
        lead=ScriptedProvider(
            [[ToolCall("d1", "ask_data_analyst", {"task": "t"})], "I couldn't compute that right now."]
        ),
        analyst=ScriptedProvider([LLMError("rate limited")]),
    )
    events = Events()
    outcome = await _agent(provider).answer([], "q", events)
    report = provider.lead.requests[1].turns[-1].tool_results[0]
    assert report.is_error
    assert "rate limited" in report.content
    assert ("agent", {"agent": "data_analyst", "status": "failed"}) in events.items
    assert "error" not in events.kinds()  # the lead recovered and answered
    assert outcome.answer == "I couldn't compute that right now."


async def test_lead_failure_and_bad_delegation_input() -> None:
    events = Events()
    outcome = await _agent(Routed(lead=ScriptedProvider([LLMError("down")]))).answer([], "q", events)
    assert outcome.stopped_early
    assert events.items == [("error", {"message": "down"})]

    provider = Routed(
        lead=ScriptedProvider(
            [
                [
                    ToolCall("d1", "ask_data_analyst", {"task": ""}),
                    ToolCall("d2", "ask_wizard", {"task": "x"}),
                ],
                "ok",
            ]
        )
    )
    await _agent(provider).answer([], "q", Events())
    empty, unknown = provider.lead.requests[1].turns[-1].tool_results
    assert empty.is_error
    assert "Invalid input" in empty.content
    assert unknown.is_error
    assert "Unknown tool" in unknown.content
    assert provider.analyst.requests == []  # nothing was delegated


@pytest.mark.parametrize("who", ["lead", "analyst"])
async def test_step_limits(who: str) -> None:
    loop_call = [ToolCall("s", "run_sql", {"sql": "SELECT 1 AS one", "purpose": "p"})]
    delegate = [ToolCall("d", "ask_data_analyst", {"task": "t"})]
    if who == "lead":
        provider = Routed(lead=ScriptedProvider([delegate] * 6), analyst=ScriptedProvider(["r"] * 6))
        outcome = await _agent(provider).answer([], "q", Events())
        assert outcome.stopped_early
    else:
        provider = Routed(
            lead=ScriptedProvider([delegate, "final"]), analyst=ScriptedProvider([loop_call] * 6)
        )
        outcome = await _agent(provider).answer([], "q", Events())
        partial = provider.lead.requests[1].turns[-1].tool_results[0].content
        assert "ran out of steps" in partial
        assert outcome.answer == "final"


async def test_a_report_cut_off_at_the_length_limit_is_flagged_to_the_lead() -> None:
    cut = LLMResponse(
        Turn(role="assistant", text="| 2024-01 | 420 |\n| 2024-02 | 367 |"), "max_tokens", Usage(), "m"
    )
    provider = Routed(
        lead=ScriptedProvider([[ToolCall("d1", "ask_data_analyst", {"task": "Monthly revenue"})], "Done."]),
        analyst=ScriptedProvider([cut]),
    )
    await _agent(provider).answer([], "When did revenue peak?", Events())
    report = provider.lead.requests[1].turns[-1].tool_results[0].content
    assert report.startswith("| 2024-01 | 420 |")
    assert "CUT OFF AT THE LENGTH LIMIT" in report
    assert "peaks" in report

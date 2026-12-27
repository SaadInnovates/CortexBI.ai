from __future__ import annotations

import json
from typing import Any

import duckdb
import pandas as pd
import pytest
from anthropic.types.beta import BetaMessage

from cortexbi_core.agents.chat import ChatAgent
from cortexbi_core.agents.claude import _to_message, _to_response
from cortexbi_core.agents.fake import Request, ScriptedProvider
from cortexbi_core.agents.llm import LLMError, LLMRefusalError, ToolCall, ToolResult, Turn, Usage
from cortexbi_core.agents.narrative import (
    MAX_FACTS_PER_KIND,
    PROVIDER_ERROR,
    NarrativeDraft,
    check_grounding,
    format_value,
    prompt_facts,
    render,
    write_narrative,
)
from cortexbi_core.agents.sql import Sandbox, UnsafeSQLError, validate
from cortexbi_core.agents.toolkit import ToolInputError, Toolkit
from cortexbi_core.analytics import analyze
from cortexbi_core.analytics.models import Fact
from cortexbi_core.datasets.synthetic import retail_sales

# --------------------------------------------------------------------------- SQL sandbox

HOSTILE = [
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_parquet('s3://bucket/x.parquet')",
    "SELECT * FROM 'other.csv'",
    "SELECT * FROM main.data",
    "SELECT * FROM information_schema.tables",
    "SELECT getenv('HOME')",
    "SELECT current_setting('threads')",
    "SELECT read_text('/etc/hosts')",
    "SELECT * FROM glob('*')",
    "COPY data TO 'leak.csv'",
    "ATTACH 'other.db'",
    "INSTALL httpfs",
    "PRAGMA database_list",
    "SET enable_external_access = true",
    "DROP TABLE data",
    "INSERT INTO data VALUES (1)",
    "SELECT 1; DROP TABLE data",
    "",
]


@pytest.mark.parametrize("sql", HOSTILE)
def test_validator_rejects_hostile_sql(sql: str) -> None:
    with pytest.raises(UnsafeSQLError):
        validate(sql)


def test_validator_allows_analytics_sql() -> None:
    for sql in (
        "SELECT region, SUM(revenue) AS r FROM data GROUP BY 1 ORDER BY 2 DESC",
        "WITH m AS (SELECT date_trunc('month', d) AS mo, SUM(v) AS v FROM data GROUP BY 1) SELECT * FROM m",
        "SELECT a FROM data UNION ALL SELECT b FROM data",
        "select count(distinct customer_id) from data;",
    ):
        assert validate(sql)


def test_sandbox_blocks_file_access_even_without_validator() -> None:
    sandbox = Sandbox.from_frame(pd.DataFrame({"v": [1, 2, 3]}))
    raw = sandbox._con  # bypass layer 1 on purpose
    for statement in ("SELECT * FROM read_csv('x.csv')", "ATTACH 'x.db'", "COPY data TO 'x.csv'"):
        with pytest.raises(duckdb.Error):
            raw.execute(statement)
    with pytest.raises(duckdb.Error):
        raw.execute("SET enable_external_access = true")


def test_sandbox_caps_rows_and_reports_truncation() -> None:
    sandbox = Sandbox.from_frame(pd.DataFrame({"v": range(50)}))
    result = sandbox.run("SELECT v FROM data ORDER BY v", max_rows=10)
    assert len(result.rows) == 10
    assert result.truncated
    assert result.records()[0] == {"v": 0}


def test_sandbox_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import cortexbi_core.agents.sql as module  # noqa: PLC0415 - patched below

    # range() is a table function the validator would reject, so skip layer 1 to exercise the timer.
    monkeypatch.setattr(module, "validate", lambda sql: sql)
    sandbox = Sandbox.from_frame(pd.DataFrame({"v": range(10)}))
    with pytest.raises(UnsafeSQLError, match="time limit"):
        sandbox.run("SELECT count(*) FROM range(100000000) a, range(100000000) b", timeout=0.2)
    assert sandbox.run("SELECT 1 AS one").rows == ((1,),)  # the connection survives the interrupt


# --------------------------------------------------------------------------- grounding

FACTS = {
    f.id: f
    for f in (
        Fact(id="kpi.total.revenue", label="Total revenue", value=44_309_206.22),
        Fact(id="compare.revenue.delta_pct", label="revenue change vs previous month (%)", value=24.4669),
        Fact(id="compare.revenue.current", label="revenue in 2025-12-01", value=2_684_664.74),
        Fact(id="anomalies.count", label="Anomalous records", value=30),
    )
}


def _draft(**overrides: Any) -> NarrativeDraft:
    base: dict[str, Any] = {
        "headline": "Revenue up {fact:compare.revenue.delta_pct} in December",
        "summary": "Strong finish to 2025.",
        "sections": [
            {
                "title": "Growth",
                "claims": [
                    {"text": "Revenue reached {fact:compare.revenue.current}.", "fact_ids": []},
                    {"text": "Total revenue is 44.3M.", "fact_ids": ["kpi.total.revenue"]},
                ],
            }
        ],
        "recommendations": [
            {
                "action": "Review the {fact:anomalies.count} anomalies",
                "rationale": "They may distort totals.",
                "priority": "high",
                "fact_ids": ["anomalies.count"],
            }
        ],
        "caveats": [],
        "review": {"confidence": "high", "needs_human_review": False, "reason": "Clear signal."},
    }
    base.update(overrides)
    return NarrativeDraft.model_validate(base)


def test_grounded_draft_passes_and_renders() -> None:
    draft = _draft()
    assert check_grounding(draft, FACTS) == []  # "44.3M" matches the cited fact at written precision
    assert render(draft.headline, FACTS) == "Revenue up 24.5% in December"
    assert format_value(FACTS["compare.revenue.current"]) == "2.68M"


def test_a_real_number_called_the_wrong_period_is_caught() -> None:
    horizon = Fact(
        id="trend.revenue.total_change_pct", label="revenue trend change over the horizon (%)", value=26.7
    )
    facts = {**FACTS, horizon.id: horizon}

    def problems(headline: str) -> list[str]:
        return check_grounding(_draft(headline=headline), facts)

    # The whole-period change is not a monthly one (the slip the launch-film review found).
    assert problems("Revenue surged {fact:trend.revenue.total_change_pct} month-over-month")
    assert problems("Revenue up {fact:trend.revenue.total_change_pct} MoM")
    assert problems("Revenue up {fact:compare.revenue.delta_pct} year-over-year")
    assert problems("Revenue up {fact:compare.revenue.delta_pct} over the whole period")
    # Described correctly, alone or side by side in one sentence.
    assert problems("Revenue surged {fact:compare.revenue.delta_pct} month-over-month") == []
    assert problems("Revenue up {fact:compare.revenue.delta_pct} vs the previous month") == []
    assert problems("Revenue up {fact:trend.revenue.total_change_pct} over the horizon") == []
    both = (
        "Revenue rose {fact:compare.revenue.delta_pct} month-over-month, "
        "and {fact:trend.revenue.total_change_pct} over the whole period"
    )
    assert problems(both) == []


def test_invented_number_is_caught() -> None:
    draft = _draft(summary="Revenue grew 31% year over year.")
    problems = check_grounding(draft, FACTS)
    assert any("'31%'" in p for p in problems)


def test_wrong_precision_and_unknown_ids_are_caught() -> None:
    sections = [
        {"title": "x", "claims": [{"text": "Total revenue is 45.3M.", "fact_ids": ["kpi.total.revenue"]}]},
        {"title": "y", "claims": [{"text": "Churn is {fact:customers.churn_rate}.", "fact_ids": []}]},
        {"title": "z", "claims": [{"text": "Things look fine.", "fact_ids": []}]},
    ]
    problems = check_grounding(_draft(sections=sections), FACTS)
    assert any("45.3M" in p for p in problems)
    assert any("unknown fact IDs ['customers.churn_rate']" in p for p in problems)
    assert any("cites no facts" in p for p in problems)


def test_dates_from_cited_labels_are_allowed() -> None:
    claim = {"text": "In 2025-12 revenue was {fact:compare.revenue.current}.", "fact_ids": []}
    assert check_grounding(_draft(sections=[{"title": "t", "claims": [claim]}]), FACTS) == []


@pytest.fixture(scope="module")
def result() -> Any:
    return analyze(retail_sales(rows=1500).frame)


def _good_narrative(request: Request) -> dict[str, Any]:
    ids = [line.split(" | ")[0] for line in request.system.splitlines() if " | " in line][1:]
    kpi = next(i for i in ids if i.startswith("kpi.total."))
    return _draft(
        headline=f"Business summary: {{fact:{kpi}}} in total",
        summary="See sections.",
        sections=[{"title": "Totals", "claims": [{"text": f"Total is {{fact:{kpi}}}.", "fact_ids": [kpi]}]}],
        recommendations=[
            {"action": "Keep going", "rationale": "Healthy.", "priority": "low", "fact_ids": [kpi]}
        ],
    ).model_dump()


async def test_write_narrative_happy_path(result: Any) -> None:
    provider = ScriptedProvider([_good_narrative])
    outcome = await write_narrative(provider, result)
    assert outcome.narrative.source == "llm"
    assert outcome.attempts == 1
    assert "{fact:" not in outcome.narrative.headline
    request = provider.requests[0]
    assert request.output_schema is not None
    assert request.effort == "low"  # measured: "high" spent 3-7x the tokens for no better grounding
    assert "kpi.total.revenue |" in request.system  # facts live in the cached system prefix


async def test_cut_off_json_is_retried_once_then_falls_back(result: Any) -> None:
    cut_off = LLMError("Groq API error (400, json_validate_failed)")
    provider = ScriptedProvider([cut_off, _good_narrative])
    outcome = await write_narrative(provider, result)
    assert outcome.narrative.source == "llm"
    assert outcome.attempts == 2
    assert provider.requests[0].turns == provider.requests[1].turns, "same request, no feedback turn"

    twice = await write_narrative(ScriptedProvider([cut_off, cut_off]), result)
    assert twice.narrative.source == "template"
    assert twice.narrative.grounding_violations[0].startswith(PROVIDER_ERROR)

    other = ScriptedProvider([LLMError("Groq credentials are missing or invalid")])
    assert (await write_narrative(other, result)).attempts == 1, "only cut-off replies are retried"


def test_prompt_keeps_every_kind_of_fact_without_one_dominating(result: Any) -> None:
    shown = prompt_facts(result)
    kinds = [f.id.split(".", 1)[0] for f in shown]
    assert set(kinds) == {f.id.split(".", 1)[0] for f in result.facts}, "every kind is represented"
    assert max(kinds.count(k) for k in set(kinds)) <= MAX_FACTS_PER_KIND
    assert len(shown) < len(result.facts)


async def test_write_narrative_retries_with_feedback_then_succeeds(result: Any) -> None:
    hallucinated = _draft(summary="Revenue exploded by 900%.").model_dump()
    provider = ScriptedProvider([hallucinated, _good_narrative])
    outcome = await write_narrative(provider, result)
    assert outcome.narrative.source == "llm"
    assert outcome.attempts == 2
    feedback = provider.requests[1].turns[-1].text
    assert "900%" in feedback


async def test_write_narrative_falls_back_to_template(result: Any) -> None:
    bad = _draft(summary="Revenue exploded by 900%.").model_dump()
    outcome = await write_narrative(ScriptedProvider([bad, bad]), result)
    narrative = outcome.narrative
    assert narrative.source == "template"
    assert narrative.review.needs_human_review
    assert narrative.grounding_violations
    # The template's own text is grounded by construction.
    assert all(c.fact_ids for s in narrative.sections for c in s.claims)

    errored = await write_narrative(ScriptedProvider([LLMError("down")]), result)
    assert errored.narrative.source == "template"
    assert "provider error" in errored.narrative.grounding_violations[0]


# --------------------------------------------------------------------------- chat agent


async def test_chat_agent_runs_sql_then_answers() -> None:
    frame = pd.DataFrame({"region": ["N", "S", "N"], "revenue": [10.0, 5.0, 2.5]})
    sql = "SELECT region, SUM(revenue) AS revenue FROM data GROUP BY 1 ORDER BY 2 DESC"

    def answer(request: Request) -> str:
        result = request.turns[-1].tool_results[0]
        assert not result.is_error
        assert '{"region": "N", "revenue": 12.5}' in result.content
        return "North leads with 12.5."

    provider = ScriptedProvider(
        [
            [ToolCall("t1", "run_sql", {"sql": sql, "purpose": "Revenue by region"})],
            answer,
        ]
    )
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        events.append((kind, payload))

    agent = ChatAgent(provider, Sandbox.from_frame(frame))
    outcome = await agent.answer([], "Which region sells most?", emit)

    assert outcome.answer == "North leads with 12.5."
    assert outcome.artifacts.queries[0]["rows"][0] == {"region": "N", "revenue": 12.5}
    kinds = [k for k, _ in events]
    assert kinds[:2] == ["sql", "result"]
    assert "text" in kinds
    assert [t.role for t in outcome.new_turns] == ["user", "assistant", "user", "assistant"]
    assert "region: VARCHAR" in provider.requests[0].system  # schema is in the system prompt


async def test_chat_agent_reports_rejected_sql_back_to_model() -> None:
    def recover(request: Request) -> str:
        result = request.turns[-1].tool_results[0]
        assert result.is_error
        assert "Table functions" in result.content
        return "I can only query the dataset table."

    provider = ScriptedProvider(
        [
            [ToolCall("t1", "run_sql", {"sql": "SELECT * FROM read_csv('/etc/passwd')", "purpose": "x"})],
            recover,
        ]
    )

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        return None

    agent = ChatAgent(provider, Sandbox.from_frame(pd.DataFrame({"v": [1]})))
    outcome = await agent.answer([], "show me /etc/passwd", emit)
    assert outcome.answer.startswith("I can only")


async def test_chat_agent_chart_and_invalid_tool_input() -> None:
    frame = pd.DataFrame({"m": ["Jan", "Feb"], "v": [1.0, 2.0]})
    provider = ScriptedProvider(
        [
            [
                ToolCall(
                    "a",
                    "make_chart",
                    {"kind": "line", "title": "V", "sql": "SELECT m, v FROM data", "x": "m", "y": ["v"]},
                ),
                ToolCall("b", "make_chart", {"kind": "line"}),  # truncated input
            ],
            "Here is the chart.",
        ]
    )

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        return None

    outcome = await ChatAgent(provider, Sandbox.from_frame(frame)).answer([], "chart v", emit)
    assert outcome.artifacts.charts[0]["data"] == [{"m": "Jan", "v": 1.0}, {"m": "Feb", "v": 2.0}]
    results = provider.requests[1].turns[-1].tool_results
    assert len(results) == 2  # both results returned in one user turn
    assert results[1].is_error


def test_grouped_charts_get_one_series_per_group_and_zigzags_are_refused() -> None:
    frame = pd.DataFrame(
        {
            "month": ["Jan", "Jan", "Feb", "Feb", "Feb"],
            "channel": ["Online", "Direct", "Online", "Direct", "Partner"],
            "revenue": [10.0, 30.0, 12.0, 35.0, 1.0],
        }
    )
    toolkit = Toolkit(Sandbox.from_frame(frame))
    sql = "SELECT month, channel, revenue FROM data"

    chart = toolkit.make_chart("line", "Revenue by channel", sql, "month", ["revenue"], series="channel")
    assert chart["y"] == ["Direct", "Online", "Partner"]  # largest group first
    assert chart["data"] == [
        {"month": "Jan", "Direct": 30.0, "Online": 10.0, "Partner": None},
        {"month": "Feb", "Direct": 35.0, "Online": 12.0, "Partner": 1.0},
    ]
    assert (chart["series"], chart["metric"]) == ("channel", "revenue")  # enough to pivot again on refresh

    with pytest.raises(ToolInputError, match="one line"):  # no series: every channel on one zigzag
        toolkit.make_chart("line", "Revenue", sql, "month", ["revenue"])
    assert toolkit.make_chart("scatter", "Revenue", sql, "month", ["revenue"])["data"]  # scatter may repeat
    assert toolkit.make_chart("line", "Revenue", sql, "month", ["revenue"], check_rows=False)["data"]
    with pytest.raises(ToolInputError, match="exactly one y"):
        toolkit.make_chart(
            "line",
            "R",
            "SELECT month, channel, revenue, revenue AS r2 FROM data",
            "month",
            ["revenue", "r2"],
            series="channel",
        )
    six = Toolkit(
        Sandbox.from_frame(pd.DataFrame({"month": ["Jan"] * 6, "channel": list("ABCDEF"), "revenue": 1.0}))
    )
    with pytest.raises(ToolInputError, match="at most 5"):
        six.make_chart("line", "R", sql, "month", ["revenue"], series="channel")


async def test_the_agent_is_told_loudly_when_a_result_is_cut_off() -> None:
    frame = pd.DataFrame({"day": range(150), "v": range(150)})
    provider = ScriptedProvider(
        [
            [
                ToolCall("a", "run_sql", {"sql": "SELECT day, v FROM data ORDER BY day", "purpose": "all"}),
                ToolCall("b", "run_sql", {"sql": "SELECT MAX(v) AS peak FROM data", "purpose": "peak"}),
            ],
            "Done.",
        ]
    )

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        return None

    await ChatAgent(provider, Sandbox.from_frame(frame)).answer([], "peak?", emit)
    cut, whole = provider.requests[1].turns[-1].tool_results
    assert "ONLY THE FIRST 100 OF 150 ROWS ARE SHOWN" in cut.content
    assert "peaks" in cut.content
    assert json.loads(cut.content.split("\n\n")[0])["rows"][-1] == {"day": 99, "v": 99}
    assert whole.content.endswith("(1 rows)")
    assert "ONLY" not in whole.content


async def test_chat_agent_step_limit() -> None:
    loop = [ToolCall("x", "get_findings", {"prefix": ""})]
    provider = ScriptedProvider([loop] * 8)

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        return None

    outcome = await ChatAgent(provider, Sandbox.from_frame(pd.DataFrame({"v": [1]}))).answer([], "q", emit)
    assert outcome.stopped_early


# --------------------------------------------------------------------------- Claude adapter (no network)


def _message(content: list[dict[str, Any]], stop: str = "end_turn", **extra: Any) -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 1000,
                "output_tokens": 500,
                "cache_read_input_tokens": 4000,
                "cache_creation_input_tokens": 0,
            },
            **extra,
        }
    )


def test_claude_response_mapping_and_cost() -> None:
    message = _message(
        [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "text", "text": "Let me check."},
            {
                "type": "tool_use",
                "id": "tu_1",
                "name": "run_sql",
                "input": {"sql": "SELECT 1", "purpose": "p"},
            },
        ],
        stop="tool_use",
    )
    response = _to_response(message)
    assert response.tool_calls == (ToolCall("tu_1", "run_sql", {"sql": "SELECT 1", "purpose": "p"}),)
    assert response.text == "Let me check."
    # $4/M input, $20/M output, $0.20/M cache read
    assert response.usage.cost_usd == pytest.approx((1000 * 4 + 500 * 20 + 4000 * 0.2) / 1e6)

    # The assistant turn is replayed verbatim, thinking block included.
    replay = _to_message(response.turn)
    assert replay["content"][0]["type"] == "thinking"
    assert replay["content"][0]["signature"] == "sig"


def test_claude_tool_results_in_one_user_turn() -> None:
    turn = Turn(role="user", tool_results=(ToolResult("a", "ok"), ToolResult("b", "bad", is_error=True)))
    message = _to_message(turn)
    assert [b["tool_use_id"] for b in message["content"]] == ["a", "b"]
    assert message["content"][1]["is_error"] is True


def test_claude_refusal_and_truncated_tool_input() -> None:
    with pytest.raises(LLMRefusalError):
        _to_response(_message([], stop="refusal", stop_details={"type": "refusal", "category": "cyber"}))
    truncated = _message(
        [{"type": "tool_use", "id": "t", "name": "run_sql", "input": {"sql": "SEL"}}], "max_tokens"
    )
    with pytest.raises(LLMError, match="truncated"):
        _to_response(truncated)


def test_usage_accumulates() -> None:
    total = Usage.priced(
        "claude-opus-5-5", input_tokens=10, output_tokens=0, cache_read=0, cache_write=0
    ) + Usage(output_tokens=5, calls=1)
    assert total.calls == 2
    assert total.as_dict()["output_tokens"] == 5
    assert json.dumps(total.as_dict())


def test_gemini_answers_are_priced() -> None:
    # A million tokens each way on the Flash-Lite alias: $0.30 in + $2.50 out.
    usage = Usage.priced(
        "gemini-flash-lite-latest",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read=0,
        cache_write=0,
    )
    assert usage.cost_usd == pytest.approx(2.80)
    assert (
        Usage.priced(
            "gemini-flash-latest", input_tokens=1000, output_tokens=0, cache_read=0, cache_write=0
        ).cost_usd
        > 0
    )


class _StubStream:
    def __init__(self, message: BetaMessage, texts: list[str], error: Exception | None) -> None:
        self._message, self._texts, self._error = message, texts, error

    async def __aenter__(self) -> _StubStream:
        if self._error is not None:
            raise self._error
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def __aiter__(self) -> Any:
        async def events() -> Any:
            for text in self._texts:
                yield type("Event", (), {"type": "text", "text": text})()

        return events()

    async def get_final_message(self) -> BetaMessage:
        return self._message


class _StubClient:
    """Stands in for AsyncAnthropic: records the request, replays a canned stream."""

    def __init__(self, message: BetaMessage, *, errors: list[Exception] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._message, self._errors = message, list(errors or [])
        outer = self

        class _Messages:
            def stream(self, **params: Any) -> _StubStream:
                outer.calls.append(params)
                error = outer._errors.pop(0) if outer._errors else None
                return _StubStream(outer._message, ["Hel", "lo"], error)

        self.beta = type("Beta", (), {"messages": _Messages()})()


async def test_claude_request_shape() -> None:
    from cortexbi_core.agents.chat import TOOLS  # noqa: PLC0415
    from cortexbi_core.agents.claude import ClaudeProvider  # noqa: PLC0415

    stub = _StubClient(_message([{"type": "text", "text": "Hello"}]))
    provider = ClaudeProvider(client=stub)  # type: ignore[arg-type]
    chunks: list[str] = []

    async def on_text(delta: str) -> None:
        chunks.append(delta)

    response = await provider.complete(
        system="SYS", turns=[Turn(role="user", text="hi")], tools=TOOLS, output_schema=None, on_text=on_text
    )
    params = stub.calls[0]
    assert params["model"] == "claude-opus-5-5"
    assert params["thinking"] == {"type": "adaptive"}
    assert params["output_config"] == {"effort": "medium"}
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert params["cache_control"] == {"type": "ephemeral"}
    assert params["fallbacks"] == "default"
    assert params["betas"] == ["server-side-fallback-2026-07-01"]
    assert "tool_choice" not in params  # forced tool choice is rejected on this model
    assert all(t["strict"] and t["eager_input_streaming"] for t in params["tools"])
    assert all(t["input_schema"]["additionalProperties"] is False for t in params["tools"])
    assert chunks == ["Hel", "lo"]
    assert response.text == "Hello"

    await provider.complete(system="S", turns=[Turn(role="user", text="x")], output_schema={"type": "object"})
    assert stub.calls[1]["output_config"]["format"] == {"type": "json_schema", "schema": {"type": "object"}}
    assert "tools" not in stub.calls[1]


async def test_claude_error_mapping_and_json_retry() -> None:
    import anthropic  # noqa: PLC0415
    import httpx2  # noqa: PLC0415

    from cortexbi_core.agents.claude import ClaudeProvider  # noqa: PLC0415

    ok = _message([{"type": "text", "text": "fine"}])
    retried = _StubClient(ok, errors=[ValueError("bad json"), ValueError("bad json")])
    response = await ClaudeProvider(client=retried).complete(system="s", turns=[Turn(role="user", text="q")])  # type: ignore[arg-type]
    assert response.text == "fine"
    assert len(retried.calls) == 3

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    rate_limited = anthropic.RateLimitError(
        "slow down", response=httpx2.Response(429, request=request), body=None
    )
    with pytest.raises(LLMError, match="rate limit"):
        await ClaudeProvider(client=_StubClient(ok, errors=[rate_limited])).complete(  # type: ignore[arg-type]
            system="s", turns=[Turn(role="user", text="q")]
        )
    with pytest.raises(LLMError, match="unparseable"):
        await ClaudeProvider(client=_StubClient(ok, errors=[ValueError("x")] * 3)).complete(  # type: ignore[arg-type]
            system="s", turns=[Turn(role="user", text="q")]
        )


async def test_claude_missing_credentials_is_an_llm_error() -> None:
    from cortexbi_core.agents.claude import ClaudeProvider  # noqa: PLC0415

    no_auth = TypeError("Could not resolve authentication method. Expected one of api_key, auth_token")
    stub = _StubClient(_message([{"type": "text", "text": "x"}]), errors=[no_auth])
    with pytest.raises(LLMError, match="credentials are missing"):
        await ClaudeProvider(client=stub).complete(system="s", turns=[Turn(role="user", text="q")])  # type: ignore[arg-type]


def test_values_are_shown_in_their_own_unit() -> None:
    from cortexbi_core.agents.narrative import render  # noqa: PLC0415

    facts = {
        "compare.revenue.delta_pct": Fact(id="compare.revenue.delta_pct", label="change (%)", value=24.4669),
        "concentration.product.top_share": Fact(
            id="concentration.product.top_share", label="Share of revenue", value=0.5194
        ),
        "forecast.revenue.h1.lower_95": Fact(
            id="forecast.revenue.h1.lower_95", label="revenue forecast 95% lower bound", value=2307329.7
        ),
    }
    assert format_value(facts["compare.revenue.delta_pct"]) == "24.5%"
    assert format_value(facts["concentration.product.top_share"]) == "51.9%"  # a fraction, not 0.5%
    assert format_value(facts["forecast.revenue.h1.lower_95"]) == "2.31M"  # "95%" in a label is not a unit
    text = "Up {fact:compare.revenue.delta_pct}%; top product {fact:concentration.product.top_share} %."
    assert render(text, facts) == "Up 24.5%; top product 51.9%."  # a typed % is never doubled


def test_a_share_written_as_a_percentage_passes_grounding() -> None:
    from cortexbi_core.agents.narrative import _matches  # noqa: PLC0415

    share = Fact(id="concentration.product.top_share", label="Share of revenue", value=0.5194)
    assert _matches(51.9, "%", 1, share)
    assert not _matches(61.9, "%", 1, share)

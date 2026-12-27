"""AI layer through the API: grounded narratives, human review, and streamed chat.

A ScriptedProvider stands in for Claude, so these tests are deterministic and
free; the Claude adapter itself is covered by core unit tests.
"""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from cortexbi_api.routers import chat as chat_router
from cortexbi_api.services import InlineQueue, make_llm, make_llm_roles
from cortexbi_api.settings import Settings
from cortexbi_core.agents.fake import Request, ScriptedProvider
from cortexbi_core.agents.groq_provider import GroqProvider
from cortexbi_core.agents.llm import ToolCall
from cortexbi_core.datasets.synthetic import retail_sales

pytestmark = pytest.mark.integration


def _csv(rows: int = 600) -> bytes:
    buffer = io.StringIO()
    retail_sales(rows=rows).frame.to_csv(buffer, index=False)
    return buffer.getvalue().encode()


def grounded(needs_review: bool = False) -> Callable[[Request], dict[str, Any]]:
    """A valid narrative that cites whatever fact IDs the prompt offered."""

    def reply(request: Request) -> dict[str, Any]:
        ids = [line.split(" | ")[0] for line in request.system.splitlines() if " | " in line][1:]
        kpi = next(i for i in ids if i.startswith("kpi.total."))
        return {
            "headline": f"Total is {{fact:{kpi}}}",
            "summary": "Healthy year.",
            "sections": [
                {"title": "Totals", "claims": [{"text": f"Total is {{fact:{kpi}}}.", "fact_ids": [kpi]}]}
            ],
            "recommendations": [
                {"action": "Hold course", "rationale": "Stable.", "priority": "low", "fact_ids": [kpi]}
            ],
            "caveats": [],
            "review": {"confidence": "high", "needs_human_review": needs_review, "reason": "ok"},
        }

    return reply


HALLUCINATED = {
    "headline": "Revenue up 900%",
    "summary": "Huge growth.",
    "sections": [],
    "recommendations": [],
    "caveats": [],
    "review": {"confidence": "high", "needs_human_review": False, "reason": "sure"},
}


async def _ready_dataset(client: httpx.AsyncClient, queue: InlineQueue, ws: str) -> str:
    upload = await client.post(f"/api/v1/workspaces/{ws}/datasets", files={"file": ("retail.csv", _csv())})
    await queue.drain()
    dataset_id: str = upload.json()["id"]
    return dataset_id


async def _run(client: httpx.AsyncClient, queue: InlineQueue, ws: str, dataset_id: str) -> dict[str, Any]:
    created = await client.post(f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset_id})
    await queue.drain()
    run: dict[str, Any] = (await client.get(f"/api/v1/workspaces/{ws}/runs/{created.json()['id']}")).json()
    return run


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    events, kind = [], None
    for line in text.splitlines():
        if line.startswith("event: "):
            kind = line[7:]
        elif line.startswith("data: ") and kind:
            events.append((kind, json.loads(line[6:])))
    return events


async def test_grounded_narrative_publishes_with_usage(
    client: httpx.AsyncClient, queue: InlineQueue, llm: ScriptedProvider, register: Any, first_workspace: Any
) -> None:
    await register(client, "n@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    llm.script = [grounded()]

    run = await _run(client, queue, ws, dataset_id)
    assert run["status"] == "succeeded"
    narrative = run["result"]["narrative"]
    assert narrative["source"] == "llm"
    assert "{fact:" not in narrative["headline"]
    assert narrative["sections"][0]["claims"][0]["fact_ids"]
    assert run["llm_usage"]["calls"] == 1
    assert run["llm_usage"]["input_tokens"] == 100


async def test_hallucination_falls_back_and_requires_review(
    client: httpx.AsyncClient, queue: InlineQueue, llm: ScriptedProvider, register: Any, first_workspace: Any
) -> None:
    await register(client, "h@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    llm.script = [HALLUCINATED, HALLUCINATED]

    run = await _run(client, queue, ws, dataset_id)
    assert run["status"] == "awaiting_review"
    assert "grounding" in run["review_reason"]
    narrative = run["result"]["narrative"]
    assert narrative["source"] == "template"
    assert any("900%" in v for v in narrative["grounding_violations"])
    assert run["llm_usage"]["calls"] == 2  # the retry is accounted for

    stream = await client.get(f"/api/v1/workspaces/{ws}/runs/{run['id']}/events")
    assert _events(stream.text)[-1][0] == "review_required"


async def test_review_request_changes_then_approve(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: InlineQueue,
    llm: ScriptedProvider,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "rev@example.com")
    ws = await first_workspace(client)
    policy = await client.patch(f"/api/v1/workspaces/{ws}", json={"review_policy": "always"})
    assert policy.json()["review_policy"] == "always"
    dataset_id = await _ready_dataset(client, queue, ws)
    llm.script = [grounded(), grounded()]

    run = await _run(client, queue, ws, dataset_id)
    assert run["status"] == "awaiting_review"
    url = f"/api/v1/workspaces/{ws}/runs/{run['id']}/review"

    viewer = make_client()
    await register(viewer, "viewer-rev@example.com")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "viewer-rev@example.com"})
    assert (await viewer.post(url, json={"decision": "approve"})).status_code == 403

    assert (await client.post(url, json={"decision": "request_changes"})).status_code == 422
    changed = await client.post(url, json={"decision": "request_changes", "feedback": "Focus on margins."})
    assert changed.json()["status"] == "running"
    await queue.drain()

    assert "Focus on margins." in llm.requests[-1].turns[0].text  # feedback reached the model
    revised = (await client.get(f"/api/v1/workspaces/{ws}/runs/{run['id']}")).json()
    assert revised["status"] == "awaiting_review"  # revisions always go back to a person
    assert revised["llm_usage"]["calls"] == 2

    approved = await client.post(url, json={"decision": "approve"})
    assert approved.json()["status"] == "succeeded"
    assert approved.json()["review_decision"] == "approve"
    assert (await client.post(url, json={"decision": "approve"})).status_code == 409

    events = _events((await client.get(f"/api/v1/workspaces/{ws}/runs/{run['id']}/events")).text)
    # A fresh replay shows the whole timeline through both pauses, ending at the approval.
    kinds = [k for k, _ in events]
    assert kinds.count("review_required") == 2
    assert kinds.index("resumed") > kinds.index("review_required")
    assert kinds[-1] == "completed"
    resumed_at = next(e["seq"] for k, e in events if k == "resumed")
    tail = await client.get(
        f"/api/v1/workspaces/{ws}/runs/{run['id']}/events", headers={"Last-Event-ID": str(resumed_at - 1)}
    )
    assert next(k for k, _ in _events(tail.text)) == "resumed"
    actions = [e["action"] for e in (await client.get(f"/api/v1/workspaces/{ws}/audit")).json()]
    assert "run.review.approve" in actions
    assert "run.review.request_changes" in actions


async def test_chat_streams_sql_results_and_remembers_history(
    client: httpx.AsyncClient, queue: InlineQueue, llm: ScriptedProvider, register: Any, first_workspace: Any
) -> None:
    await register(client, "chat@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    conversation = await client.post(
        f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id}
    )
    assert conversation.status_code == 201
    url = f"/api/v1/workspaces/{ws}/conversations/{conversation.json()['id']}"

    sql = "SELECT region, SUM(revenue) AS revenue FROM data GROUP BY 1 ORDER BY 2 DESC"
    llm.script = [
        [ToolCall("t1", "run_sql", {"sql": sql, "purpose": "Revenue by region"})],
        "The top region is shown above.",
    ]
    response = await client.post(f"{url}/messages", json={"question": "Which region sells most?"})
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "no-transform" in response.headers["cache-control"]  # never compressed and buffered
    events = _events(response.text)
    kinds = [k for k, _ in events]
    assert kinds[:2] == ["sql", "result"]
    assert "text" in kinds
    assert kinds[-1] == "done"
    result = dict(events)["result"]
    assert result["columns"] == ["region", "revenue"]
    assert len(result["rows"]) >= 2

    # Second question: the stored history (question, tool call, tool result, answer) is replayed.
    llm.script = ["Same as before."]
    await client.post(f"{url}/messages", json={"question": "And again?"})
    replayed = llm.requests[-1].turns
    assert replayed[0].text == "Which region sells most?"
    assert replayed[1].tool_calls[0].name == "run_sql"
    assert replayed[-1].text == "And again?"

    detail = (await client.get(url)).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]
    assert detail["messages"][1]["artifacts"]["queries"][0]["sql"].upper().startswith("SELECT")
    assert detail["messages"][1]["usage"]["calls"] == 2


async def test_a_slow_answer_keeps_the_stream_alive(
    client: httpx.AsyncClient,
    queue: InlineQueue,
    llm: ScriptedProvider,
    register: Any,
    first_workspace: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await register(client, "slow@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    conversation = await client.post(
        f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id}
    )
    url = f"/api/v1/workspaces/{ws}/conversations/{conversation.json()['id']}"
    monkeypatch.setattr(chat_router, "HEARTBEAT_SECONDS", 0.05)
    answer = llm.complete

    async def slow(**kwargs: Any) -> Any:
        await asyncio.sleep(0.3)  # longer than the heartbeat: the stream would otherwise go quiet
        return await answer(**kwargs)

    monkeypatch.setattr(llm, "complete", slow)
    llm.script = ["West sells most."]
    response = await client.post(f"{url}/messages", json={"question": "Which region sells most?"})
    assert ": keep-alive" in response.text
    kinds = [k for k, _ in _events(response.text)]
    assert "text" in kinds
    assert kinds[-1] == "done"


async def test_chat_rejects_hostile_sql_and_needs_llm(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: InlineQueue,
    llm: ScriptedProvider,
    services: Any,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "sec@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    conversation = (
        await client.post(f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id})
    ).json()
    url = f"/api/v1/workspaces/{ws}/conversations/{conversation['id']}"

    llm.script = [
        [ToolCall("t1", "run_sql", {"sql": "SELECT * FROM read_csv('/etc/passwd')", "purpose": "x"})],
        "I can only query this dataset.",
    ]
    events = _events((await client.post(f"{url}/messages", json={"question": "read /etc/passwd"})).text)
    assert "tool_error" in [k for k, _ in events]
    assert not any(k == "result" for k, _ in events)

    outsider = make_client()
    await register(outsider, "outsider-chat@example.com")
    assert (await outsider.get(url)).status_code == 404
    assert (await outsider.post(f"{url}/messages", json={"question": "hi"})).status_code == 404

    services.llm = None
    disabled = await client.post(f"{url}/messages", json={"question": "hi"})
    assert disabled.status_code == 503


async def test_default_groq_provider_without_key_degrades_gracefully(
    client: httpx.AsyncClient,
    queue: InlineQueue,
    services: Any,
    monkeypatch: pytest.MonkeyPatch,
    register: Any,
    first_workspace: Any,
) -> None:
    from cortexbi_api.services import make_llm  # noqa: PLC0415

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    services.llm = make_llm(services.settings.model_copy(update={"llm_provider": "groq"}))
    assert services.llm.model == "openai/gpt-oss-120b"
    await register(client, "nokey@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)

    run = await _run(client, queue, ws, dataset_id)
    assert run["status"] == "awaiting_review"  # the run still completes, with a template summary
    narrative = run["result"]["narrative"]
    assert narrative["source"] == "template"
    assert "GROQ_API_KEY" in narrative["grounding_violations"][0]

    conversation = (
        await client.post(f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id})
    ).json()
    reply = await client.post(
        f"/api/v1/workspaces/{ws}/conversations/{conversation['id']}/messages", json={"question": "hi"}
    )
    events = _events(reply.text)
    assert events[0][0] == "error"
    assert "GROQ_API_KEY" in events[0][1]["message"]
    assert events[-1][1]["stopped_early"] is True


async def test_chat_team_mode_streams_delegation_and_stores_only_lead_turns(
    client: httpx.AsyncClient,
    queue: InlineQueue,
    llm: ScriptedProvider,
    services: Any,
    monkeypatch: pytest.MonkeyPatch,
    register: Any,
    first_workspace: Any,
) -> None:
    monkeypatch.setattr(services, "settings", services.settings.model_copy(update={"chat_mode": "team"}))
    await register(client, "team@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    conversation = (
        await client.post(f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id})
    ).json()
    url = f"/api/v1/workspaces/{ws}/conversations/{conversation['id']}"

    sql = "SELECT region, SUM(revenue) AS revenue FROM data GROUP BY 1 ORDER BY 2 DESC"
    llm.script = [  # one delegation, so calls are sequential: lead, analyst, analyst, lead
        [ToolCall("d1", "ask_data_analyst", {"task": "Rank regions by revenue"})],
        [ToolCall("s1", "run_sql", {"sql": sql, "purpose": "rank"})],
        "Regions ranked; see the table.",
        "The top region leads on revenue.",
    ]
    events = _events((await client.post(f"{url}/messages", json={"question": "Top region?"})).text)
    kinds = [k for k, _ in events]
    assert kinds[:3] == ["agent", "sql", "result"]
    assert events[0][1] == {"agent": "data_analyst", "status": "started", "task": "Rank regions by revenue"}
    assert events[1][1]["agent"] == "data_analyst"
    assert ("agent", {"agent": "data_analyst", "status": "finished"}) in events
    assert kinds[-1] == "done"

    assistant = (await client.get(url)).json()["messages"][1]
    assert assistant["content"].strip() == "The top region leads on revenue."
    assert assistant["artifacts"]["queries"][0]["sql"] == sql
    assert assistant["usage"]["calls"] == 4  # lead and specialist calls are both metered
    # Memory holds the lead's view only: question, delegation, report, answer (no specialist SQL turns).
    llm.script = ["Still the same region."]
    await client.post(f"{url}/messages", json={"question": "And now?"})
    replayed = llm.requests[-1].turns
    assert [t.role for t in replayed] == ["user", "assistant", "user", "assistant", "user"]
    assert replayed[1].tool_calls[0].name == "ask_data_analyst"
    assert replayed[2].tool_results[0].content == "Regions ranked; see the table."


def test_groq_key_from_settings_reaches_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """A key in .env is only loaded into Settings, never os.environ, so it must be passed explicitly."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    provider = make_llm(Settings(_env_file=None, llm_provider="groq", groq_api_key="gsk_test_only"))  # type: ignore[call-arg]
    assert isinstance(provider, GroqProvider)
    assert provider._get_client().api_key == "gsk_test_only"


def test_several_comma_separated_keys_reach_every_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, llm_provider="groq", groq_api_key="gsk_one, gsk_two,gsk_three", analyst_model="m"
    )
    main = make_llm(settings)
    analyst = make_llm_roles(settings)["data_analyst"]
    assert isinstance(main, GroqProvider)
    assert isinstance(analyst, GroqProvider)
    assert main.key_count == analyst.key_count == 3
    assert main._get_client().api_key == "gsk_one"  # the first key is used until it hits a limit


def test_each_agent_gets_its_own_model_and_key() -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        llm_provider="groq",
        groq_api_key="gsk_primary_test",
        groq_api_key_secondary="gsk_secondary_test",
        analyst_model="openai/gpt-oss-20b",
        designer_model="qwen/qwen3.8-27b",
        designer_key="secondary",
    )
    roles = make_llm_roles(settings)
    # Lead and summary keep the default provider; column-role suggestions follow the analyst's settings.
    assert set(roles) == {"data_analyst", "chart_designer", "modeler"}
    analyst, designer = roles["data_analyst"], roles["chart_designer"]
    assert roles["modeler"].model == analyst.model
    assert isinstance(analyst, GroqProvider)
    assert isinstance(designer, GroqProvider)
    assert (analyst.model, analyst._get_client().api_key) == ("openai/gpt-oss-20b", "gsk_primary_test")
    assert (designer.model, designer._get_client().api_key) == ("qwen/qwen3.8-27b", "gsk_secondary_test")


async def test_chat_team_sends_each_specialist_to_its_own_provider(
    client: httpx.AsyncClient,
    queue: InlineQueue,
    llm: ScriptedProvider,
    services: Any,
    monkeypatch: pytest.MonkeyPatch,
    register: Any,
    first_workspace: Any,
) -> None:
    monkeypatch.setattr(services, "settings", services.settings.model_copy(update={"chat_mode": "team"}))
    analyst = ScriptedProvider(model="analyst-model")
    monkeypatch.setattr(services, "llm_roles", {"data_analyst": analyst})
    await register(client, "routing@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    conversation = (
        await client.post(f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id})
    ).json()
    url = f"/api/v1/workspaces/{ws}/conversations/{conversation['id']}"

    sql = "SELECT COUNT(*) AS n FROM data"
    llm.script = [[ToolCall("d1", "ask_data_analyst", {"task": "Count rows"})], "There are many rows."]
    analyst.script = [[ToolCall("s1", "run_sql", {"sql": sql, "purpose": "count"})], "Counted."]
    await client.post(f"{url}/messages", json={"question": "How many rows?"})

    assert len(analyst.requests) == 2  # the analyst's whole tool loop ran on its own provider
    assert all("data analyst" in r.system for r in analyst.requests)
    assert all("lead analyst" in r.system for r in llm.requests)  # the lead stayed on the default
    assert analyst.requests[0].effort == "low"
    # Small reply reservations, so per-minute token limits allow the next call.
    assert analyst.requests[0].max_tokens == 3072
    assert llm.requests[0].max_tokens == 4096
    usage = (await client.get(url)).json()["messages"][1]["usage"]
    assert usage["model"] == "scripted, analyst-model"  # every distinct model used, lead first
    assert usage["calls"] == 4


def test_empty_env_lines_count_as_unset() -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        llm_provider="groq",
        groq_api_key="gsk_primary_test",
        groq_api_key_secondary="",
        lead_model="",
        analyst_key="secondary",
    )
    roles = make_llm_roles(settings)
    assert set(roles) == {"data_analyst", "modeler"}  # an empty LEAD_MODEL adds nothing
    analyst = roles["data_analyst"]
    assert isinstance(analyst, GroqProvider)
    assert analyst._get_client().api_key == "gsk_primary_test"  # empty second key: fall back


def test_fallbacks_wrap_every_provider_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    from cortexbi_core.agents.fallback import FallbackProvider  # noqa: PLC0415
    from cortexbi_core.agents.openai_compat import OpenAICompatProvider  # noqa: PLC0415

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        llm_provider="groq",
        groq_api_key="gsk_test_only",
        analyst_model="openai/gpt-oss-20b",
        gemini_api_key="gemini_test_only",
        gemini_model="gemini-fast, gemini-lite",
        cohere_api_key="cohere_test_only",
        openrouter_api_key="or_test_only",
    )
    main = make_llm(settings)
    analyst = make_llm_roles(settings)["data_analyst"]
    for chain in (main, analyst):
        assert isinstance(chain, FallbackProvider)
        assert isinstance(chain.providers[0], GroqProvider)
        backups = chain.providers[1:]
        assert all(isinstance(p, OpenAICompatProvider) for p in backups)
        assert [(p.name, p.model) for p in backups] == [
            ("gemini", "gemini-fast"),
            ("gemini", "gemini-lite"),
            ("cohere", "command-a-plus-05-2026"),
            ("openrouter", "openai/gpt-oss-120b"),
        ]
    assert analyst.model == "openai/gpt-oss-20b"  # reported as the main provider's model

    plain = make_llm(Settings(_env_file=None, llm_provider="groq", groq_api_key="gsk_test_only"))  # type: ignore[call-arg]
    assert isinstance(plain, GroqProvider)  # no fallback keys: no wrapper

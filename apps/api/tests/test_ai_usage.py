"""AI usage reporting, per-call traces and the monthly AI budget."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from cortexbi_api.db import set_tenant
from cortexbi_api.models import ChatMessage, Conversation
from cortexbi_api.routers.chat import title_from
from cortexbi_core.agents.fake import ScriptedProvider
from cortexbi_core.agents.llm import ToolCall

from .test_ai import _ready_dataset


async def _conversation(client: httpx.AsyncClient, ws: str, dataset_id: str) -> str:
    conversation = (
        await client.post(f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id})
    ).json()
    return f"/api/v1/workspaces/{ws}/conversations/{conversation['id']}"


async def test_team_answer_stores_a_trace_and_the_usage_page_breaks_it_down(
    client: httpx.AsyncClient,
    queue: Any,
    llm: ScriptedProvider,
    services: Any,
    monkeypatch: pytest.MonkeyPatch,
    register: Any,
    first_workspace: Any,
) -> None:
    monkeypatch.setattr(services, "settings", services.settings.model_copy(update={"chat_mode": "team"}))
    await register(client, "usage@example.com")
    ws = await first_workspace(client)
    url = await _conversation(client, ws, await _ready_dataset(client, queue, ws))

    sql = "SELECT COUNT(*) AS n FROM data"
    llm.script = [
        [ToolCall("d1", "ask_data_analyst", {"task": "Count rows"})],
        [ToolCall("s1", "run_sql", {"sql": sql, "purpose": "count"})],
        "Counted.",
        "There are 600 rows.",
    ]
    await client.post(f"{url}/messages", json={"question": "How many rows?"})

    conversation = (await client.get(url)).json()
    assert conversation["title"] == "How many rows?"  # named after the first question
    artifacts = conversation["messages"][1]["artifacts"]
    assert artifacts["activity"] == [
        {"kind": "agent", "agent": "data_analyst", "status": "started", "task": "Count rows"},
        {"kind": "query", "index": 0},
        {"kind": "agent", "agent": "data_analyst", "status": "finished"},
    ]
    assert artifacts["queries"][0]["agent"] == "data_analyst"

    usage = conversation["messages"][1]["usage"]
    trace = usage["trace"]
    assert [e["agent"] for e in trace] == ["lead", "data_analyst", "data_analyst", "lead"]
    assert trace[0]["tool_calls"] == ["ask_data_analyst"]
    assert trace[1]["tool_calls"] == ["run_sql"]
    assert all(e["status"] == "ok" and e["model"] == "scripted" for e in trace)
    assert trace[1]["started_ms"] >= trace[0]["started_ms"]

    report = (await client.get(f"/api/v1/workspaces/{ws}/ai/usage?days=7")).json()
    assert report["totals"]["answers"] == 1
    assert report["totals"]["calls"] == 4
    assert len(report["daily"]) == 7
    agents = {row["name"]: row["calls"] for row in report["by_agent"]}
    assert agents == {"lead": 2, "data_analyst": 2}
    assert report["by_model"][0]["name"] == "scripted"
    assert report["budget_usd"] is None


async def test_monthly_budget_blocks_new_ai_work_once_reached(
    client: httpx.AsyncClient,
    queue: Any,
    llm: ScriptedProvider,
    services: Any,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "budget@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    url = await _conversation(client, ws, dataset_id)

    # Spend recorded earlier this month (written directly; scripted calls cost nothing).
    conversation_id = uuid.UUID(url.rsplit("/", 1)[1])
    async with services.sessions() as session:
        await set_tenant(session, uuid.UUID(ws))
        assert await session.get(Conversation, conversation_id) is not None
        session.add(
            ChatMessage(
                workspace_id=uuid.UUID(ws),
                conversation_id=conversation_id,
                seq=1,
                role="assistant",
                content="earlier answer",
                usage={"cost_usd": 1.25, "calls": 3, "model": "openai/gpt-oss-120b"},
            )
        )
        await session.commit()

    workspace_url = f"/api/v1/workspaces/{ws}"
    updated = (await client.patch(workspace_url, json={"ai_monthly_budget_usd": 1.0})).json()
    assert updated["ai_monthly_budget_usd"] == 1.0

    blocked = await client.post(f"{url}/messages", json={"question": "More?"})
    assert blocked.status_code == 402
    assert blocked.json()["type"].endswith("/ai_budget_exceeded")
    assert blocked.json()["budget_usd"] == 1.0
    assert "$1.25 of its $1.00" in blocked.json()["detail"]
    run = await client.post(f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset_id})
    assert run.status_code == 402

    report = (await client.get(f"/api/v1/workspaces/{ws}/ai/usage")).json()
    assert report["month_to_date_usd"] == 1.25
    assert report["budget_used_pct"] == 125.0
    assert report["by_model"][0]["name"] == "openai/gpt-oss-120b"  # pre-trace rows still count

    # Renaming leaves the limit alone; null removes it.
    renamed = (await client.patch(workspace_url, json={"name": "Renamed"})).json()
    assert renamed["ai_monthly_budget_usd"] == 1.0
    cleared = (await client.patch(workspace_url, json={"ai_monthly_budget_usd": None})).json()
    assert cleared["ai_monthly_budget_usd"] is None
    llm.script = ["Fine."]
    allowed = await client.post(f"{url}/messages", json={"question": "More?"})
    assert allowed.status_code == 200


def test_titles_are_cut_at_a_word_boundary() -> None:
    assert title_from("  Which   channel grew?\n") == "Which channel grew?"
    long = (
        "Compare revenue by region and channel for every quarter of 2025, "
        "then explain which drivers moved most"
    )
    title = title_from(long)
    assert len(title) <= 80
    assert title.endswith("\u2026")
    assert title == "Compare revenue by region and channel for every quarter of 2025, then explain\u2026"

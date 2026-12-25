"""Column roles: AI suggestions (counted as AI usage), validated saves, carry-over, roles and tenancy."""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from cortexbi_core.agents.fake import ScriptedProvider
from cortexbi_core.datasets.synthetic import retail_sales

from .test_ai import _ready_dataset

pytestmark = pytest.mark.integration


def _reply(**changes: dict[str, Any]) -> dict[str, Any]:
    """A modeler reply for the retail columns; ``changes`` overrides per column."""
    base = {
        "order_id": ("identifier", "none", "none"),
        "order_date": ("time", "none", "none"),
        "customer_id": ("entity", "none", "none"),
        "region": ("dimension", "none", "none"),
        "product": ("dimension", "none", "none"),
        "channel": ("dimension", "none", "none"),
        "customer_segment": ("dimension", "none", "none"),
        "units": ("metric", "volume", "sum"),
        "revenue": ("metric", "revenue", "sum"),
        "cost": ("metric", "cost", "sum"),
    }
    columns = []
    for name, (role, kind, aggregation) in base.items():
        item = {
            "column": name,
            "role": role,
            "kind": kind,
            "aggregation": aggregation,
            "label": "",
            "reason": "ok",
        }
        columns.append({**item, **changes.get(name, {})})
    return {"columns": columns}


async def _upload_version(
    client: httpx.AsyncClient, queue: Any, ws: str, dataset_id: str, drop: str | None = None
) -> None:
    frame = retail_sales(rows=600).frame
    if drop:
        frame = frame.drop(columns=[drop])
    buffer = io.StringIO()
    frame.to_csv(buffer, index=False)
    response = await client.post(
        f"/api/v1/workspaces/{ws}/datasets/{dataset_id}/versions",
        files={"file": ("retail.csv", buffer.getvalue().encode())},
    )
    assert response.status_code == 202
    await queue.drain()


async def test_suggest_review_save_and_carry_over(
    client: httpx.AsyncClient, queue: Any, llm: ScriptedProvider, register: Any, first_workspace: Any
) -> None:
    await register(client, "model@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    url = f"/api/v1/workspaces/{ws}/datasets/{dataset_id}"
    before = (await client.get(url)).json()["latest_version"]
    assert before["semantic_confirmed_at"] is None

    llm.script = [
        _reply(units={"aggregation": "mean", "label": "Units per order"}, channel={"role": "ignore"})
    ]
    suggestion = (await client.post(f"{url}/semantic-model/suggest")).json()
    assert suggestion["source"] == "ai"
    by = {c["column"]: c for c in suggestion["columns"]}
    assert by["units"]["aggregation"] == "mean"
    assert by["units"]["changed"] is True
    assert by["channel"]["role"] == "ignore"
    assert by["revenue"]["changed"] is False
    assert "channel" not in suggestion["semantic_model"]["dimensions"]

    # A proposal only: nothing saved yet.
    assert (await client.get(url)).json()["latest_version"]["semantic_model"] == before["semantic_model"]
    # ...but the AI call is counted like any other AI work.
    usage = (await client.get(f"/api/v1/workspaces/{ws}/ai/usage?days=1")).json()
    assert any(a["name"] == "modeler" and a["calls"] == 1 for a in usage["by_agent"])
    assert "other_cost_usd" in usage["daily"][0]

    # Invalid roles are refused with every reason.
    bad = dict(suggestion["semantic_model"], time_column="region")
    refused = await client.put(f"{url}/semantic-model", json=bad)
    assert refused.status_code == 422
    assert refused.json()["type"].endswith("/invalid_semantic_model")
    assert any("region" in p for p in refused.json()["problems"])

    saved = (await client.put(f"{url}/semantic-model", json=suggestion["semantic_model"])).json()
    assert saved["semantic_confirmed_at"] is not None
    assert saved["semantic_model"]["metrics"][-1]["aggregation"] == "mean"  # units, the volume metric

    # A new upload with the same columns keeps the confirmed roles...
    await _upload_version(client, queue, ws, dataset_id)
    carried = (await client.get(url)).json()["latest_version"]
    assert carried["version"] == 2
    assert carried["semantic_model"] == saved["semantic_model"]
    assert carried["semantic_confirmed_at"] is not None

    # ...but not when a column they rely on has gone: then the fresh automatic guess, unconfirmed.
    await _upload_version(client, queue, ws, dataset_id, drop="channel")
    await _upload_version(client, queue, ws, dataset_id, drop="units")
    fresh = (await client.get(url)).json()["latest_version"]
    assert fresh["version"] == 4
    assert fresh["semantic_confirmed_at"] is None
    assert "units" not in [m["column"] for m in fresh["semantic_model"]["metrics"]]


async def test_without_ai_the_automatic_guess_is_offered(
    client: httpx.AsyncClient, queue: Any, register: Any, first_workspace: Any
) -> None:
    await register(client, "rules@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    suggestion = (
        await client.post(f"/api/v1/workspaces/{ws}/datasets/{dataset_id}/semantic-model/suggest")
    ).json()
    assert suggestion["source"] == "rules"
    assert suggestion["note"] == "AI is turned off."
    assert suggestion["cost_usd"] == 0
    assert not any(c["changed"] for c in suggestion["columns"])


async def test_budget_roles_and_tenancy(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    llm: ScriptedProvider,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "owner-model@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    url = f"/api/v1/workspaces/{ws}/datasets/{dataset_id}"
    model = (await client.get(url)).json()["latest_version"]["semantic_model"]

    await client.patch(f"/api/v1/workspaces/{ws}", json={"ai_monthly_budget_usd": 0})
    over = await client.post(f"{url}/semantic-model/suggest")
    assert over.status_code == 402
    assert llm.requests == [], "no AI call once the budget is spent"
    await client.patch(f"/api/v1/workspaces/{ws}", json={"ai_monthly_budget_usd": None})

    viewer = make_client()
    await register(viewer, "viewer-model@example.com")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "viewer-model@example.com"})
    assert (await viewer.get(url)).status_code == 200
    assert (await viewer.post(f"{url}/semantic-model/suggest")).status_code == 403
    assert (await viewer.put(f"{url}/semantic-model", json=model)).status_code == 403

    outsider = make_client()
    await register(outsider, "outsider-model@example.com")
    other = await first_workspace(outsider)
    assert (await outsider.post(f"{url}/semantic-model/suggest")).status_code == 404
    foreign = f"/api/v1/workspaces/{other}/datasets/{dataset_id}"
    assert (await outsider.post(f"{foreign}/semantic-model/suggest")).status_code == 404
    assert (await outsider.put(f"{foreign}/semantic-model", json=model)).status_code == 404

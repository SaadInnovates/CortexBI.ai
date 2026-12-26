"""The public demo: a signed-in throwaway workspace with sample data, its limits, and its cleanup."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, update

from cortexbi_api import demo
from cortexbi_api.db import utcnow
from cortexbi_api.models import AnalysisRun, Dataset, User, Workspace
from cortexbi_api.services import InlineQueue, Services
from cortexbi_api.settings import Settings

pytestmark = pytest.mark.integration


async def _start(client: httpx.AsyncClient) -> str:
    response = await client.post("/api/v1/demo")
    assert response.status_code == 201, response.text
    return str(response.json()["workspace_id"])


async def test_a_visitor_gets_a_ready_workspace_with_an_analysis(
    client: httpx.AsyncClient, queue: InlineQueue
) -> None:
    ws = await _start(client)
    await queue.drain()

    me = (await client.get("/api/v1/auth/me")).json()
    assert me["name"] == "Demo visitor"
    assert me["email"].endswith("@" + demo.EMAIL_DOMAIN)
    assert me["demo_expires_at"]
    [workspace] = (await client.get("/api/v1/workspaces")).json()
    assert workspace["id"] == ws
    assert workspace["role"] == "editor"
    assert workspace["demo_expires_at"]
    assert workspace["ai_monthly_budget_usd"] == pytest.approx(0.10)

    datasets = (await client.get(f"/api/v1/workspaces/{ws}/datasets")).json()
    assert sorted(d["name"] for d in datasets) == ["Marketing spend", "Retail sales"]
    assert all(d["latest_version"]["status"] == "ready" for d in datasets)
    runs = (await client.get(f"/api/v1/workspaces/{ws}/runs")).json()
    assert len(runs) == 1, "the retail data is analysed straight away; marketing is left to try"
    assert runs[0]["status"] == "succeeded"
    assert runs[0]["params"]["scheduled"] is False

    # Everything a visitor would try works.
    marketing = next(d for d in datasets if d["name"] == "Marketing spend")
    started = await client.post(f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": marketing["id"]})
    assert started.status_code == 202
    dashboard = await client.post(f"/api/v1/workspaces/{ws}/dashboards", json={"name": "Mine"})
    assert dashboard.status_code == 201


async def test_a_demo_cant_reach_people_or_other_servers(
    client: httpx.AsyncClient, queue: InlineQueue, services: Services
) -> None:
    ws = await _start(client)
    await queue.drain()
    base = f"/api/v1/workspaces/{ws}"
    run_id = (await client.get(f"{base}/runs")).json()[0]["id"]
    me = (await client.get("/api/v1/auth/me")).json()

    refused = {
        "invite": await client.post(f"{base}/invitations", json={"email": "x@example.com", "role": "viewer"}),
        "channel": await client.post(
            f"{base}/notifications", json={"kind": "webhook", "name": "x", "url": "https://example.com"}
        ),
        "connection": await client.post(
            f"{base}/connections", json={"name": "x", "kind": "rest", "url": "https://example.com"}
        ),
        "api key": await client.post(f"{base}/api-keys", json={"name": "x"}),
        "budget": await client.patch(base, json={"ai_monthly_budget_usd": 1000}),
        "new workspace": await client.post("/api/v1/workspaces", json={"name": "Escape"}),
        "report email": await client.post(
            f"{base}/runs/{run_id}/report/email", json={"recipients": ["someone@example.com"]}
        ),
    }
    statuses = {name: response.status_code for name, response in refused.items()}
    assert set(statuses.values()) == {403}, statuses
    assert "isn't available in the demo" in refused["report email"].json()["detail"]
    assert services.mailer.outbox == []  # type: ignore[attr-defined]
    # No password opens the account (its made-up address isn't even accepted as a sign-in email).
    login = await client.post("/api/v1/auth/login", json={"email": me["email"], "password": "!google"})
    assert login.status_code in {401, 422}


async def test_the_ai_allowance_runs_out_with_a_demo_message(
    client: httpx.AsyncClient, queue: InlineQueue, services: Services
) -> None:
    ws = await _start(client)
    await queue.drain()
    async with services.sessions() as session:
        await session.execute(update(Workspace).values(ai_monthly_budget_usd=0.0))
        await session.commit()
    dataset = (await client.get(f"/api/v1/workspaces/{ws}/datasets")).json()[0]
    response = await client.post(f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset["id"]})
    assert response.status_code == 402
    assert "demo's AI allowance is used up" in response.json()["detail"]


async def test_demos_are_limited_per_visitor_and_in_total(
    settings: Settings, make_client: Callable[[], httpx.AsyncClient]
) -> None:
    settings.demo_per_ip_per_hour = 2
    visitor = make_client()
    assert (await visitor.post("/api/v1/demo")).status_code == 201
    assert (await visitor.post("/api/v1/demo")).status_code == 201
    assert (await visitor.post("/api/v1/demo")).status_code == 429

    settings.demo_per_ip_per_hour = 100
    settings.demo_max_active = 2
    busy = await make_client().post("/api/v1/demo")
    assert busy.status_code == 503
    assert "busy" in busy.json()["detail"]

    settings.demo_enabled = False
    assert (await make_client().post("/api/v1/demo")).status_code == 404


async def test_expired_demos_end_at_once_and_are_cleaned_up(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    register: Callable[..., object],
    queue: InlineQueue,
    services: Services,
    settings: Settings,
) -> None:
    ws = await _start(client)
    await queue.drain()
    files = Path(settings.local_storage_path) / "workspaces" / ws
    assert files.exists()
    # Someone else's real workspace must survive the cleanup.
    other = make_client()
    await register(other, "real@example.com")  # type: ignore[operator]

    async with services.sessions() as session:
        past = utcnow() - timedelta(minutes=1)
        await session.execute(
            update(Workspace).where(Workspace.demo_expires_at.is_not(None)).values(demo_expires_at=past)
        )
        await session.execute(
            update(User).where(User.demo_expires_at.is_not(None)).values(demo_expires_at=past)
        )
        await session.commit()

    # Ended straight away, before the cleanup runs: no access, and no new tokens.
    ended = await client.get("/api/v1/auth/me")
    assert ended.status_code == 401
    assert "demo has ended" in ended.json()["detail"]
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401

    async with services.sessions() as session:
        assert await demo.cleanup(session, services) == 1
    async with services.sessions() as session:
        assert (await session.scalars(select(Workspace.name))).all() == ["Test User's workspace"]
        assert [u.email for u in (await session.scalars(select(User))).all()] == ["real@example.com"]
        assert (await session.scalars(select(Dataset))).all() == []
        assert (await session.scalars(select(AnalysisRun))).all() == []
    assert not files.exists()
    assert (await other.get("/api/v1/workspaces")).status_code == 200

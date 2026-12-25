"""Proactive alerts: raised after analyses, de-duplicated, read state, schedules, roles and tenancy."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from cortexbi_api.alerting import run_due_schedules
from cortexbi_api.db import utcnow
from cortexbi_api.models import AnalysisSchedule
from cortexbi_api.services import Services

from .test_ai import _ready_dataset, _run

pytestmark = pytest.mark.integration


async def test_runs_raise_alerts_once_and_the_inbox_tracks_reads(
    client: httpx.AsyncClient, queue: Any, register: Any, first_workspace: Any
) -> None:
    await register(client, "alerts@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    base = f"/api/v1/workspaces/{ws}/alerts"

    assert (await client.get(f"{base}/unread")).json() == {"unread": 0, "critical": 0}
    run = await _run(client, queue, ws, dataset_id)
    assert run["status"] == "succeeded"

    inbox = (await client.get(base)).json()
    assert inbox["unread"] == len(inbox["items"]) > 0
    first = inbox["items"][0]
    assert first["dataset_name"] == "retail"
    assert first["run_id"] == run["id"]
    assert first["severity"] in ("info", "warning", "critical")
    assert first["title"]
    assert first["body"]
    kinds = {a["kind"] for a in inbox["items"]}
    assert "change" in kinds, "the synthetic data has a December revenue jump"
    order = {"critical": 0, "warning": 1, "info": 2}
    severities = [order[a["severity"]] for a in inbox["items"]]
    assert severities == sorted(severities), "newest first, most severe first within a run"

    # The run's own event log says how many alerts it raised.
    events = (await client.get(f"/api/v1/workspaces/{ws}/runs/{run['id']}/events")).text
    assert f"Raised {len(inbox['items'])} new alert" in events

    # Same data, same findings: a second run raises nothing new.
    await _run(client, queue, ws, dataset_id)
    assert len((await client.get(base)).json()["items"]) == len(inbox["items"])

    read = (await client.post(f"{base}/{first['id']}/read")).json()
    assert read["read_at"] is not None
    unread = (await client.get(f"{base}?unread=true")).json()
    assert first["id"] not in {a["id"] for a in unread["items"]}
    assert unread["unread"] == len(inbox["items"]) - 1

    assert (await client.post(f"{base}/read-all")).json() == {"marked": len(inbox["items"]) - 1}
    assert (await client.get(f"{base}/unread")).json()["unread"] == 0
    filtered = (await client.get(f"{base}?dataset_id={dataset_id}")).json()
    assert len(filtered["items"]) == len(inbox["items"])


async def test_schedules_queue_runs_and_respect_the_budget(
    client: httpx.AsyncClient, queue: Any, services: Services, register: Any, first_workspace: Any
) -> None:
    await register(client, "schedule@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    url = f"/api/v1/workspaces/{ws}/datasets/{dataset_id}/schedule"

    assert (await client.get(url)).json()["frequency"] == "off"
    weekly = (await client.put(url, json={"frequency": "weekly"})).json()
    assert weekly["frequency"] == "weekly"
    assert weekly["next_run_at"] is not None
    assert (await client.put(url, json={"frequency": "daily"})).json()["frequency"] == "daily"
    assert (await client.put(url, json={"frequency": "hourly"})).status_code == 422

    # Nothing is due yet.
    assert await run_due_schedules(services) == 0

    async def make_due() -> None:
        async with services.sessions() as session:
            await session.execute(
                update(AnalysisSchedule).values(next_run_at=utcnow() - timedelta(minutes=1))
            )
            await session.commit()

    await make_due()
    assert await run_due_schedules(services) == 1
    await queue.drain()
    runs = (await client.get(f"/api/v1/workspaces/{ws}/runs")).json()
    assert len(runs) == 1
    assert runs[0]["status"] == "succeeded"
    after = (await client.get(url)).json()
    assert after["last_run_at"] is not None
    assert after["next_run_at"] > after["last_run_at"], "claimed: the next tick will not re-run it"
    assert await run_due_schedules(services) == 0

    # A spent budget skips the run and says why, once per month.
    await client.patch(f"/api/v1/workspaces/{ws}", json={"ai_monthly_budget_usd": 0})
    for _ in range(2):
        await make_due()
        assert await run_due_schedules(services) == 0
    skipped = [
        a
        for a in (await client.get(f"/api/v1/workspaces/{ws}/alerts")).json()["items"]
        if a["kind"] == "system"
    ]
    assert len(skipped) == 1
    assert "skipped" in skipped[0]["title"]
    assert len((await client.get(f"/api/v1/workspaces/{ws}/runs")).json()) == 1, "no run while over budget"

    assert (await client.put(url, json={"frequency": "off"})).json() == {
        "frequency": "off",
        "next_run_at": None,
        "last_run_at": None,
        "report_recipients": [],
    }


async def test_roles_and_tenancy(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "owner-alerts@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    await _run(client, queue, ws, dataset_id)
    alert_id = (await client.get(f"/api/v1/workspaces/{ws}/alerts")).json()["items"][0]["id"]

    viewer = make_client()
    await register(viewer, "viewer-alerts@example.com")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "viewer-alerts@example.com"})
    assert (await viewer.get(f"/api/v1/workspaces/{ws}/alerts")).status_code == 200
    assert (await viewer.post(f"/api/v1/workspaces/{ws}/alerts/{alert_id}/read")).status_code == 200
    schedule = f"/api/v1/workspaces/{ws}/datasets/{dataset_id}/schedule"
    assert (await viewer.get(schedule)).status_code == 200
    assert (await viewer.put(schedule, json={"frequency": "daily"})).status_code == 403

    outsider = make_client()
    await register(outsider, "outsider-alerts@example.com")
    other = await first_workspace(outsider)
    assert (await outsider.get(f"/api/v1/workspaces/{ws}/alerts")).status_code == 404
    # Their own workspace sees none of the first workspace's alerts, and cannot touch them.
    assert (await outsider.get(f"/api/v1/workspaces/{other}/alerts")).json() == {"items": [], "unread": 0}
    assert (await outsider.post(f"/api/v1/workspaces/{other}/alerts/{alert_id}/read")).status_code == 404
    foreign = f"/api/v1/workspaces/{other}/datasets/{dataset_id}/schedule"
    assert (await outsider.put(foreign, json={"frequency": "daily"})).status_code == 404

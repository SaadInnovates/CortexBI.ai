"""API keys: made by admins, shown once, scoped to one workspace and capped in role."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from cortexbi_api.db import utcnow
from cortexbi_api.models import ApiKey, AuditLog
from cortexbi_api.services import Services

from .test_ai import _ready_dataset

pytestmark = pytest.mark.integration


def _bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def test_keys_are_shown_once_and_work_only_in_their_workspace(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    services: Services,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "keys-owner@example.com", "Kim")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    base = f"/api/v1/workspaces/{ws}/api-keys"

    created = await client.post(base, json={"name": "Nightly export"})
    assert created.status_code == 201
    body = created.json()
    key = body["key"]
    assert key.startswith("cbi_")
    assert len(key) > 40
    assert body["prefix"] == key[:12]
    assert body["role"] == "viewer", "read-only unless asked otherwise"
    assert body["created_by_name"] == "Kim"
    assert body["expires_at"] is not None, "90 days by default"

    listed = (await client.get(base)).json()
    assert [k["name"] for k in listed] == ["Nightly export"]
    assert "key" not in listed[0], "never shown again"
    async with services.sessions() as session:
        stored = await session.scalar(select(ApiKey))
        assert stored is not None
        assert key not in (stored.key_hash, stored.prefix), "only a hash is kept"

    # A bare client (no cookies) with the key reads this workspace...
    script = make_client()
    datasets = await script.get(f"/api/v1/workspaces/{ws}/datasets", headers=_bearer(key))
    assert datasets.status_code == 200
    assert [d["id"] for d in datasets.json()] == [dataset_id]
    listed = (await client.get(base)).json()
    assert listed[0]["last_used_at"] is not None

    # ...but can't change anything as a viewer key,
    run = await script.post(
        f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset_id}, headers=_bearer(key)
    )
    assert run.status_code == 403
    # can't act as the person outside the workspace's endpoints,
    assert (await script.get("/api/v1/auth/me", headers=_bearer(key))).status_code == 403
    assert (await script.get("/api/v1/workspaces", headers=_bearer(key))).status_code == 403
    # can't manage keys or members,
    assert (await script.get(base, headers=_bearer(key))).status_code == 403
    # and can't reach another workspace, even one its maker belongs to.
    second = (await client.post("/api/v1/workspaces", json={"name": "Second"})).json()["id"]
    other = await script.get(f"/api/v1/workspaces/{second}/datasets", headers=_bearer(key))
    assert other.status_code == 404

    # Unknown, malformed and revoked keys are refused.
    assert (
        await script.get(f"/api/v1/workspaces/{ws}/datasets", headers=_bearer("cbi_nope"))
    ).status_code == 401
    assert (await client.delete(f"{base}/{body['id']}")).status_code == 204
    revoked = await script.get(f"/api/v1/workspaces/{ws}/datasets", headers=_bearer(key))
    assert revoked.status_code == 401
    assert revoked.json()["detail"] == "Invalid API key"
    assert (await client.get(base)).json() == []
    assert (await client.delete(f"{base}/{body['id']}")).status_code == 404

    async with services.sessions() as session:
        actions = set(await session.scalars(select(AuditLog.action).where(AuditLog.target_type == "api_key")))
    assert actions == {"api_key.created", "api_key.revoked"}


async def test_editor_keys_write_and_expired_keys_stop(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    services: Services,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "keys-editor@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    base = f"/api/v1/workspaces/{ws}/api-keys"
    key = (await client.post(base, json={"name": "CI", "role": "editor", "expires_in_days": None})).json()
    assert key["expires_at"] is None

    script = make_client()
    run = await script.post(
        f"/api/v1/workspaces/{ws}/runs", json={"dataset_id": dataset_id}, headers=_bearer(key["key"])
    )
    assert run.status_code == 202
    await queue.drain()

    # Admin roles can't be given to a key; nor odd lifetimes.
    assert (await client.post(base, json={"name": "x", "role": "admin"})).status_code == 422
    assert (await client.post(base, json={"name": "x", "expires_in_days": 7})).status_code == 422
    assert (await client.post(base, json={"name": ""})).status_code == 422

    async with services.sessions() as session:
        await session.execute(update(ApiKey).values(expires_at=utcnow() - timedelta(minutes=1)))
        await session.commit()
    expired = await script.get(f"/api/v1/workspaces/{ws}/datasets", headers=_bearer(key["key"]))
    assert expired.status_code == 401
    assert "expired" in expired.json()["detail"]
    assert (await client.get(base)).json()[0]["expired"] is True


async def test_a_key_never_has_more_than_its_maker_has_now(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "keys-boss@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    admin = make_client()
    await register(admin, "keys-admin@example.com", "Ade")
    await client.post(
        f"/api/v1/workspaces/{ws}/members", json={"email": "keys-admin@example.com", "role": "admin"}
    )
    members = (await client.get(f"/api/v1/workspaces/{ws}/members")).json()
    ade = next(m for m in members if m["name"] == "Ade")

    key = (
        await admin.post(f"/api/v1/workspaces/{ws}/api-keys", json={"name": "Ade's", "role": "editor"})
    ).json()
    script = make_client()
    runs_url = f"/api/v1/workspaces/{ws}/runs"
    assert (
        await script.post(runs_url, json={"dataset_id": dataset_id}, headers=_bearer(key["key"]))
    ).status_code == 202
    await queue.drain()

    # Demoted to viewer: the editor key can only read now.
    await client.patch(f"/api/v1/workspaces/{ws}/members/{ade['user_id']}", json={"role": "viewer"})
    assert (
        await script.post(runs_url, json={"dataset_id": dataset_id}, headers=_bearer(key["key"]))
    ).status_code == 403
    assert (await script.get(runs_url, headers=_bearer(key["key"]))).status_code == 200

    # Removed from the workspace: the key stops working there.
    await client.delete(f"/api/v1/workspaces/{ws}/members/{ade['user_id']}")
    assert (await script.get(runs_url, headers=_bearer(key["key"]))).status_code == 404

    # Viewers and editors can't make keys at all.
    viewer = make_client()
    await register(viewer, "keys-viewer@example.com")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "keys-viewer@example.com"})
    assert (await viewer.post(f"/api/v1/workspaces/{ws}/api-keys", json={"name": "mine"})).status_code == 403

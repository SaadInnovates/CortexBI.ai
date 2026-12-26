from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.integration
CSV = b"order_date,region,revenue\n2025-01-01,North,10\n2025-01-02,South,12\n"


async def test_roles_gate_actions(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "owner@example.com", "Owner")
    ws = await first_workspace(client)
    viewer = make_client()
    await register(viewer, "viewer@example.com", "Viewer")

    added = await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "viewer@example.com"})
    assert added.status_code == 201
    assert added.json()["role"] == "viewer"

    # Viewers can read but not write.
    assert (await viewer.get(f"/api/v1/workspaces/{ws}/datasets")).status_code == 200
    upload = await viewer.post(f"/api/v1/workspaces/{ws}/datasets", files={"file": ("s.csv", CSV)})
    assert upload.status_code == 403
    assert (await viewer.get(f"/api/v1/workspaces/{ws}/audit")).status_code == 403

    # Promote to admin: may manage members but cannot mint owners.
    viewer_id = added.json()["user_id"]
    promoted = await client.patch(f"/api/v1/workspaces/{ws}/members/{viewer_id}", json={"role": "admin"})
    assert promoted.status_code == 200
    me = (await client.get("/api/v1/auth/me")).json()
    grant_owner = await viewer.patch(f"/api/v1/workspaces/{ws}/members/{viewer_id}", json={"role": "owner"})
    assert grant_owner.status_code == 403
    demote_owner = await viewer.delete(f"/api/v1/workspaces/{ws}/members/{me['id']}")
    assert demote_owner.status_code == 403

    actions = [e["action"] for e in (await client.get(f"/api/v1/workspaces/{ws}/audit")).json()]
    assert "member.added" in actions
    assert "member.role_changed" in actions


async def test_audit_log_pages_filters_and_stays_in_its_workspace(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "auditor@example.com", "Audrey")
    ws = await first_workspace(client)
    for i in range(3):
        await register(make_client(), f"a{i}@example.com")
        added = await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": f"a{i}@example.com"})
        assert added.status_code == 201
    base = f"/api/v1/workspaces/{ws}/audit"

    everything = (await client.get(base)).json()
    assert [e["action"] for e in everything[:3]] == ["member.added"] * 3, "newest first"
    assert everything[0]["actor_name"] == "Audrey"
    assert everything[0]["actor_email"] == "auditor@example.com"

    first = (await client.get(base, params={"limit": 2})).json()
    second = (await client.get(base, params={"limit": 2, "before": first[-1]["id"]})).json()
    assert len(first) == 2
    assert second, "an older page exists"
    assert max(e["id"] for e in second) < min(e["id"] for e in first)
    assert {e["id"] for e in first + second} <= {e["id"] for e in everything}

    exact = (await client.get(base, params={"action": "member.added"})).json()
    assert len(exact) == 3
    group = (await client.get(base, params={"action": "member."})).json()
    assert {e["action"] for e in group} == {"member.added"}
    assert (await client.get(base, params={"action": "x'; drop table"})).status_code == 422
    assert (await client.get(base, params={"limit": 0})).status_code == 422

    # Another workspace's admin sees none of it.
    other = make_client()
    await register(other, "other-auditor@example.com")
    other_ws = await first_workspace(other)
    assert (await other.get(base)).status_code == 404
    theirs = (await other.get(f"/api/v1/workspaces/{other_ws}/audit")).json()
    assert not {e["id"] for e in theirs} & {e["id"] for e in everything}


async def test_last_owner_is_protected(
    client: httpx.AsyncClient, register: Any, first_workspace: Any
) -> None:
    owner = await register(client, "solo@example.com")
    ws = await first_workspace(client)
    response = await client.patch(
        f"/api/v1/workspaces/{ws}/members/{owner['user']['id']}", json={"role": "viewer"}
    )
    assert response.status_code == 409


async def test_other_tenants_get_404_not_403(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "a@example.com")
    ws_a = await first_workspace(client)
    outsider = make_client()
    await register(outsider, "b@example.com")

    for path in ("", "/datasets", "/members", "/runs"):
        response = await outsider.get(f"/api/v1/workspaces/{ws_a}{path}")
        assert response.status_code == 404, path  # existence is not confirmed

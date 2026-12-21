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

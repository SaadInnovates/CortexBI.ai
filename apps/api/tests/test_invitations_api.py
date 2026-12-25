"""Email invitations: invite, preview, sign up or sign in, accept; resend, withdraw, expiry, roles."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, update

from cortexbi_api.db import utcnow
from cortexbi_api.mail import LogMailer, MemoryMailer
from cortexbi_api.models import AuditLog, Invitation
from cortexbi_api.services import InlineQueue, Services

PASSWORD = "correct-horse-battery"  # noqa: S105 - the shared test password
LINK = re.compile(r"http://localhost:3000/invite/([\w-]+)")


async def _owner(client: httpx.AsyncClient, register: Any, first_workspace: Any, email: str) -> str:
    await register(client, email, "Olivia Owner")
    workspace: str = await first_workspace(client)
    await client.patch(f"/api/v1/workspaces/{workspace}", json={"name": "Acme Analytics"})
    return workspace


async def _invite(client: httpx.AsyncClient, ws: str, email: str, role: str = "editor") -> dict[str, Any]:
    response = await client.post(f"/api/v1/workspaces/{ws}/invitations", json={"email": email, "role": role})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _outbox(services: Services) -> MemoryMailer:
    assert isinstance(services.mailer, MemoryMailer)
    return services.mailer


async def test_a_new_person_signs_up_from_the_email_and_joins_the_workspace(
    client: httpx.AsyncClient,
    make_client: Any,
    services: Services,
    queue: InlineQueue,
    register: Any,
    first_workspace: Any,
) -> None:
    ws = await _owner(client, register, first_workspace, "owner-inv@example.com")
    invited = await _invite(client, ws, "New.Person@Example.com")
    assert (invited["email"], invited["role"], invited["emailed"]) == (
        "new.person@example.com",
        "editor",
        True,
    )
    assert invited["invited_by_name"] == "Olivia Owner"

    await queue.drain()
    [email] = _outbox(services).outbox
    assert email.to == "new.person@example.com"
    assert email.subject == "Olivia Owner invited you to Acme Analytics on CortexBI"
    match = LINK.search(email.text)
    assert match is not None
    token = match.group(1)
    assert invited["link"].endswith(token)
    assert email.html is not None
    assert token in email.html

    guest = make_client()
    preview = (await guest.get(f"/api/v1/invitations/{token}")).json()
    assert preview == {
        "workspace_name": "Acme Analytics",
        "invited_by_name": "Olivia Owner",
        "email": "new.person@example.com",
        "role": "editor",
        "expired": False,
        "account_exists": False,
    }

    signup = {
        "email": "new.person@example.com",
        "name": "Nia",
        "password": PASSWORD,
        "invitation_token": token,
    }
    assert (await guest.post("/api/v1/auth/register", json=signup)).status_code == 201
    workspaces = (await guest.get("/api/v1/workspaces")).json()
    assert [(w["id"], w["role"]) for w in workspaces] == [(ws, "editor")], "no empty workspace of their own"

    assert (await client.get(f"/api/v1/workspaces/{ws}/invitations")).json() == []
    assert (await guest.get(f"/api/v1/invitations/{token}")).status_code == 404, "a used link stops working"
    async with services.sessions() as session:
        actions = (await session.scalars(select(AuditLog.action).where(AuditLog.workspace_id == ws))).all()
    assert {"invitation.created", "invitation.accepted", "user.registered"} <= set(actions)


async def test_an_existing_account_accepts_only_with_the_invited_address(
    client: httpx.AsyncClient, make_client: Any, register: Any, first_workspace: Any
) -> None:
    ws = await _owner(client, register, first_workspace, "owner-inv2@example.com")
    invitee = make_client()
    await register(invitee, "invitee@example.com", "Ivy")
    stranger = make_client()
    await register(stranger, "stranger@example.com", "Sam")

    token = (await _invite(client, ws, "invitee@example.com", role="viewer"))["link"].rsplit("/", 1)[1]
    assert (await invitee.get(f"/api/v1/invitations/{token}")).json()["account_exists"] is True

    refused = await stranger.post(f"/api/v1/invitations/{token}/accept")
    assert refused.status_code == 403
    assert "invitee@example.com" in refused.json()["detail"]
    assert (await make_client().post(f"/api/v1/invitations/{token}/accept")).status_code == 401

    accepted = await invitee.post(f"/api/v1/invitations/{token}/accept")
    assert accepted.json() == {"workspace_id": ws}
    roles = {w["id"]: w["role"] for w in (await invitee.get("/api/v1/workspaces")).json()}
    assert roles[ws] == "viewer"
    assert (await invitee.post(f"/api/v1/invitations/{token}/accept")).status_code == 404

    again = await client.post(f"/api/v1/workspaces/{ws}/invitations", json={"email": "invitee@example.com"})
    assert again.status_code == 409
    assert "already a member" in again.json()["detail"]


async def test_resend_replaces_the_link_and_old_or_expired_links_fail(
    client: httpx.AsyncClient, make_client: Any, services: Services, register: Any, first_workspace: Any
) -> None:
    ws = await _owner(client, register, first_workspace, "owner-inv3@example.com")
    first = await _invite(client, ws, "late@example.com")
    old_token = first["link"].rsplit("/", 1)[1]

    resent = (await client.post(f"/api/v1/workspaces/{ws}/invitations/{first['id']}/resend")).json()
    new_token = resent["link"].rsplit("/", 1)[1]
    assert new_token != old_token
    guest = make_client()
    assert (await guest.get(f"/api/v1/invitations/{old_token}")).status_code == 404
    assert (await guest.get(f"/api/v1/invitations/{new_token}")).status_code == 200

    # Inviting the same address again also replaces the link, and changes the role.
    again = await _invite(client, ws, "late@example.com", role="admin")
    assert again["id"] == first["id"]
    listed = (await client.get(f"/api/v1/workspaces/{ws}/invitations")).json()
    assert [(i["email"], i["role"], i["link"]) for i in listed] == [("late@example.com", "admin", None)]
    token = again["link"].rsplit("/", 1)[1]

    async with services.sessions() as session:
        await session.execute(update(Invitation).values(expires_at=utcnow() - timedelta(minutes=1)))
        await session.commit()
    assert (await guest.get(f"/api/v1/invitations/{token}")).json()["expired"] is True
    signup = {"email": "late@example.com", "name": "Lee", "password": PASSWORD, "invitation_token": token}
    expired = await guest.post("/api/v1/auth/register", json=signup)
    assert expired.status_code == 410
    assert expired.json()["type"].endswith("/invitation_expired")
    assert (
        await guest.post("/api/v1/auth/login", json={"email": "late@example.com", "password": PASSWORD})
    ).status_code == 401, "a refused signup creates no account"
    assert (await client.get(f"/api/v1/workspaces/{ws}/invitations")).json()[0]["expired"] is True

    assert (await client.delete(f"/api/v1/workspaces/{ws}/invitations/{first['id']}")).status_code == 204
    assert (await guest.get(f"/api/v1/invitations/{token}")).status_code == 404


async def test_only_admins_invite_and_only_owners_invite_owners(
    client: httpx.AsyncClient,
    make_client: Any,
    services: Services,
    queue: InlineQueue,
    register: Any,
    first_workspace: Any,
) -> None:
    ws = await _owner(client, register, first_workspace, "owner-inv4@example.com")
    admin, editor = make_client(), make_client()
    await register(admin, "admin-inv@example.com", "Ada")
    await register(editor, "editor-inv@example.com", "Ed")
    members = f"/api/v1/workspaces/{ws}/members"
    await client.post(members, json={"email": "admin-inv@example.com", "role": "admin"})
    await client.post(members, json={"email": "editor-inv@example.com", "role": "editor"})

    base = f"/api/v1/workspaces/{ws}/invitations"
    assert (await editor.get(base)).status_code == 403
    assert (await editor.post(base, json={"email": "x@example.com"})).status_code == 403
    assert (await admin.post(base, json={"email": "boss@example.com", "role": "owner"})).status_code == 403
    assert (await admin.post(base, json={"email": "helper@example.com"})).status_code == 201

    outsider = make_client()
    await register(outsider, "outsider-inv@example.com")
    assert (await outsider.get(base)).status_code == 404

    # Without SMTP settings nothing is emailed; the admin gets the link to share instead.
    services.mailer = LogMailer()
    shared = (await client.post(base, json={"email": "nomail@example.com"})).json()
    assert (shared["emailed"], shared["link"].startswith("http://localhost:3000/invite/")) == (False, True)
    assert [job for job, _ in queue.pending].count("send_email") == 1, (
        "only the invite sent with SMTP queued mail"
    )

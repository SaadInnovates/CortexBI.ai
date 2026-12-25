"""Invitation tokens: issue, find, email and accept. Used by the invitations router and signup."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import audit
from .db import utcnow
from .errors import AppError, Forbidden, NotFound
from .mail import invitation_email
from .models import Invitation, Membership, Role, User, Workspace
from .security import hash_refresh_token as sha256_hex
from .services import Services

TOKEN_MAX_LENGTH = 64


class InvitationExpiredError(AppError):
    status, code, title = 410, "invitation_expired", "Invitation expired"


def new_token(invitation: Invitation, services: Services, now: datetime | None = None) -> str:
    """Give the invitation a fresh token and expiry (creating or resending); returns the token."""
    token = secrets.token_urlsafe(24)
    now = now or utcnow()
    invitation.token_hash = sha256_hex(token)
    invitation.sent_at = now
    invitation.expires_at = now + timedelta(days=services.settings.invitation_ttl_days)
    return token


def link(services: Services, token: str) -> str:
    return f"{services.settings.web_url.rstrip('/')}/invite/{token}"


def is_expired(invitation: Invitation, now: datetime | None = None) -> bool:
    return invitation.expires_at <= (now or utcnow())


async def find(session: AsyncSession, token: str) -> Invitation:
    invitation = None
    if 0 < len(token) <= TOKEN_MAX_LENGTH:
        invitation = await session.scalar(
            select(Invitation).where(Invitation.token_hash == sha256_hex(token))
        )
    if invitation is None:
        raise NotFound(
            "This invitation link isn't valid. It may have been withdrawn, replaced by a newer one, or used."
        )
    return invitation


async def send(
    services: Services, invitation: Invitation, token: str, *, inviter: str, workspace: str
) -> bool:
    """Queue the invitation email. False when the server can't send mail, so the admin shares the link."""
    if not services.mailer.configured:
        return False
    email = invitation_email(
        to=invitation.email,
        inviter=inviter,
        workspace=workspace,
        role=invitation.role,
        link=link(services, token),
        days=services.settings.invitation_ttl_days,
    )
    await services.queue.enqueue(
        "send_email", to=email.to, subject=email.subject, text=email.text, html=email.html
    )
    return True


async def accept(session: AsyncSession, invitation: Invitation, user: User, *, ip: str | None) -> uuid.UUID:
    """Join the invited workspace. The link only works for the address it was sent to."""
    if is_expired(invitation):
        raise InvitationExpiredError(
            "This invitation has expired. Ask the person who invited you to send a new one."
        )
    if user.email.lower() != invitation.email:
        raise Forbidden(
            f"This invitation is for {invitation.email}, but you're signed in as {user.email}. "
            "Sign in with the invited address to accept it."
        )
    workspace_id = invitation.workspace_id
    existing = await session.scalar(
        select(Membership).where(Membership.workspace_id == workspace_id, Membership.user_id == user.id)
    )
    if existing is None:
        session.add(Membership(workspace_id=workspace_id, user_id=user.id, role=Role(invitation.role)))
    audit.record(
        session,
        "invitation.accepted",
        actor_id=user.id,
        workspace_id=workspace_id,
        target_type="user",
        target_id=user.id,
        ip=ip,
        role=invitation.role,
        already_member=existing is not None,
    )
    await session.delete(invitation)
    return workspace_id


async def workspace_name(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    workspace = await session.get(Workspace, workspace_id)
    return workspace.name if workspace is not None else "a workspace"

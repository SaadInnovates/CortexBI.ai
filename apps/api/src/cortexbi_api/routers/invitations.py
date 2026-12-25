"""Email invitations: admins invite by address; the invitee opens the link and joins.

Works for people with and without an account. Accepting needs the invited address, so a
forwarded link is useless to anyone else. Tokens are stored as hashes and shown once.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, status
from sqlalchemy import func, select

from .. import audit, invites
from ..deps import AdminCtx, CurrentUser, ServicesDep, SessionDep, client_ip
from ..errors import Conflict, Forbidden, NotFound
from ..models import Invitation, Membership, Role, User
from ..ratelimit import enforce
from ..schemas import AcceptedOut, InvitationIn, InvitationOut, InvitationPreview

router = APIRouter(prefix="/workspaces/{workspace_id}/invitations", tags=["invitations"])
public = APIRouter(prefix="/invitations", tags=["invitations"])

MAX_PENDING = 100
INVITES_PER_HOUR = 30
PREVIEWS_PER_MINUTE = 30


def _out(
    invitation: Invitation, inviter: str | None, *, link: str | None = None, emailed: bool = False
) -> InvitationOut:
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=Role(invitation.role),
        invited_by_name=inviter,
        sent_at=invitation.sent_at,
        expires_at=invitation.expires_at,
        expired=invites.is_expired(invitation),
        link=link,
        emailed=emailed,
    )


async def _get(ctx: AdminCtx, invitation_id: uuid.UUID) -> Invitation:
    invitation = await ctx.session.scalar(
        select(Invitation).where(Invitation.id == invitation_id, Invitation.workspace_id == ctx.workspace_id)
    )
    if invitation is None:
        raise NotFound("Invitation not found")
    return invitation


async def _issue(
    ctx: AdminCtx, services: ServicesDep, invitation: Invitation, request: Request, action: str
) -> InvitationOut:
    await enforce(services.redis, f"invite:{ctx.workspace_id}", limit=INVITES_PER_HOUR, window_seconds=3600)
    token = invites.new_token(invitation, services)
    invitation.invited_by = ctx.user.id
    audit.record(
        ctx.session,
        action,
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="invitation",
        target_id=invitation.id,
        ip=client_ip(request),
        email=invitation.email,
        role=invitation.role,
    )
    await ctx.session.commit()
    name = await invites.workspace_name(ctx.session, ctx.workspace_id)
    emailed = await invites.send(services, invitation, token, inviter=ctx.user.name, workspace=name)
    return _out(invitation, ctx.user.name, link=invites.link(services, token), emailed=emailed)


@router.get("")
async def list_invitations(ctx: AdminCtx) -> list[InvitationOut]:
    rows = await ctx.session.execute(
        select(Invitation, User.name)
        .outerjoin(User, User.id == Invitation.invited_by)
        .where(Invitation.workspace_id == ctx.workspace_id)
        .order_by(Invitation.created_at.desc())
    )
    return [_out(invitation, inviter) for invitation, inviter in rows.all()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def invite(body: InvitationIn, request: Request, ctx: AdminCtx, services: ServicesDep) -> InvitationOut:
    if body.role is Role.OWNER and ctx.role is not Role.OWNER:
        raise Forbidden("Only owners can invite another owner")
    member = await ctx.session.scalar(
        select(User.id)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.workspace_id == ctx.workspace_id, func.lower(User.email) == body.email)
    )
    if member is not None:
        raise Conflict(f"{body.email} is already a member of this workspace")
    invitation = await ctx.session.scalar(
        select(Invitation).where(Invitation.workspace_id == ctx.workspace_id, Invitation.email == body.email)
    )
    if invitation is None:
        pending = await ctx.session.scalar(
            select(func.count()).where(Invitation.workspace_id == ctx.workspace_id)
        )
        if int(pending or 0) >= MAX_PENDING:
            raise Conflict(f"A workspace can have {MAX_PENDING} open invitations. Withdraw some first.")
        invitation = Invitation(id=uuid.uuid4(), workspace_id=ctx.workspace_id, email=body.email)
        ctx.session.add(invitation)
    # Inviting the same address again sends a fresh link (the old one stops working) with this role.
    invitation.role = body.role
    return await _issue(ctx, services, invitation, request, "invitation.created")


@router.post("/{invitation_id}/resend")
async def resend(
    invitation_id: uuid.UUID, request: Request, ctx: AdminCtx, services: ServicesDep
) -> InvitationOut:
    invitation = await _get(ctx, invitation_id)
    if Role(invitation.role) is Role.OWNER and ctx.role is not Role.OWNER:
        raise Forbidden("Only owners can resend an invitation to become an owner")
    return await _issue(ctx, services, invitation, request, "invitation.resent")


@router.delete("/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw(invitation_id: uuid.UUID, request: Request, ctx: AdminCtx) -> None:
    invitation = await _get(ctx, invitation_id)
    await ctx.session.delete(invitation)
    audit.record(
        ctx.session,
        "invitation.withdrawn",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="invitation",
        target_id=invitation.id,
        ip=client_ip(request),
        email=invitation.email,
    )
    await ctx.session.commit()


@public.get("/{token}")
async def preview(
    token: str, request: Request, session: SessionDep, services: ServicesDep
) -> InvitationPreview:
    await enforce(services.redis, f"invite-view:{client_ip(request)}", limit=PREVIEWS_PER_MINUTE)
    invitation = await invites.find(session, token)
    inviter = await session.get(User, invitation.invited_by) if invitation.invited_by else None
    account = await session.scalar(select(User.id).where(func.lower(User.email) == invitation.email))
    return InvitationPreview(
        workspace_name=await invites.workspace_name(session, invitation.workspace_id),
        invited_by_name=inviter.name if inviter else None,
        email=invitation.email,
        role=Role(invitation.role),
        expired=invites.is_expired(invitation),
        account_exists=account is not None,
    )


@public.post("/{token}/accept")
async def accept(
    token: str, request: Request, user: CurrentUser, session: SessionDep, services: ServicesDep
) -> AcceptedOut:
    await enforce(services.redis, f"invite-view:{client_ip(request)}", limit=PREVIEWS_PER_MINUTE)
    invitation = await invites.find(session, token)
    workspace_id = await invites.accept(session, invitation, user, ip=client_ip(request))
    await session.commit()
    return AcceptedOut(workspace_id=workspace_id)

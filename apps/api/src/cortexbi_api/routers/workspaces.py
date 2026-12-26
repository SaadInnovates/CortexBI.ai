"""Workspaces, membership and role management, audit log."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, status
from sqlalchemy import func, select

from .. import audit, demo
from ..deps import AdminCtx, CurrentUser, SessionDep, ViewerCtx, client_ip
from ..errors import Conflict, Forbidden, NotFound
from ..models import AuditLog, Membership, ReviewPolicy, Role, User, Workspace
from ..schemas import AuditOut, MemberIn, MemberOut, RoleIn, WorkspaceIn, WorkspaceOut, WorkspaceUpdate
from .auth import slugify

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _out(workspace: Workspace, role: Role) -> WorkspaceOut:
    return WorkspaceOut(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        role=role,
        review_policy=ReviewPolicy(workspace.review_policy or ReviewPolicy.AUTO),
        ai_monthly_budget_usd=workspace.ai_monthly_budget_usd,
        created_at=workspace.created_at,
        demo_expires_at=workspace.demo_expires_at,
    )


@router.get("")
async def list_workspaces(user: CurrentUser, session: SessionDep) -> list[WorkspaceOut]:
    rows = await session.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == user.id)
        .order_by(Workspace.created_at)
    )
    return [_out(workspace, Role(role)) for workspace, role in rows.all()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_workspace(
    body: WorkspaceIn, request: Request, user: CurrentUser, session: SessionDep
) -> WorkspaceOut:
    demo.forbid_demo_user(user)  # a demo visitor's only workspace is the one that expires with them
    workspace = Workspace(name=body.name, slug=slugify(body.name), created_by=user.id)
    session.add(workspace)
    await session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER))
    audit.record(
        session, "workspace.created", actor_id=user.id, workspace_id=workspace.id, ip=client_ip(request)
    )
    await session.commit()
    return _out(workspace, Role.OWNER)


@router.get("/{workspace_id}")
async def get_workspace(ctx: ViewerCtx) -> WorkspaceOut:
    workspace = await ctx.session.get(Workspace, ctx.workspace_id)
    if workspace is None:
        raise NotFound()
    return _out(workspace, ctx.role)


@router.patch("/{workspace_id}")
async def update_workspace(body: WorkspaceUpdate, request: Request, ctx: AdminCtx) -> WorkspaceOut:
    workspace = await ctx.session.get(Workspace, ctx.workspace_id)
    if workspace is None:
        raise NotFound()
    changes = body.model_dump(exclude_none=True, mode="json")
    if "name" in changes:
        workspace.name = changes["name"]
    if "review_policy" in changes:
        workspace.review_policy = ReviewPolicy(changes["review_policy"])
    if "ai_monthly_budget_usd" in body.model_fields_set:  # null clears the limit
        workspace.ai_monthly_budget_usd = body.ai_monthly_budget_usd
        changes["ai_monthly_budget_usd"] = body.ai_monthly_budget_usd
    audit.record(
        ctx.session,
        "workspace.updated",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        ip=client_ip(request),
        **changes,
    )
    await ctx.session.commit()
    return _out(workspace, ctx.role)


@router.get("/{workspace_id}/members")
async def list_members(ctx: ViewerCtx) -> list[MemberOut]:
    rows = await ctx.session.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == ctx.workspace_id)
        .order_by(Membership.created_at)
    )
    return [
        MemberOut(user_id=u.id, email=u.email, name=u.name, role=Role(m.role), joined_at=m.created_at)
        for m, u in rows.all()
    ]


async def _owner_count(ctx: AdminCtx) -> int:
    count = await ctx.session.scalar(
        select(func.count()).where(Membership.workspace_id == ctx.workspace_id, Membership.role == Role.OWNER)
    )
    return int(count or 0)


def _check_grant(ctx: AdminCtx, role: Role) -> None:
    if role is Role.OWNER and ctx.role is not Role.OWNER:
        raise Forbidden("Only owners can grant the owner role")


@router.post("/{workspace_id}/members", status_code=status.HTTP_201_CREATED)
async def add_member(body: MemberIn, request: Request, ctx: AdminCtx) -> MemberOut:
    _check_grant(ctx, body.role)
    user = await ctx.session.scalar(select(User).where(User.email == body.email.lower()))
    if user is None:
        # Email invitations for not-yet-registered users arrive in Phase 5.
        raise NotFound("No account with that email")
    existing = await ctx.session.scalar(
        select(Membership).where(Membership.workspace_id == ctx.workspace_id, Membership.user_id == user.id)
    )
    if existing is not None:
        raise Conflict("Already a member")
    membership = Membership(workspace_id=ctx.workspace_id, user_id=user.id, role=body.role)
    ctx.session.add(membership)
    audit.record(
        ctx.session,
        "member.added",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
        role=body.role.value,
    )
    await ctx.session.commit()
    return MemberOut(
        user_id=user.id, email=user.email, name=user.name, role=body.role, joined_at=membership.created_at
    )


async def _membership(ctx: AdminCtx, user_id: uuid.UUID) -> Membership:
    membership = await ctx.session.scalar(
        select(Membership).where(Membership.workspace_id == ctx.workspace_id, Membership.user_id == user_id)
    )
    if membership is None:
        raise NotFound("Member not found")
    return membership


@router.patch("/{workspace_id}/members/{user_id}")
async def change_role(user_id: uuid.UUID, body: RoleIn, request: Request, ctx: AdminCtx) -> MemberOut:
    membership = await _membership(ctx, user_id)
    current = Role(membership.role)
    _check_grant(ctx, body.role)
    if current is Role.OWNER and ctx.role is not Role.OWNER:
        raise Forbidden("Only owners can change an owner's role")
    if current is Role.OWNER and body.role is not Role.OWNER and await _owner_count(ctx) <= 1:
        raise Conflict("A workspace must keep at least one owner")
    membership.role = body.role
    audit.record(
        ctx.session,
        "member.role_changed",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="user",
        target_id=user_id,
        ip=client_ip(request),
        old=current.value,
        new=body.role.value,
    )
    await ctx.session.commit()
    user = await ctx.session.get(User, user_id)
    if user is None:  # unreachable while the membership FK holds
        raise NotFound("Member not found")
    return MemberOut(
        user_id=user.id, email=user.email, name=user.name, role=body.role, joined_at=membership.created_at
    )


@router.delete("/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(user_id: uuid.UUID, request: Request, ctx: AdminCtx) -> None:
    membership = await _membership(ctx, user_id)
    if Role(membership.role) is Role.OWNER:
        if ctx.role is not Role.OWNER:
            raise Forbidden("Only owners can remove an owner")
        if await _owner_count(ctx) <= 1:
            raise Conflict("A workspace must keep at least one owner")
    await ctx.session.delete(membership)
    audit.record(
        ctx.session,
        "member.removed",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="user",
        target_id=user_id,
        ip=client_ip(request),
    )
    await ctx.session.commit()


@router.get("/{workspace_id}/audit")
async def audit_log(ctx: AdminCtx, limit: int = 100) -> list[AuditOut]:
    rows = await ctx.session.scalars(
        select(AuditLog)
        .where(AuditLog.workspace_id == ctx.workspace_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(min(max(limit, 1), 500))
    )
    return [AuditOut.model_validate(row) for row in rows]

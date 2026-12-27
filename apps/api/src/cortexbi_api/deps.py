"""FastAPI dependencies: services, DB session, current user, workspace context + RBAC."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Path, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import set_tenant, utcnow
from .errors import Forbidden, NotFound, Unauthorized
from .models import ApiKey, Membership, Role, User
from .ratelimit import enforce
from .security import decode_access_token, hash_api_key, is_api_key
from .services import Services

ACCESS_COOKIE = "cbi_access"
REFRESH_COOKIE = "cbi_refresh"


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_session(services: ServicesDep) -> AsyncIterator[AsyncSession]:
    """Services commit explicitly; anything uncommitted is rolled back on exit."""
    async with services.sessions() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def client_ip(request: Request) -> str | None:
    services = getattr(request.app.state, "services", None)
    header = services.settings.client_ip_header if services is not None else None
    if header and (forwarded := request.headers.get(header)):
        return forwarded.split(",")[0].strip() or None  # the first entry is the visitor
    return request.client.host if request.client else None


def _bearer_or_cookie(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return request.cookies.get(ACCESS_COOKIE)


LAST_USED_RESOLUTION = timedelta(minutes=1)  # don't write last_used_at on every request


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is calling: a signed-in person, or an API key acting for the person who made it."""

    user: User
    api_key: ApiKey | None = None


async def _api_key_principal(key: str, services: Services, session: AsyncSession) -> Principal:
    row = await session.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(key)))
    now = utcnow()
    if row is None or row.revoked_at is not None:
        raise Unauthorized("Invalid API key")
    if row.expires_at is not None and row.expires_at <= now:
        raise Unauthorized("This API key has expired")
    await enforce(services.redis, f"api-key:{row.id}", limit=services.settings.api_key_rate_limit_per_minute)
    user = await session.get(User, row.created_by)
    if user is None or not user.is_active:
        raise Unauthorized("Invalid API key")
    if row.last_used_at is None or now - row.last_used_at >= LAST_USED_RESOLUTION:
        row.last_used_at = now
        await session.commit()
    return Principal(user=user, api_key=row)


DEMO_ENDED = "This demo has ended. Start a new one, or create a free account."


async def current_principal(request: Request, services: ServicesDep, session: SessionDep) -> Principal:
    token = _bearer_or_cookie(request)
    if not token:
        raise Unauthorized()
    if is_api_key(token):
        return await _api_key_principal(token, services, session)
    claims = decode_access_token(token, services.settings)
    user = await session.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Account not found or disabled")
    if user.demo_expires_at is not None and user.demo_expires_at <= utcnow():
        raise Unauthorized(DEMO_ENDED)
    return Principal(user=user)


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


async def current_user(principal: CurrentPrincipal) -> User:
    """A signed-in person. API keys work only inside their workspace's endpoints."""
    if principal.api_key is not None:
        raise Forbidden("API keys work only with a workspace's endpoints (/api/v1/workspaces/{id}/...)")
    return principal.user


CurrentUser = Annotated[User, Depends(current_user)]


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    workspace_id: uuid.UUID
    user: User
    role: Role
    session: AsyncSession
    api_key_id: uuid.UUID | None = None  # set when an API key is calling, for the person who made it

    def require(self, role: Role) -> None:
        if not self.role.at_least(role):
            raise Forbidden(f"Requires the {role.value} role in this workspace")


def require_role(minimum: Role) -> Callable[..., Awaitable[WorkspaceContext]]:
    async def dependency(
        principal: CurrentPrincipal,
        session: SessionDep,
        workspace_id: Annotated[uuid.UUID, Path()],
    ) -> WorkspaceContext:
        user, key = principal.user, principal.api_key
        if key is not None and key.workspace_id != workspace_id:
            raise NotFound("Workspace not found")  # a key belongs to one workspace
        role = await session.scalar(
            select(Membership.role).where(
                Membership.workspace_id == workspace_id, Membership.user_id == user.id
            )
        )
        if role is None:
            raise NotFound("Workspace not found")  # never confirm another tenant's workspace exists
        granted = Role(role)
        if key is not None and Role(key.role).rank < granted.rank:
            granted = Role(key.role)  # a key never has more than it was made with, nor than its maker has now
        context = WorkspaceContext(
            workspace_id=workspace_id,
            user=user,
            role=granted,
            session=session,
            api_key_id=key.id if key is not None else None,
        )
        context.require(minimum)
        await set_tenant(session, workspace_id)
        return context

    return dependency


ViewerCtx = Annotated[WorkspaceContext, Depends(require_role(Role.VIEWER))]
EditorCtx = Annotated[WorkspaceContext, Depends(require_role(Role.EDITOR))]
AdminCtx = Annotated[WorkspaceContext, Depends(require_role(Role.ADMIN))]
OwnerCtx = Annotated[WorkspaceContext, Depends(require_role(Role.OWNER))]

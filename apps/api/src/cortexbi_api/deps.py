"""FastAPI dependencies: services, DB session, current user, workspace context + RBAC."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Path, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import set_tenant
from .errors import Forbidden, NotFound, Unauthorized
from .models import Membership, Role, User
from .security import decode_access_token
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
    return request.client.host if request.client else None


def _bearer_or_cookie(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return request.cookies.get(ACCESS_COOKIE)


async def current_user(request: Request, services: ServicesDep, session: SessionDep) -> User:
    token = _bearer_or_cookie(request)
    if not token:
        raise Unauthorized()
    claims = decode_access_token(token, services.settings)
    user = await session.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Account not found or disabled")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    workspace_id: uuid.UUID
    user: User
    role: Role
    session: AsyncSession

    def require(self, role: Role) -> None:
        if not self.role.at_least(role):
            raise Forbidden(f"Requires the {role.value} role in this workspace")


def require_role(minimum: Role) -> Callable[..., Awaitable[WorkspaceContext]]:
    async def dependency(
        user: CurrentUser,
        session: SessionDep,
        workspace_id: Annotated[uuid.UUID, Path()],
    ) -> WorkspaceContext:
        role = await session.scalar(
            select(Membership.role).where(
                Membership.workspace_id == workspace_id, Membership.user_id == user.id
            )
        )
        if role is None:
            raise NotFound("Workspace not found")  # never confirm another tenant's workspace exists
        context = WorkspaceContext(workspace_id=workspace_id, user=user, role=Role(role), session=session)
        context.require(minimum)
        await set_tenant(session, workspace_id)
        return context

    return dependency


ViewerCtx = Annotated[WorkspaceContext, Depends(require_role(Role.VIEWER))]
EditorCtx = Annotated[WorkspaceContext, Depends(require_role(Role.EDITOR))]
AdminCtx = Annotated[WorkspaceContext, Depends(require_role(Role.ADMIN))]
OwnerCtx = Annotated[WorkspaceContext, Depends(require_role(Role.OWNER))]

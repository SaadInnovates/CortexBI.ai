"""Authentication: register, login, refresh-token rotation, logout.

Refresh tokens rotate on every use. Each login starts a token *family*; if an
already-used refresh token is presented again (i.e. it was stolen and one copy
was used), the whole family is revoked and both parties must log in again.
"""

from __future__ import annotations

import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .. import audit, invites
from ..deps import ACCESS_COOKIE, REFRESH_COOKIE, CurrentUser, ServicesDep, SessionDep, client_ip
from ..errors import Conflict, Unauthorized
from ..models import Membership, RefreshToken, Role, User, Workspace
from ..ratelimit import enforce
from ..schemas import AuthOut, LoginIn, RegisterIn, UserOut
from ..security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    needs_rehash,
    new_refresh_token,
    verify_password,
)
from ..services import Services

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_PATH = "/api/v1/auth"


def slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "workspace"
    return f"{base}-{secrets.token_hex(3)}"


async def _issue(
    services: Services, session: SessionDep, user: User, response: Response, family: uuid.UUID
) -> AuthOut:
    settings = services.settings
    access = create_access_token(user.id, settings)
    refresh, refresh_hash = new_refresh_token()
    session.add(
        RefreshToken(
            user_id=user.id,
            family_id=family,
            token_hash=refresh_hash,
            expires_at=datetime.now(UTC) + timedelta(seconds=settings.refresh_token_ttl_seconds),
        )
    )
    await session.commit()

    response.set_cookie(
        ACCESS_COOKIE,
        access,
        max_age=settings.access_token_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh,
        max_age=settings.refresh_token_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path=REFRESH_PATH,  # only ever sent to the auth endpoints
    )
    return AuthOut(
        user=UserOut.model_validate(user), access_token=access, expires_in=settings.access_token_ttl_seconds
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterIn, request: Request, response: Response, services: ServicesDep, session: SessionDep
) -> AuthOut:
    await enforce(
        services.redis, f"register:{client_ip(request)}", limit=services.settings.auth_rate_limit_per_minute
    )
    user = User(email=body.email, name=body.name, password_hash=hash_password(body.password))
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise Conflict("An account with this email already exists") from error

    # Signing up from an invitation joins that workspace; anyone else gets a workspace of their own.
    joined = None
    if body.invitation_token:
        invitation = await invites.find(session, body.invitation_token)
        joined = await invites.accept(session, invitation, user, ip=client_ip(request))
    if joined is None:
        workspace = Workspace(name=f"{body.name}'s workspace", slug=slugify(body.name), created_by=user.id)
        session.add(workspace)
        await session.flush()
        session.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER))
        joined = workspace.id
    audit.record(session, "user.registered", actor_id=user.id, workspace_id=joined, ip=client_ip(request))
    return await _issue(services, session, user, response, family=uuid.uuid4())


@router.post("/login")
async def login(
    body: LoginIn, request: Request, response: Response, services: ServicesDep, session: SessionDep
) -> AuthOut:
    limit = services.settings.auth_rate_limit_per_minute
    await enforce(services.redis, f"login-ip:{client_ip(request)}", limit=limit * 3)
    await enforce(services.redis, f"login-email:{body.email}", limit=limit)

    user = await session.scalar(select(User).where(User.email == body.email))
    # verify_password runs a real argon2 check even for unknown emails (no timing oracle).
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        audit.record(session, "auth.login_failed", actor_id=None, ip=client_ip(request), email=body.email)
        await session.commit()
        raise Unauthorized("Invalid email or password")
    if not user.is_active:
        raise Unauthorized("Account disabled")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    audit.record(session, "auth.login", actor_id=user.id, ip=client_ip(request))
    return await _issue(services, session, user, response, family=uuid.uuid4())


@router.post("/refresh")
async def refresh(
    request: Request, response: Response, services: ServicesDep, session: SessionDep
) -> AuthOut:
    presented = request.cookies.get(REFRESH_COOKIE)
    if not presented:
        raise Unauthorized("No refresh token")
    token = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(presented)).with_for_update()
    )
    now = datetime.now(UTC)
    if token is None or token.revoked_at is not None or token.expires_at <= now:
        raise Unauthorized("Refresh token invalid or expired")

    if token.used_at is not None:
        # Reuse of a rotated token: assume theft, revoke the entire family.
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        audit.record(
            session,
            "auth.refresh_reuse_detected",
            actor_id=token.user_id,
            ip=client_ip(request),
            family_id=str(token.family_id),
        )
        await session.commit()
        # The family is revoked server-side, so the stale cookies are now inert.
        raise Unauthorized("Refresh token reuse detected; please sign in again")

    user = await session.get(User, token.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Account not found or disabled")
    token.used_at = now
    return await _issue(services, session, user, response, family=token.family_id)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: SessionDep) -> None:
    presented = request.cookies.get(REFRESH_COOKIE)
    if presented:
        token = await session.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(presented))
        )
        if token is not None:
            await session.execute(
                update(RefreshToken)
                .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
            await session.commit()
    _clear(response)


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


def _clear(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH)

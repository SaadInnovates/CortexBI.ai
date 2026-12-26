"""Authentication: register, login, Google sign-in, refresh-token rotation, logout.

Refresh tokens rotate on every use. Each login starts a token *family*; if an
already-used refresh token is presented again (i.e. it was stolen and one copy
was used), the whole family is revoked and both parties must log in again.
"""

from __future__ import annotations

import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import structlog
from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, google, invites
from ..deps import ACCESS_COOKIE, DEMO_ENDED, REFRESH_COOKIE, CurrentUser, ServicesDep, SessionDep, client_ip
from ..errors import AppError, Conflict, NotFound, Unauthorized
from ..models import Membership, RefreshToken, Role, User, Workspace
from ..ratelimit import enforce
from ..schemas import AuthOut, AuthProviders, LoginIn, RegisterIn, UserOut
from ..security import (
    NO_PASSWORD,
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
# Accounts made through Google have no password: argon2 can't parse this, so nothing matches it.
log = structlog.get_logger(__name__)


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

    joined = await _first_workspace(session, user, body.invitation_token, ip=client_ip(request))
    audit.record(session, "user.registered", actor_id=user.id, workspace_id=joined, ip=client_ip(request))
    return await _issue(services, session, user, response, family=uuid.uuid4())


async def _first_workspace(
    session: AsyncSession, user: User, invitation_token: str | None, *, ip: str | None
) -> uuid.UUID:
    """A new account joins the workspace it was invited to, or else gets a workspace of its own."""
    if invitation_token:
        invitation = await invites.find(session, invitation_token)
        return await invites.accept(session, invitation, user, ip=ip)
    workspace = Workspace(name=f"{user.name}'s workspace", slug=slugify(user.name), created_by=user.id)
    session.add(workspace)
    await session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER))
    return workspace.id


# ----------------------------------------------------------------------------- Google


@router.get("/providers")
async def providers(services: ServicesDep) -> AuthProviders:
    return AuthProviders(google=google.configured(services.settings))


@router.get("/google/start", response_class=RedirectResponse, status_code=status.HTTP_302_FOUND)
async def google_start(
    services: ServicesDep,
    next_path: Annotated[str | None, Query(alias="next", max_length=500)] = None,
    invite: Annotated[str | None, Query(max_length=200)] = None,
) -> RedirectResponse:
    """Send the browser to Google. ``next`` is where to land afterwards; ``invite`` an invitation token."""
    settings = services.settings
    if not google.configured(settings):
        raise NotFound("Google sign-in isn't set up on this server")
    flow = google.new_flow(next_path, invite)
    response = RedirectResponse(google.authorize_url(flow, settings), status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        google.FLOW_COOKIE,
        google.flow_cookie(flow, settings),
        max_age=int(google.FLOW_TTL.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",  # must come back on Google's top-level redirect to the callback
        path=google.FLOW_COOKIE_PATH,
    )
    return response


def _to_sign_in(services: Services, code: str) -> RedirectResponse:
    response = RedirectResponse(
        f"{services.settings.web_url.rstrip('/')}/login?error={code}", status_code=status.HTTP_302_FOUND
    )
    response.delete_cookie(google.FLOW_COOKIE, path=google.FLOW_COOKIE_PATH)
    return response


async def _google_user(
    session: AsyncSession, account: google.GoogleAccount, flow: google.Flow, *, ip: str | None
) -> tuple[User, str]:
    """The account's user (found by Google id, then by verified email, else new) and where to go."""
    user = await session.scalar(select(User).where(User.google_sub == account.sub))
    if user is None:
        user = await session.scalar(select(User).where(func.lower(User.email) == account.email))
        if user is not None:
            if user.google_sub is not None:  # the address moved to another Google account
                raise google.GoogleSignInError("google_conflict")
            user.google_sub = account.sub  # Google vouches for the address: same person
            audit.record(session, "auth.google_linked", actor_id=user.id, ip=ip)
    if user is not None:
        if not user.is_active:
            raise google.GoogleSignInError("google_disabled")
        audit.record(session, "auth.login", actor_id=user.id, ip=ip, method="google")
        return user, flow.next

    user = User(email=account.email, name=account.name, password_hash=NO_PASSWORD, google_sub=account.sub)
    session.add(user)
    await session.flush()
    try:
        joined = await _first_workspace(session, user, flow.invite, ip=ip)
    except AppError as error:  # the invitation was withdrawn, expired, or for another address
        raise google.GoogleSignInError("google_invite", error.detail) from error
    audit.record(session, "user.registered", actor_id=user.id, workspace_id=joined, ip=ip, method="google")
    # A used invitation is gone, so land in the workspace it led to rather than on its link.
    return user, f"/w/{joined}" if flow.invite else flow.next


@router.get("/google/callback", response_class=RedirectResponse, status_code=status.HTTP_302_FOUND)
async def google_callback(
    *,
    request: Request,
    services: ServicesDep,
    session: SessionDep,
    code: Annotated[str | None, Query(max_length=2000)] = None,
    state: Annotated[str | None, Query(max_length=200)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> RedirectResponse:
    """Where Google sends the browser back. Every outcome ends on a page of the web app."""
    settings = services.settings
    if not google.configured(settings):
        return _to_sign_in(services, "google_off")
    await enforce(
        services.redis, f"google-ip:{client_ip(request)}", limit=settings.auth_rate_limit_per_minute * 3
    )
    try:
        flow = google.read_flow(request.cookies.get(google.FLOW_COOKIE), settings)
        if error:
            raise google.GoogleSignInError("google_cancelled", error)
        if not code or not state or not secrets.compare_digest(state, flow.state):
            raise google.GoogleSignInError("google_expired", "state mismatch")
        account = await google.exchange(code, flow, settings, services.http_transport)
        user, destination = await _google_user(session, account, flow, ip=client_ip(request))
    except google.GoogleSignInError as failure:
        await session.rollback()
        log.warning("auth.google_failed", code=failure.code, reason=str(failure))
        return _to_sign_in(services, failure.code)

    response = RedirectResponse(settings.web_url.rstrip("/") + destination, status_code=status.HTTP_302_FOUND)
    response.delete_cookie(google.FLOW_COOKIE, path=google.FLOW_COOKIE_PATH)
    await _issue(services, session, user, response, family=uuid.uuid4())
    return response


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
    if user.demo_expires_at is not None and user.demo_expires_at <= now:
        raise Unauthorized(DEMO_ENDED)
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

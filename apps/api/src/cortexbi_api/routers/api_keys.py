"""API keys: admins make keys for scripts and other tools, and revoke them.

A key acts for the person who made it, in this workspace only, with the key's role or that
person's current role, whichever is lower. Removing the person from the workspace stops their keys.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Request, status
from sqlalchemy import func, select

from .. import audit
from ..db import utcnow
from ..deps import AdminCtx, ServicesDep, client_ip
from ..errors import Conflict, Forbidden, NotFound
from ..models import ApiKey, User
from ..ratelimit import enforce
from ..schemas import ApiKeyCreated, ApiKeyIn, ApiKeyOut
from ..security import new_api_key

router = APIRouter(prefix="/workspaces/{workspace_id}/api-keys", tags=["api keys"])

MAX_ACTIVE_KEYS = 50
KEYS_PER_HOUR = 20


def _out(key: ApiKey, creator: str | None) -> ApiKeyOut:
    return ApiKeyOut(
        id=key.id,
        name=key.name,
        prefix=key.prefix,
        role="editor" if key.role == "editor" else "viewer",
        created_by_name=creator,
        created_at=key.created_at,
        expires_at=key.expires_at,
        last_used_at=key.last_used_at,
        expired=key.expires_at is not None and key.expires_at <= utcnow(),
    )


def _people_only(ctx: AdminCtx) -> None:
    # Keys top out at editor, so this can't happen through AdminCtx; kept as a second lock.
    if ctx.api_key_id is not None:
        raise Forbidden("API keys can't manage API keys")


@router.get("")
async def list_keys(ctx: AdminCtx) -> list[ApiKeyOut]:
    _people_only(ctx)
    rows = await ctx.session.execute(
        select(ApiKey, User.name)
        .outerjoin(User, User.id == ApiKey.created_by)
        .where(ApiKey.workspace_id == ctx.workspace_id, ApiKey.revoked_at.is_(None))
        .order_by(ApiKey.created_at.desc())
    )
    return [_out(key, name) for key, name in rows.all()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_key(body: ApiKeyIn, request: Request, ctx: AdminCtx, services: ServicesDep) -> ApiKeyCreated:
    _people_only(ctx)
    await enforce(services.redis, f"api-key-create:{ctx.user.id}", limit=KEYS_PER_HOUR, window_seconds=3600)
    active = await ctx.session.scalar(
        select(func.count())
        .select_from(ApiKey)
        .where(ApiKey.workspace_id == ctx.workspace_id, ApiKey.revoked_at.is_(None))
    )
    if (active or 0) >= MAX_ACTIVE_KEYS:
        raise Conflict(
            f"This workspace already has {MAX_ACTIVE_KEYS} API keys. Revoke one you no longer use."
        )

    secret, prefix, digest = new_api_key()
    key = ApiKey(
        workspace_id=ctx.workspace_id,
        created_by=ctx.user.id,
        name=body.name.strip(),
        prefix=prefix,
        key_hash=digest,
        role=body.role,
        expires_at=utcnow() + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
    )
    ctx.session.add(key)
    await ctx.session.flush()
    audit.record(
        ctx.session,
        "api_key.created",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="api_key",
        target_id=key.id,
        ip=client_ip(request),
        role=body.role,
        expires_in_days=body.expires_in_days,
    )
    await ctx.session.commit()
    return ApiKeyCreated(**_out(key, ctx.user.name).model_dump(), key=secret)


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_key(key_id: uuid.UUID, request: Request, ctx: AdminCtx) -> None:
    """Revoked keys stop working at once and disappear from the list."""
    _people_only(ctx)
    key = await ctx.session.scalar(
        select(ApiKey).where(
            ApiKey.id == key_id, ApiKey.workspace_id == ctx.workspace_id, ApiKey.revoked_at.is_(None)
        )
    )
    if key is None:
        raise NotFound("API key not found")
    key.revoked_at = utcnow()
    audit.record(
        ctx.session,
        "api_key.revoked",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="api_key",
        target_id=key.id,
        ip=client_ip(request),
    )
    await ctx.session.commit()

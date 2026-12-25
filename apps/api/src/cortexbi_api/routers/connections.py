"""Data sources: saved connections to PostgreSQL, MongoDB and REST APIs.

Admins add, change and remove them; the password or API key is stored encrypted and never returned.
Editors use them to browse tables, preview a query and import datasets. Checks, lists and previews
connect to the source live, so they share a per-workspace rate limit.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response, status
from pydantic import SecretStr
from sqlalchemy import func, select

from cortexbi_core import connectors
from cortexbi_core.connectors import ConnectionConfig, ConnectorError, MongoConfig, RestConfig

from .. import audit, sources
from ..crypto import encrypt
from ..db import utcnow
from ..deps import AdminCtx, EditorCtx, ServicesDep, WorkspaceContext, client_ip
from ..errors import AppError, Conflict, NotFound
from ..models import Connection, Dataset
from ..ratelimit import enforce
from ..schemas import (
    CheckOut,
    ConnectionCheckIn,
    ConnectionIn,
    ConnectionOut,
    ConnectionUpdate,
    SourceListOut,
    SourcePreviewIn,
    SourcePreviewOut,
)

MAX_CONNECTIONS = 20
LIVE_CALLS_PER_MINUTE = 20  # checks, table lists and previews: each one connects to the source

router = APIRouter(prefix="/workspaces/{workspace_id}/connections", tags=["connections"])


class InvalidConnection(AppError):  # noqa: N818 - a problem document, named like the others
    status, code, title = 422, "invalid_connection", "Invalid data source settings"


class SourceProblem(AppError):  # noqa: N818
    status, code, title = 422, "source_error", "The data source returned an error"


def uses_secret(config: ConnectionConfig) -> bool:
    """Whether these settings sign in with a password or key (otherwise none is kept)."""
    if isinstance(config, RestConfig):
        return config.auth != "none"
    if isinstance(config, MongoConfig):
        return bool(config.user)
    return True


def _plain(secret: SecretStr | None) -> str | None:
    value = secret.get_secret_value() if secret is not None else ""
    return value or None


async def get_connection(ctx: WorkspaceContext, connection_id: uuid.UUID) -> Connection:
    connection = await ctx.session.scalar(
        select(Connection).where(Connection.id == connection_id, Connection.workspace_id == ctx.workspace_id)
    )
    if connection is None:
        raise NotFound("Data source not found")
    return connection


async def _dataset_counts(ctx: WorkspaceContext) -> dict[uuid.UUID, int]:
    rows = await ctx.session.execute(
        select(Dataset.connection_id, func.count())
        .where(Dataset.workspace_id == ctx.workspace_id, Dataset.connection_id.is_not(None))
        .group_by(Dataset.connection_id)
    )
    return {connection_id: count for connection_id, count in rows if connection_id is not None}


def _out(connection: Connection, dataset_count: int = 0) -> ConnectionOut:
    return ConnectionOut(
        id=connection.id,
        kind=sources.config_of(connection).kind,
        name=connection.name,
        config=sources.config_of(connection),
        has_secret=bool(connection.secret),
        last_checked_at=connection.last_checked_at,
        last_error=connection.last_error,
        dataset_count=dataset_count,
        created_at=connection.created_at,
    )


@router.get("")
async def list_connections(ctx: EditorCtx) -> list[ConnectionOut]:
    rows = await ctx.session.scalars(
        select(Connection).where(Connection.workspace_id == ctx.workspace_id).order_by(Connection.created_at)
    )
    counts = await _dataset_counts(ctx)
    return [_out(c, counts.get(c.id, 0)) for c in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_connection(
    body: ConnectionIn, request: Request, ctx: AdminCtx, services: ServicesDep
) -> ConnectionOut:
    count = await ctx.session.scalar(select(func.count()).where(Connection.workspace_id == ctx.workspace_id))
    if (count or 0) >= MAX_CONNECTIONS:
        raise Conflict(f"A workspace can have at most {MAX_CONNECTIONS} data sources")
    secret = _plain(body.secret) if uses_secret(body.config) else None
    connection = Connection(
        workspace_id=ctx.workspace_id,
        kind=body.config.kind,
        name=body.name.strip(),
        config=body.config.model_dump(mode="json"),
        secret=encrypt(services.settings, secret) if secret else None,
        created_by=ctx.user.id,
    )
    ctx.session.add(connection)
    await ctx.session.flush()
    audit.record(
        ctx.session,
        "connection.created",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="connection",
        target_id=connection.id,
        ip=client_ip(request),
        kind=connection.kind,
    )
    await ctx.session.commit()
    return _out(connection)


@router.patch("/{connection_id}")
async def update_connection(
    connection_id: uuid.UUID, body: ConnectionUpdate, request: Request, ctx: AdminCtx, services: ServicesDep
) -> ConnectionOut:
    connection = await get_connection(ctx, connection_id)
    config = sources.config_of(connection)
    changed = False
    if body.config is not None:
        if body.config.kind != connection.kind:
            raise InvalidConnection("A data source's type can't change. Add a new data source instead.")
        config = body.config
        settings = config.model_dump(mode="json")
        # The form always sends the settings, so compare: a rename alone keeps the last check.
        changed = settings != connection.config
        connection.config = settings
    if (secret := _plain(body.secret)) is not None:
        connection.secret = encrypt(services.settings, secret)
        changed = True
    if not uses_secret(config):
        connection.secret = None
    if changed:
        connection.last_checked_at = connection.last_error = None
    if body.name is not None:
        connection.name = body.name.strip()
    audit.record(
        ctx.session,
        "connection.updated",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="connection",
        target_id=connection.id,
        ip=client_ip(request),
        fields=sorted(body.model_fields_set),
    )
    await ctx.session.commit()
    return _out(connection, (await _dataset_counts(ctx)).get(connection.id, 0))


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(connection_id: uuid.UUID, request: Request, ctx: AdminCtx) -> Response:
    """Datasets imported from it keep their data, but can no longer be refreshed."""
    connection = await get_connection(ctx, connection_id)
    await ctx.session.delete(connection)
    audit.record(
        ctx.session,
        "connection.deleted",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        target_type="connection",
        target_id=connection_id,
        ip=client_ip(request),
    )
    await ctx.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/check")
async def check_settings(body: ConnectionCheckIn, ctx: AdminCtx, services: ServicesDep) -> CheckOut:
    """Try settings before saving them. A failure is an answer (``ok: false``), not an error."""
    await enforce(services.redis, f"connector:{ctx.workspace_id}", limit=LIVE_CALLS_PER_MINUTE)
    secret = _plain(body.secret)
    try:
        if secret is None and body.connection_id is not None:
            saved = await get_connection(ctx, body.connection_id)
            if saved.kind == body.config.kind:
                secret = sources.secret_of(services, saved)
        message = await connectors.check(
            body.config,
            secret if uses_secret(body.config) else None,
            sources.limits(services),
            sources.network(services),
        )
    except ConnectorError as error:
        return CheckOut(ok=False, message=str(error))
    return CheckOut(ok=True, message=message)


@router.post("/{connection_id}/check")
async def check_connection(connection_id: uuid.UUID, ctx: EditorCtx, services: ServicesDep) -> CheckOut:
    await enforce(services.redis, f"connector:{ctx.workspace_id}", limit=LIVE_CALLS_PER_MINUTE)
    connection = await get_connection(ctx, connection_id)
    try:
        message = await connectors.check(
            sources.config_of(connection),
            sources.secret_of(services, connection),
            sources.limits(services),
            sources.network(services),
        )
    except ConnectorError as error:
        connection.last_checked_at, connection.last_error = utcnow(), str(error)
        await ctx.session.commit()
        return CheckOut(ok=False, message=str(error))
    connection.last_checked_at, connection.last_error = utcnow(), None
    await ctx.session.commit()
    return CheckOut(ok=True, message=message)


@router.get("/{connection_id}/sources")
async def list_sources(connection_id: uuid.UUID, ctx: EditorCtx, services: ServicesDep) -> SourceListOut:
    """Tables (PostgreSQL) or database.collection names (MongoDB) to import from; none for REST."""
    await enforce(services.redis, f"connector:{ctx.workspace_id}", limit=LIVE_CALLS_PER_MINUTE)
    connection = await get_connection(ctx, connection_id)
    try:
        items = await connectors.list_sources(
            sources.config_of(connection),
            sources.secret_of(services, connection),
            sources.limits(services),
            sources.network(services),
        )
    except ConnectorError as error:
        raise SourceProblem(str(error)) from error
    return SourceListOut(items=items)


@router.post("/{connection_id}/preview")
async def preview_source(
    connection_id: uuid.UUID, body: SourcePreviewIn, ctx: EditorCtx, services: ServicesDep
) -> SourcePreviewOut:
    """The first rows the query returns, before importing it."""
    await enforce(services.redis, f"connector:{ctx.workspace_id}", limit=LIVE_CALLS_PER_MINUTE)
    connection = await get_connection(ctx, connection_id)
    try:
        frame = await sources.pull(
            services, connection, body.query, max_rows=sources.PREVIEW_ROWS, max_pages=1
        )
    except ConnectorError as error:
        raise SourceProblem(str(error)) from error
    await ctx.session.commit()
    columns, rows = sources.frame_rows(frame, sources.PREVIEW_ROWS)
    return SourcePreviewOut(columns=columns, rows=rows)

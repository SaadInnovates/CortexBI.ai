"""Database engine, declarative base and tenant-scoped sessions.

Tenant isolation is enforced twice:

1. every tenant query goes through a workspace-scoped service (application layer);
2. Postgres row-level security on tenant tables compares ``workspace_id`` with
   the ``app.workspace_id`` setting, which :func:`set_tenant` sets per
   transaction. The API connects as a non-superuser role, so a missed filter
   in application code returns zero rows instead of another tenant's data.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime

from sqlalchemy import Connection, DateTime, MetaData, event, func, make_url, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, SessionTransaction, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), default=utcnow, onupdate=utcnow, nullable=False
    )


_LIBPQ_DRIVERS = frozenset({"postgres", "postgresql", "postgresql+psycopg", "postgresql+psycopg2"})


def async_url(url: str) -> str:
    """A Postgres URL in the form SQLAlchemy's asyncpg driver takes.

    Hosts such as Neon give libpq URLs (``postgres://...?sslmode=require&channel_binding=require``):
    the scheme becomes ``postgresql+asyncpg``, ``sslmode`` becomes asyncpg's ``ssl``, and
    ``channel_binding`` (which asyncpg doesn't accept) is dropped. Other URLs pass through.
    """
    parsed = make_url(url)
    if parsed.drivername in _LIBPQ_DRIVERS:
        parsed = parsed.set(drivername="postgresql+asyncpg")
    if parsed.drivername != "postgresql+asyncpg":
        return url
    query = dict(parsed.query)
    sslmode = query.pop("sslmode", None)
    query.pop("channel_binding", None)
    if sslmode is not None and "ssl" not in query:
        query["ssl"] = sslmode
    return parsed.set(query=query).render_as_string(hide_password=False)


def _behind_pgbouncer(host: str | None, query: Mapping[str, object]) -> bool:
    # Neon's pooled endpoints are named "<endpoint>-pooler.<region>..."; pgbouncer=true marks others.
    return bool(host and "-pooler." in host) or str(query.get("pgbouncer", "")).lower() == "true"


def make_engine(url: str, *, pool_size: int = 10) -> AsyncEngine:
    parsed = make_url(url)
    query = dict(parsed.query)
    connect_args: dict[str, object] = {}
    if _behind_pgbouncer(parsed.host, query):
        # PgBouncer in transaction mode can hand each statement a different server connection,
        # so asyncpg must not reuse named prepared statements (SQLAlchemy's documented setup).
        query.pop("pgbouncer", None)
        query["prepared_statement_cache_size"] = "0"
        parsed = parsed.set(query=query)
        connect_args = {
            "statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
        }
    return create_async_engine(
        parsed, pool_pre_ping=True, pool_size=pool_size, max_overflow=pool_size, connect_args=connect_args
    )


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


_TENANT_KEY = "workspace_id"
_SET_TENANT = text("SELECT set_config('app.workspace_id', :ws, true)")


@event.listens_for(Session, "after_begin")
def _apply_tenant(session: Session, _transaction: SessionTransaction, connection: Connection) -> None:
    """Re-apply the tenant at the start of *every* transaction of a scoped session.

    ``set_config(..., true)`` is transaction-local: it cannot leak to the next
    request that borrows the pooled connection, but it also vanishes after a
    commit. Storing the workspace on the session and re-applying it here keeps
    multi-commit requests and jobs correctly scoped.
    """
    workspace_id = session.info.get(_TENANT_KEY)
    if workspace_id is not None:
        connection.execute(_SET_TENANT, {"ws": str(workspace_id)})


async def set_tenant(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Scope row-level security to one workspace for the rest of this session."""
    session.sync_session.info[_TENANT_KEY] = workspace_id
    if session.in_transaction():
        await session.execute(_SET_TENANT, {"ws": str(workspace_id)})


async def session_scope(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise

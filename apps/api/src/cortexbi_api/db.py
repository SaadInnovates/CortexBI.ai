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
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from sqlalchemy import Connection, DateTime, MetaData, event, func, text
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


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10)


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

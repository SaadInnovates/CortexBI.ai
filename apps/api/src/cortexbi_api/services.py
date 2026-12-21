"""Process-wide dependencies (DB, Redis, storage, job queue) built once per process.

The API and the worker build the same :class:`Services`; tests build one with
test doubles. Nothing reaches for globals.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from .db import make_engine, make_sessionmaker
from .settings import Settings
from .storage import Storage, make_storage


class JobQueue(Protocol):
    async def enqueue(self, function: str, **kwargs: Any) -> None: ...
    async def close(self) -> None: ...


@dataclass
class Services:
    settings: Settings
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    redis: Redis
    storage: Storage
    queue: JobQueue

    async def close(self) -> None:
        await self.queue.close()
        await self.redis.aclose()
        await self.engine.dispose()


class ArqQueue:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: Any = None

    async def enqueue(self, function: str, **kwargs: Any) -> None:
        from arq import create_pool  # noqa: PLC0415 - arq pulls in its own redis client lazily
        from arq.connections import RedisSettings  # noqa: PLC0415

        if self._pool is None:
            self._pool = await create_pool(RedisSettings.from_dsn(self._settings.redis_url))
        await self._pool.enqueue_job(function, **kwargs)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.aclose()
            self._pool = None


@dataclass
class InlineQueue:
    """Test double: records jobs; ``drain`` runs them in-process, in order."""

    handlers: dict[str, Callable[..., Awaitable[Any]]] = field(default_factory=dict)
    pending: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)

    async def enqueue(self, function: str, **kwargs: Any) -> None:
        self.pending.append((function, kwargs))

    async def close(self) -> None:
        self.pending.clear()

    async def drain(self) -> None:
        while self.pending:
            function, kwargs = self.pending.pop(0)
            await self.handlers[function](self.context, **kwargs)


async def build_services(settings: Settings, *, queue: JobQueue | None = None) -> Services:
    engine = make_engine(settings.database_url)
    storage = make_storage(settings)
    await storage.ensure_ready()
    return Services(
        settings=settings,
        engine=engine,
        sessions=make_sessionmaker(engine),
        redis=Redis.from_url(settings.redis_url, decode_responses=True),
        storage=storage,
        queue=queue or ArqQueue(settings),
    )

"""Process-wide dependencies (DB, Redis, storage, job queue) built once per process.

The API and the worker build the same :class:`Services`; tests build one with
test doubles. Nothing reaches for globals.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from pydantic import SecretStr
from pymongo import MongoClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from cortexbi_core.agents.llm import LLMProvider

from .db import make_engine, make_sessionmaker
from .mail import LogMailer, Mailer, make_mailer
from .sandboxes import SandboxCache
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
    llm: LLMProvider | None = None
    # Per-agent providers (see ROLES); an agent without an entry uses ``llm``.
    llm_roles: dict[str, LLMProvider] = field(default_factory=dict)
    sandboxes: SandboxCache = field(default_factory=SandboxCache)
    # Outgoing HTTP (Slack webhooks, REST sources). None means the real network; tests install a
    # mock transport.
    http_transport: httpx.AsyncBaseTransport | None = None
    # How MongoDB sources connect (pymongo.MongoClient's signature); tests install mongomock.
    mongo_factory: Callable[..., Any] = field(default=MongoClient)
    # Outgoing email (SMTP when configured); tests install a MemoryMailer.
    mailer: Mailer = field(default_factory=LogMailer)

    def llm_for(self, role: str) -> LLMProvider | None:
        return self.llm_roles.get(role, self.llm) if self.llm is not None else None

    async def close(self) -> None:
        self.sandboxes.close()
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


def make_queue(settings: Settings) -> JobQueue:
    if settings.job_queue == "vercel":
        from .vercel_jobs import VercelQueue  # noqa: PLC0415 - imports the Vercel SDK

        return VercelQueue()
    return ArqQueue(settings)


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


log = logging.getLogger(__name__)

# Agent role -> settings prefix (``<prefix>_model`` and ``<prefix>_key``).
ROLES: dict[str, str] = {
    "lead": "lead",
    "data_analyst": "analyst",
    "chart_designer": "designer",
    "narrative": "narrative",
    "modeler": "analyst",  # column-role suggestions: short and structured, so the analyst's model and key
}


def make_llm_roles(settings: Settings) -> dict[str, LLMProvider]:
    """A provider per agent role whose model or key differs from the default (Groq only)."""
    if settings.llm_provider != "groq":
        return {}
    from cortexbi_core.agents.groq_provider import DEFAULT_MODEL, GroqProvider  # noqa: PLC0415

    # An empty line in .env (``GROQ_API_KEY_SECONDARY=``, ``ANALYST_MODEL=``) counts as unset.
    keys = {
        "primary": _secret(settings.groq_api_key),
        "secondary": _secret(settings.groq_api_key_secondary),
    }
    roles: dict[str, LLMProvider] = {}
    for role, prefix in ROLES.items():
        model: str | None = getattr(settings, f"{prefix}_model") or None
        slot: str = getattr(settings, f"{prefix}_key")
        if model is None and slot == "primary":
            continue
        api_key = keys[slot]
        if api_key is None and slot == "secondary":
            log.warning(
                "%s_key=secondary but GROQ_API_KEY_SECONDARY is not set; using the primary key", prefix
            )
            api_key = keys["primary"]
        roles[role] = GroqProvider(
            model or settings.llm_model or DEFAULT_MODEL,
            api_key=api_key,
            tokens_per_minute=settings.groq_tokens_per_minute or None,
        )
    return {role: with_fallbacks(settings, provider) for role, provider in roles.items()}


def _secret(value: SecretStr | None) -> str | None:
    return (value.get_secret_value() or None) if value is not None else None


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
COHERE_URL = "https://api.cohere.ai/compatibility/v1"


def fallback_providers(settings: Settings) -> list[LLMProvider]:
    """The configured fallbacks, in the order they are tried: Gemini, Cohere, OpenRouter.

    Each model setting can list several models, comma-separated, tried in order (Gemini often
    answers "high demand" for one model while another is free)."""
    from cortexbi_core.agents.groq_provider import split_keys  # noqa: PLC0415
    from cortexbi_core.agents.openai_compat import OPENROUTER_URL, OpenAICompatProvider  # noqa: PLC0415

    services = [
        ("gemini", _secret(settings.gemini_api_key), settings.gemini_model, GEMINI_URL),
        ("cohere", _secret(settings.cohere_api_key), settings.cohere_model, COHERE_URL),
        ("openrouter", _secret(settings.openrouter_api_key), settings.openrouter_model, OPENROUTER_URL),
    ]
    return [
        OpenAICompatProvider(model, api_key=key, base_url=url, name=name)
        for name, key, models, url in services
        if key
        for model in split_keys(models)
    ]


def with_fallbacks(settings: Settings, provider: LLMProvider) -> LLMProvider:
    """``provider`` alone, or with the configured fallbacks behind it."""
    backups = fallback_providers(settings)
    if not backups:
        return provider
    from cortexbi_core.agents.fallback import FallbackProvider  # noqa: PLC0415

    return FallbackProvider([provider, *backups])


def make_llm(settings: Settings) -> LLMProvider | None:
    if settings.llm_provider == "groq":
        from cortexbi_core.agents.groq_provider import DEFAULT_MODEL, GroqProvider  # noqa: PLC0415

        key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None
        return with_fallbacks(
            settings,
            GroqProvider(
                settings.llm_model or DEFAULT_MODEL,
                api_key=key,
                tokens_per_minute=settings.groq_tokens_per_minute or None,
            ),
        )
    if settings.llm_provider == "anthropic":
        from cortexbi_core.agents.claude import DEFAULT_MODEL as CLAUDE_MODEL  # noqa: PLC0415
        from cortexbi_core.agents.claude import ClaudeProvider  # noqa: PLC0415 - only when enabled

        return with_fallbacks(settings, ClaudeProvider(settings.llm_model or CLAUDE_MODEL))
    if settings.llm_provider == "fake":
        from cortexbi_core.agents.fake import ScriptedProvider  # noqa: PLC0415

        return ScriptedProvider()
    return None


async def build_services(
    settings: Settings, *, queue: JobQueue | None = None, llm: LLMProvider | None = None
) -> Services:
    engine = make_engine(settings.database_url, pool_size=settings.db_pool_size)
    storage = make_storage(settings)
    await storage.ensure_ready()
    return Services(
        settings=settings,
        engine=engine,
        sessions=make_sessionmaker(engine),
        redis=Redis.from_url(settings.redis_url, decode_responses=True),
        storage=storage,
        queue=queue or make_queue(settings),
        llm=llm if llm is not None else make_llm(settings),
        # An injected provider (tests) serves every role.
        llm_roles=make_llm_roles(settings) if llm is None else {},
        mailer=make_mailer(settings),
    )

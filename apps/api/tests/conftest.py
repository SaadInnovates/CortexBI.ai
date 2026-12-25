"""API test fixtures.

Tests run against the real Postgres and Redis from ``infra/docker-compose.yml``
(``make up``): RLS, JSONB and pub/sub are exactly what we want to test, so they
are not mocked. The schema is migrated into ``cortexbi_test`` as the owner; the
app connects as the restricted ``cortexbi_app`` role. Jobs run in-process via
``InlineQueue`` and files go to a temp directory.
"""

from __future__ import annotations

import os
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from cortexbi_api import jobs
from cortexbi_api.mail import MemoryMailer
from cortexbi_api.main import create_app
from cortexbi_api.services import InlineQueue, Services, build_services
from cortexbi_api.settings import Settings
from cortexbi_core.agents.fake import ScriptedProvider

PG = os.environ.get("CORTEXBI_TEST_PG", "localhost:5433")
OWNER_URL = f"postgresql+asyncpg://cortexbi:cortexbi@{PG}/cortexbi_test"
APP_URL = f"postgresql+asyncpg://cortexbi_app:cortexbi_app@{PG}/cortexbi_test"
REDIS_URL = os.environ.get("CORTEXBI_TEST_REDIS", "redis://localhost:6379/15")
ORIGIN = "http://localhost:3000"
ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"
TABLES = (
    "chat_messages, conversations, run_events, analysis_runs, dataset_versions, datasets, memberships, "
    "refresh_tokens, workspaces, users, audit_log"
)


def _run_in_thread(fn: Any) -> None:
    """Alembic's env.py calls asyncio.run(); keep it off any running loop."""
    errors: list[BaseException] = []

    def target() -> None:
        try:
            fn()
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=target)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]


@pytest.fixture(scope="session")
def migrated() -> None:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = OWNER_URL

    def migrate() -> None:
        command.downgrade(config, "base")
        command.upgrade(config, "head")

    try:
        _run_in_thread(migrate)
    except OSError as error:  # pragma: no cover - environment guard
        pytest.skip(f"Postgres not reachable at {PG} (run `make up`): {error}")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # _env_file=None: tests never read a developer's .env (it may hold real API keys).
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        **{
            "CORTEXBI_ENV": "test",
            "database_url": APP_URL,
            "migration_database_url": OWNER_URL,
            "redis_url": REDIS_URL,
            "storage_backend": "local",
            "local_storage_path": str(tmp_path / "storage"),
            "auth_rate_limit_per_minute": 1000,
            "llm_provider": "none",  # AI tests install a ScriptedProvider via the `llm` fixture
            "chat_mode": "single",  # chat tests script one agent; test_ai covers team mode explicitly
        },
    )


@pytest.fixture
async def services(migrated: None, settings: Settings) -> AsyncIterator[Services]:
    owner = create_async_engine(OWNER_URL)
    async with owner.begin() as connection:
        await connection.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    await owner.dispose()

    queue = InlineQueue(
        handlers={
            "ingest_dataset": jobs.ingest_dataset,
            "run_analysis": jobs.run_analysis,
            "revise_narrative": jobs.revise_narrative,
            "deliver_alerts": jobs.deliver_alerts,
            "send_email": jobs.send_email,
            "email_report": jobs.email_report,
        }
    )
    built = await build_services(settings, queue=queue)
    built.mailer = MemoryMailer()
    queue.context["services"] = built
    await built.redis.flushdb()
    yield built
    await built.close()


@pytest.fixture
def llm(services: Services) -> ScriptedProvider:
    provider = ScriptedProvider()
    services.llm = provider
    return provider


@pytest.fixture
def queue(services: Services) -> InlineQueue:
    assert isinstance(services.queue, InlineQueue)
    return services.queue


@pytest.fixture
async def client(services: Services, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, services)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers={"Origin": ORIGIN}
        ) as http:
            yield http


@pytest.fixture
async def make_client(
    services: Services, settings: Settings
) -> AsyncIterator[Callable[[], httpx.AsyncClient]]:
    """Extra independent clients (separate cookie jars) for multi-user tests."""
    app = create_app(settings, services)
    clients: list[httpx.AsyncClient] = []

    def factory() -> httpx.AsyncClient:
        http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers={"Origin": ORIGIN}
        )
        clients.append(http)
        return http

    async with LifespanManager(app):
        yield factory
        for http in clients:
            await http.aclose()


async def _register(http: httpx.AsyncClient, email: str, name: str = "Test User") -> dict[str, Any]:
    response = await http.post(
        "/api/v1/auth/register", json={"email": email, "name": name, "password": "correct-horse-battery"}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _first_workspace(http: httpx.AsyncClient) -> str:
    response = await http.get("/api/v1/workspaces")
    assert response.status_code == 200, response.text
    workspace_id: str = response.json()[0]["id"]
    return workspace_id


Register = Callable[..., Awaitable[dict[str, Any]]]
FirstWorkspace = Callable[[httpx.AsyncClient], Awaitable[str]]


@pytest.fixture
def register() -> Register:
    return _register


@pytest.fixture
def first_workspace() -> FirstWorkspace:
    return _first_workspace

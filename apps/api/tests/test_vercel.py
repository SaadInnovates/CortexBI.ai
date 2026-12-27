"""Running on Vercel: database URLs, Blob storage, Queues jobs, Schedules and preview origins."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import httpx
import pytest
import vercel.queue as vq
from arq import Retry
from pydantic import SecretStr, ValidationError
from vercel.queue import embedded

from cortexbi_api.db import async_url, make_engine
from cortexbi_api.services import InlineQueue, Services
from cortexbi_api.settings import Settings
from cortexbi_api.storage import VercelBlobStorage
from cortexbi_api.vercel_jobs import (
    MAX_ATTEMPTS,
    TOPIC,
    RetryJob,
    VercelQueue,
    decode,
    encode,
    handle_message,
    job_functions,
    run_job,
)

NEON = "postgres://app:p%40ss@ep-cool-1-pooler.us-east-2.aws.neon.tech/neondb"

# ----------------------------------------------------------------------------- database URLs


def test_libpq_urls_become_asyncpg_urls() -> None:
    url = async_url(f"{NEON}?sslmode=require&channel_binding=require")
    assert (
        url == "postgresql+asyncpg://app:p%40ss@ep-cool-1-pooler.us-east-2.aws.neon.tech/neondb?ssl=require"
    )
    local = "postgresql+asyncpg://cortexbi_app:cortexbi_app@localhost:5433/cortexbi"
    assert async_url(local) == local
    settings = Settings(_env_file=None, database_url=f"{NEON}?sslmode=require")  # type: ignore[call-arg]
    assert settings.database_url.startswith("postgresql+asyncpg://")


def test_pooled_hosts_turn_off_prepared_statement_caching() -> None:
    pooled = make_engine(async_url(NEON), pool_size=2)
    assert pooled.url.query["prepared_statement_cache_size"] == "0"
    direct = make_engine("postgresql+asyncpg://u:p@ep-cool-1.us-east-2.aws.neon.tech/neondb")
    assert "prepared_statement_cache_size" not in direct.url.query


def test_production_needs_a_long_schedule_secret() -> None:
    base: dict[str, Any] = {
        "CORTEXBI_ENV": "production",
        "jwt_secret": "x" * 40,
        "secrets_encryption_key": "k",
        "cookie_secure": True,
    }
    with pytest.raises(ValidationError, match="CRON_SECRET"):
        Settings(_env_file=None, cron_secret="short", **base)  # type: ignore[call-arg]  # noqa: S106
    assert Settings(_env_file=None, cron_secret="s" * 32, **base).cron_secret  # type: ignore[call-arg]


# ----------------------------------------------------------------------------- Blob storage


class _FakeBlob:
    """The four vercel.blob functions the backend uses, in memory."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.accesses: set[str] = set()

    async def put_blob(self, pathname: str, body: AsyncIterator[bytes], **options: Any) -> None:
        self.accesses.add(options["access"])
        self.files[pathname] = b"".join([chunk async for chunk in body])
        assert options["content_length"] == len(self.files[pathname])

    def stream_blob(self, pathname: str, *, access: str) -> Any:
        self.accesses.add(access)
        data = self.files[pathname]

        @asynccontextmanager
        async def download() -> AsyncIterator[Any]:
            async def chunks() -> AsyncIterator[bytes]:
                for start in range(0, len(data), 3):
                    yield data[start : start + 3]

            yield chunks()

        return download()

    async def query_blobs(self, *, prefix: str) -> AsyncIterator[Any]:
        for name in sorted(self.files):
            if name.startswith(prefix):
                yield SimpleNamespace(pathname=name)

    async def delete_blob(self, names: list[str]) -> None:
        for name in names:
            del self.files[name]


async def test_blob_storage_streams_private_files(tmp_path: Path) -> None:
    blob = _FakeBlob()
    storage = VercelBlobStorage(blob)
    source = tmp_path / "data.parquet"
    source.write_bytes(b"parquet bytes")
    await storage.upload_file(source, "workspaces/w/datasets/d/v1/data.parquet")
    await storage.upload_file(source, "workspaces/w/datasets/other/v1/data.parquet")

    copy = tmp_path / "copy.parquet"
    await storage.download_file("workspaces/w/datasets/d/v1/data.parquet", copy)
    assert copy.read_bytes() == b"parquet bytes"
    assert blob.accesses == {"private"}  # never public URLs

    await storage.delete_prefix("workspaces/w/datasets/d")
    assert list(blob.files) == ["workspaces/w/datasets/other/v1/data.parquet"]
    with pytest.raises(ValueError, match="Unsafe"):
        await storage.upload_file(source, "../escape")


# ----------------------------------------------------------------------------- Queues jobs


def test_payloads_carry_bytes_as_base64() -> None:
    kwargs = {"to": "a@example.com", "attachments": [("report.pdf", "application/pdf", b"%PDF\x00")]}
    encoded = encode(kwargs)
    assert encoded["attachments"][0][2] == {"$bytes": "JVBERgA="}
    assert decode(encoded) == {
        "to": "a@example.com",
        "attachments": [["report.pdf", "application/pdf", b"%PDF\x00"]],
    }


async def test_vercel_queue_publishes_one_topic() -> None:
    sent: list[tuple[str, Any]] = []

    async def send(topic: str, payload: Any) -> None:
        sent.append((topic, payload))

    await VercelQueue(send).enqueue("run_analysis", workspace_id="w", run_id="r")
    assert sent == [(TOPIC, {"function": "run_analysis", "kwargs": {"workspace_id": "w", "run_id": "r"}})]


def test_every_worker_job_and_schedule_is_known() -> None:
    names = set(job_functions())
    assert {"ingest_dataset", "run_analysis", "send_email", "email_report"} <= names
    assert {"scheduled_analyses", "clean_up_demos", "daily_digests"} <= names


async def test_jobs_run_with_the_worker_context_and_retry_like_arq() -> None:
    calls: list[tuple[int, dict[str, Any]]] = []

    async def flaky(ctx: dict[str, Any], **kwargs: Any) -> None:
        calls.append((ctx["job_try"], kwargs))
        raise Retry(defer=90)

    async def broken(ctx: dict[str, Any]) -> None:
        raise RuntimeError("boom")

    functions = {"flaky": flaky, "broken": broken}
    payload = {"function": "flaky", "kwargs": encode({"data": b"x"})}
    with pytest.raises(RetryJob) as retry:
        await run_job(payload, attempt=1, ctx={"services": "s"}, functions=functions)
    assert retry.value.delay == 90
    assert calls == [(1, {"data": b"x"})]
    await run_job(payload, attempt=MAX_ATTEMPTS, ctx={}, functions=functions)  # last try: given up
    await run_job({"function": "broken"}, attempt=1, ctx={}, functions=functions)  # logged, not retried
    await run_job({"function": "nope"}, attempt=1, ctx={}, functions=functions)  # unknown: dropped


async def test_a_job_goes_through_the_real_queue_sdk_and_is_retried() -> None:
    attempts: list[int] = []
    closed: list[bool] = []

    class _Services:
        async def close(self) -> None:
            closed.append(True)

    async def build() -> _Services:
        return _Services()

    async def email(ctx: dict[str, Any], *, attachments: list[list[Any]]) -> None:
        attempts.append(ctx["job_try"])
        assert attachments == [["r.pdf", "application/pdf", b"\x00\x01"]]
        if ctx["job_try"] == 1:
            raise Retry(defer=1)

    @vq.subscribe(topic="test-cortexbi-jobs", consumer_group="test", retry_after=1)
    async def handle(message: vq.Message[dict[str, Any]]) -> None:
        # The same wiring as apps/api/vercel_worker.py, with a fake app and job.
        try:
            await handle_message(
                message.payload, message.metadata.delivery_count, build=build, functions={"email": email}
            )
        except RetryJob as retry:
            raise vq.RetryAfter(retry.delay) from retry

    async with embedded.embedded_queue_service() as service:
        client = service.get_async_client()
        await VercelQueue(client.send).enqueue(
            "email", attachments=[("r.pdf", "application/pdf", b"\x00\x01")]
        )
        await client.send(  # VercelQueue sends to TOPIC; this test's subscriber listens elsewhere
            "test-cortexbi-jobs",
            {
                "function": "email",
                "kwargs": encode({"attachments": [("r.pdf", "application/pdf", b"\x00\x01")]}),
            },
        )
        with anyio.fail_after(30):
            while len(attempts) < 2:
                await anyio.sleep(0.1)
    assert attempts == [1, 2]  # retried once, with the attempt count the job sees
    assert closed == [True, True]  # services closed after every delivery


# ----------------------------------------------------------------------------- Schedules


async def test_schedules_need_the_secret_and_only_queue_the_job(
    client: httpx.AsyncClient, services: Services, queue: InlineQueue
) -> None:
    path = "/api/v1/internal/schedules/daily_digests"
    assert (await client.post(path)).status_code == 404  # no CRON_SECRET: no such route

    services.settings.cron_secret = SecretStr("s" * 32)
    assert (await client.post(path, headers={"Authorization": "Bearer wrong"})).status_code == 401
    assert (await client.post("/api/v1/internal/schedules/drop_tables")).status_code == 422

    ok = await client.post(path, headers={"Authorization": f"Bearer {'s' * 32}"})
    assert ok.status_code == 202
    assert queue.pending == [("daily_digests", {})]


# ----------------------------------------------------------------------------- preview origins


async def test_cookie_requests_from_the_same_site_pass_the_csrf_check(
    client: httpx.AsyncClient, register: Any
) -> None:
    await register(client, "preview@example.com")
    # A preview deployment's own address isn't in CORS_ORIGINS, but it is the host being called.
    same_site = await client.post(
        "/api/v1/workspaces", json={"name": "P"}, headers={"Origin": "https://testserver"}
    )
    assert same_site.status_code == 201
    lookalike = await client.post(
        "/api/v1/workspaces", json={"name": "x"}, headers={"Origin": "https://testserver.evil.example"}
    )
    assert lookalike.status_code == 403


async def test_the_visitor_ip_comes_from_the_proxy_header_only_when_configured(
    client: httpx.AsyncClient, services: Services
) -> None:
    from fastapi import Request  # noqa: PLC0415

    from cortexbi_api.deps import client_ip  # noqa: PLC0415

    app = SimpleNamespace(state=SimpleNamespace(services=services))
    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"203.0.113.7, 10.0.0.1")],
        "client": ("10.0.0.1", 1234),
        "app": app,
    }
    assert client_ip(Request(scope)) == "10.0.0.1"  # not trusted by default: it could be faked
    services.settings.client_ip_header = "x-forwarded-for"
    assert client_ip(Request(scope)) == "203.0.113.7"


def test_cortexbi_database_url_wins_over_the_integrations_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://neondb_owner:x@ep-a-pooler.neon.tech/neondb")
    assert "neondb_owner" in Settings(_env_file=None).database_url  # type: ignore[call-arg]
    monkeypatch.setenv("CORTEXBI_DATABASE_URL", "postgres://cortexbi_app:y@ep-a-pooler.neon.tech/neondb")
    assert "cortexbi_app" in Settings(_env_file=None).database_url  # type: ignore[call-arg]


def test_the_app_logs_in_as_its_own_role_on_neons_host(monkeypatch: pytest.MonkeyPatch) -> None:
    owner = "postgres://neondb_owner:o@ep-a-pooler.neon.tech/neondb?sslmode=require"
    monkeypatch.setenv("DATABASE_URL", owner)
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", owner.replace("-pooler", ""))
    monkeypatch.setenv("DB_APP_PASSWORD", "a" * 32)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (
        settings.database_url
        == f"postgresql+asyncpg://cortexbi_app:{'a' * 32}@ep-a-pooler.neon.tech/neondb?ssl=require"
    )
    assert settings.migration_database_url.startswith("postgresql+asyncpg://neondb_owner:o@ep-a.neon.tech/")


def test_the_build_only_puts_plain_role_names_and_passwords_into_sql() -> None:
    import importlib.util  # noqa: PLC0415

    spec = importlib.util.spec_from_file_location(
        "vercel_build", Path(__file__).parents[1] / "vercel_build.py"
    )
    assert spec is not None
    assert spec.loader is not None
    vercel_build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vercel_build)
    statements = vercel_build.role_statements("cortexbi_app", "b" * 32)
    assert any("PASSWORD 'bbbb" in statement for statement in statements)
    with pytest.raises(SystemExit, match="DB_APP_PASSWORD"):
        vercel_build.role_statements("cortexbi_app", "x' SUPERUSER --" + "y" * 24)
    with pytest.raises(SystemExit, match="DB_APP_ROLE"):
        vercel_build.role_statements('app"; DROP', "b" * 32)

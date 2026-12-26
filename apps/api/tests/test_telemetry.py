"""Monitoring: /metrics is hidden unless configured, Sentry collects no personal data, traces export."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import sentry_sdk
from asgi_lifespan import LifespanManager
from pydantic import SecretStr

from cortexbi_api import telemetry
from cortexbi_api.main import create_app
from cortexbi_api.services import Services
from cortexbi_api.settings import Settings

TOKEN = "metrics-test-token-0123456789"  # noqa: S105 - test value


@pytest.fixture
async def metrics_client(services: Services, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    configured = settings.model_copy(update={"metrics_token": SecretStr(TOKEN)})
    app = create_app(configured, services)
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        yield http


@pytest.mark.integration
async def test_metrics_route_is_hidden_without_a_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/metrics")).status_code == 404
    assert (await client.get("/metrics", headers={"Authorization": "Bearer anything"})).status_code == 404


@pytest.mark.integration
async def test_metrics_count_requests_by_route_template(metrics_client: httpx.AsyncClient) -> None:
    assert (await metrics_client.get("/metrics")).status_code == 404, "token required"
    wrong = await metrics_client.get("/metrics", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 404

    await metrics_client.get("/api/v1/auth/providers")
    workspace = "11111111-2222-3333-4444-555555555555"
    await metrics_client.get(f"/api/v1/workspaces/{workspace}/datasets")  # 401: not signed in

    scraped = await metrics_client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert scraped.status_code == 200
    assert scraped.headers["content-type"].startswith("text/plain")
    body = scraped.text
    providers = 'cortexbi_http_requests_total{method="GET",route="/api/v1/auth/providers",status="2xx"}'
    assert f"{providers} 1.0" in body
    assert 'route="/api/v1/workspaces/{workspace_id}/datasets",status="4xx"' in body
    assert workspace not in body, "labels use the route template, never raw ids"
    assert "cortexbi_http_request_duration_seconds_bucket" in body
    assert "cortexbi_job_queue_depth 0.0" in body
    assert 'route="/metrics"' not in body, "scrapes aren't counted"


def test_sentry_is_off_without_a_dsn(settings: Settings) -> None:
    assert telemetry.init_sentry(settings, "api") is False


def test_sentry_collects_no_personal_data(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: seen.update(kwargs))
    monkeypatch.setattr(sentry_sdk, "set_tag", lambda *_: None)
    configured = settings.model_copy(
        update={"sentry_dsn": SecretStr("https://public@sentry.example.invalid/1")}
    )

    assert telemetry.init_sentry(configured, "worker") is True
    collection = seen["data_collection"]
    assert collection["user_info"] is False
    assert collection["cookies"] == {"mode": "off"}
    assert collection["http_bodies"] == []
    assert collection["url_query_params"] == {"mode": "off"}
    assert collection["gen_ai"] == {"inputs": False, "outputs": False}
    assert collection["database_query_data"] is False
    assert collection["stack_frame_variables"] is False
    headers = collection["http_headers"]["request"]
    assert headers["mode"] == "allowlist"
    assert "authorization" not in headers["terms"]
    assert "cookie" not in headers["terms"]
    assert seen["environment"] == "test"
    assert seen["server_name"] == "worker"


def test_tracing_is_off_without_an_endpoint(settings: Settings) -> None:
    assert telemetry.init_tracing(settings) is False


def test_traces_reach_an_otlp_collector() -> None:
    """In a fresh process (tracing is process-global): a request's span is posted to the collector."""
    script = textwrap.dedent(
        """
        import http.server, threading
        from fastapi.testclient import TestClient
        from opentelemetry import trace
        from cortexbi_api.main import create_app
        from cortexbi_api.settings import Settings

        received = []

        class Collector(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Collector)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        settings = Settings(
            _env_file=None,
            CORTEXBI_ENV="test",
            llm_provider="none",
            storage_backend="local",
            otel_exporter_otlp_endpoint=f"http://127.0.0.1:{server.server_port}",
        )
        app = create_app(settings)
        with TestClient(app) as http:
            assert http.get("/api/v1/auth/providers").status_code == 200
            assert http.get("/healthz").status_code == 200
        trace.get_tracer_provider().force_flush()
        paths = {path for path, _ in received}
        body = b"".join(data for _, data in received)
        assert paths == {"/v1/traces"}, paths
        assert b"cortexbi-api" in body
        assert b"/api/v1/auth/providers" in body
        assert b"/healthz" not in body, "health checks aren't traced"
        print("ok")
        """
    )
    done = subprocess.run(  # noqa: S603 - our own script, run with this interpreter
        [sys.executable, "-c", script], check=False, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr[-3000:]
    assert done.stdout.strip().endswith("ok")

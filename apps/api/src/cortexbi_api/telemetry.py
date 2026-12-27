"""Monitoring: Sentry errors, OpenTelemetry traces and Prometheus metrics.

Each part is off until its setting is filled in (see settings.py), so development and tests run
without any of them. Nothing here may send personal data: Sentry gets no user details, cookies,
request bodies, query strings, SQL parameters, AI prompts or local variables, and only an allowlist
of request headers.
"""

from __future__ import annotations

import hmac
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from . import __version__

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine

    from .settings import Settings

ARQ_QUEUE = "arq:queue"
UNTRACED = "healthz,readyz,metrics"
SAFE_HEADERS = ["user-agent", "content-type", "content-length", "x-request-id", "accept"]

# ----------------------------------------------------------------------------- Sentry


def init_sentry(settings: Settings, component: str) -> bool:
    """Start Sentry for this process ("api" or "worker"). Returns whether it was started."""
    if settings.sentry_dsn is None or not settings.sentry_dsn.get_secret_value():
        return False
    import sentry_sdk  # noqa: PLC0415 - only when configured

    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.env,
        release=f"cortexbi@{__version__}",
        server_name=component,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "allowlist", "terms": SAFE_HEADERS}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "gen_ai": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
    )
    sentry_sdk.set_tag("component", component)
    return True


# ----------------------------------------------------------------------------- OpenTelemetry


def init_tracing(
    settings: Settings, *, app: FastAPI | None = None, engine: AsyncEngine | None = None
) -> bool:
    """Send traces to the OTLP collector, if one is configured. Returns whether tracing started."""
    if not settings.otel_exporter_otlp_endpoint:
        return False
    # Imported here so processes without tracing don't pay for it.
    from opentelemetry import trace  # noqa: PLC0415
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # noqa: PLC0415
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor  # noqa: PLC0415
    from opentelemetry.sdk.resources import Resource  # noqa: PLC0415
    from opentelemetry.sdk.trace import TracerProvider  # noqa: PLC0415
    from opentelemetry.sdk.trace.export import BatchSpanProcessor  # noqa: PLC0415

    current = trace.get_tracer_provider()
    if isinstance(current, TracerProvider):
        provider = current  # already set up in this process (tests build several apps)
    else:
        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": settings.otel_service_name,
                    "service.version": __version__,
                    "deployment.environment.name": settings.env,
                }
            )
        )
        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        trace.set_tracer_provider(provider)
        HTTPXClientInstrumentor().instrument(tracer_provider=provider)

    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: PLC0415

        FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, excluded_urls=UNTRACED)
    if engine is not None:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor  # noqa: PLC0415

        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, tracer_provider=provider)
    return True


# ----------------------------------------------------------------------------- LangSmith


def init_langsmith(settings: Settings) -> bool:
    """Trace the AI agents to LangSmith when a key is set; otherwise make sure tracing is off.

    Unlike the rest of this module, traces can carry AI prompts and query results, but only when
    LANGSMITH_LOG_CONTENT is on. By default they hold names, timings, tokens, cost and errors.
    """
    from cortexbi_core.agents.tracing import configure_langsmith  # noqa: PLC0415

    key = settings.langsmith_api_key.get_secret_value() if settings.langsmith_api_key else ""
    client = configure_langsmith(
        api_key=key or None,
        project=settings.langsmith_project,
        endpoint=settings.langsmith_endpoint,
        log_content=settings.langsmith_log_content,
    )
    return client is not None


# ----------------------------------------------------------------------------- Prometheus


class Metrics:
    """One registry per app, so test apps don't collide in the global registry."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "cortexbi_http_requests",
            "HTTP requests handled, by route template and status class",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "cortexbi_http_request_duration_seconds",
            "Time to handle an HTTP request",
            ["method", "route"],
            buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
            registry=self.registry,
        )
        self.queue_depth = Gauge(
            "cortexbi_job_queue_depth",
            "Background jobs waiting to run (ingest, analysis, email)",
            registry=self.registry,
        )


def route_of(request: Request) -> str:
    """The route template ("/api/v1/workspaces/{workspace_id}"), never raw ids: keeps labels few.

    Included routers keep their own paths without the outer prefixes, so the prefix is recovered
    from the real path: whatever comes before the route's own path with its parameters filled in.
    """
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    if not isinstance(template, str):
        return "unmatched"
    path: str = request.scope.get("path", "")
    try:
        filled = getattr(route, "path_format", template).format(**request.path_params)
    except (KeyError, IndexError, ValueError):
        return template
    return path[: -len(filled)] + template if filled and path.endswith(filled) else template


class MetricsMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, metrics: Metrics) -> None:
        super().__init__(app)
        self.metrics = metrics

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = route_of(request)
            if route != "/metrics":
                self.metrics.requests.labels(request.method, route, f"{status // 100}xx").inc()
                self.metrics.latency.labels(request.method, route).observe(time.perf_counter() - started)


def metrics_allowed(settings: Settings, authorization: str | None) -> bool:
    if settings.metrics_token is None or not settings.metrics_token.get_secret_value():
        return False
    scheme, _, token = (authorization or "").partition(" ")
    expected = settings.metrics_token.get_secret_value()
    return scheme.lower() == "bearer" and hmac.compare_digest(token.encode(), expected.encode())


def render(metrics: Metrics) -> Response:
    return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

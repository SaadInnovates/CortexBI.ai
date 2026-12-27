"""Application factory. Run with ``uvicorn cortexbi_api.main:app``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from cortexbi_core.agents.tracing import flush_langsmith

from . import __version__
from .deps import ACCESS_COOKIE, REFRESH_COOKIE
from .errors import install_error_handlers, problem
from .observability import RequestContextMiddleware, configure_logging, log
from .routers import (
    ai,
    alerts,
    api_keys,
    auth,
    chat,
    connections,
    dashboards,
    datasets,
    demo,
    internal,
    invitations,
    notifications,
    runs,
    workspaces,
)
from .services import Services, build_services
from .settings import Settings, get_settings
from .telemetry import (
    ARQ_QUEUE,
    Metrics,
    MetricsMiddleware,
    init_langsmith,
    init_sentry,
    init_tracing,
    metrics_allowed,
    render,
)

API_PREFIX = "/api/v1"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class SecurityMiddleware(BaseHTTPMiddleware):
    """Security headers on every response, plus CSRF defence for cookie auth.

    Browsers attach cookies to cross-site requests, so a state-changing request
    authenticated by cookie must come from an allowed Origin. Bearer-token
    clients are not exposed to CSRF and are not checked.
    """

    def __init__(self, app: object, settings: Settings) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.allowed = set(settings.cors_origins)
        self.hsts = settings.env == "production"

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        uses_cookie = ACCESS_COOKIE in request.cookies or REFRESH_COOKIE in request.cookies
        has_bearer = request.headers.get("Authorization", "").lower().startswith("bearer ")
        if request.method in UNSAFE_METHODS and uses_cookie and not has_bearer:
            origin = request.headers.get("Origin") or _origin_of(request.headers.get("Referer"))
            if origin not in self.allowed and not _same_site(origin, request):
                return problem(403, "csrf", "Cross-site request blocked", "Origin not allowed", request)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if self.hsts:
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response


def _same_site(origin: str | None, request: Request) -> bool:
    """The page that sent the request is on the host it was sent to (same-origin).

    Covers deployments whose address isn't known in advance, such as each Vercel preview. A
    cross-site page can't pass: the browser sets Origin to that page and Host to this server.
    """
    if not origin:
        return False
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    return bool(host) and origin.split("://", 1)[-1] == host


def _origin_of(referer: str | None) -> str | None:
    if not referer:
        return None
    parts = referer.split("/")
    return "/".join(parts[:3]) if len(parts) >= 3 else None


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(json=settings.env != "development")
    init_sentry(settings, "api")
    init_langsmith(settings)
    metrics = Metrics()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = services is None
        app.state.services = services or await build_services(settings)
        init_tracing(settings, engine=app.state.services.engine)
        try:
            yield
        finally:
            flush_langsmith()
            if owned:
                await app.state.services.close()

    app = FastAPI(
        title="CortexBI API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    install_error_handlers(app)
    app.add_middleware(SecurityMiddleware, settings=settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Last-Event-ID", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(MetricsMiddleware, metrics=metrics)  # outermost: times the whole request
    app.state.metrics = metrics
    init_tracing(settings, app=app)

    api = APIRouter(prefix=API_PREFIX)
    for router in (
        auth.router,
        workspaces.router,
        datasets.router,
        runs.router,
        chat.router,
        ai.router,
        dashboards.router,
        dashboards.public,
        alerts.router,
        alerts.schedules,
        notifications.router,
        connections.router,
        invitations.router,
        invitations.public,
        api_keys.router,
        demo.router,
        internal.router,
    ):
        api.include_router(router)
    app.include_router(api)

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def prometheus_metrics(request: Request) -> Response:
        # Without METRICS_TOKEN, or with the wrong one, this route doesn't exist.
        if not metrics_allowed(settings, request.headers.get("Authorization")):
            return problem(404, "not-found", "Not found", "Not found", request)
        state: Services = request.app.state.services
        try:
            metrics.queue_depth.set(await state.redis.zcard(ARQ_QUEUE))
        except Exception:  # pragma: no cover - Redis down: keep serving the rest
            log.warning("metrics.queue_depth_unavailable")
        return render(metrics)

    @app.get("/healthz", tags=["ops"], include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"], include_in_schema=False)
    async def readyz(request: Request) -> JSONResponse:
        state: Services = request.app.state.services
        checks: dict[str, str] = {}
        try:
            async with state.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception:  # pragma: no cover - exercised manually
            checks["database"] = "unavailable"
        try:
            await state.redis.ping()
            checks["redis"] = "ok"
        except Exception:  # pragma: no cover
            checks["redis"] = "unavailable"
        healthy = all(v == "ok" for v in checks.values())
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "checks": checks}, 200 if healthy else 503
        )

    return app


def __getattr__(name: str) -> FastAPI:
    """``uvicorn cortexbi_api.main:app`` builds the app lazily (importing has no side effects)."""
    if name == "app":
        return create_app()
    raise AttributeError(name)

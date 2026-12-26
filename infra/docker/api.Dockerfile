# syntax=docker/dockerfile:1.7
# CortexBI API and worker: one image, two commands. Build from the repository root:
#   docker build -f infra/docker/api.Dockerfile -t cortexbi-api .
# API:        (default command) uvicorn on port 8000
# Worker:     arq cortexbi_api.jobs.WorkerSettings
# Migrations: alembic upgrade head   (run once per release, before starting the new API)

FROM python:3.11-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Dependencies first (cached until the lockfile changes), then the workspace's own packages.
COPY pyproject.toml uv.lock ./
COPY packages/cortexbi_core/pyproject.toml packages/cortexbi_core/
COPY packages/cortexbi_mcp/pyproject.toml packages/cortexbi_mcp/
COPY apps/api/pyproject.toml apps/api/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package cortexbi-api --no-install-workspace
COPY packages/cortexbi_core packages/cortexbi_core
COPY apps/api apps/api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package cortexbi-api --no-editable

FROM python:3.11-slim
RUN useradd --create-home --uid 10001 cortexbi
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY apps/api/alembic.ini ./alembic.ini
COPY apps/api/migrations ./migrations
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    CORTEXBI_ENV=production \
    # Uvicorn trusts X-Forwarded-For only from these addresses: set it to the web server's (or load
    # balancer's) address, so rate limits and the audit log see each visitor's own IP.
    FORWARDED_ALLOW_IPS=127.0.0.1
USER cortexbi
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
# Keep idle connections open longer than the proxies in front (Next.js, load balancers) so they
# never reuse a connection uvicorn is closing (ECONNRESET under load; uvicorn's default is 5s).
CMD ["uvicorn", "cortexbi_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", \
     "--timeout-keep-alive", "75"]

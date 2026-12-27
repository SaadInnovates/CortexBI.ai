# CortexBI

CortexBI is a multi-tenant analytics app for business data. Upload a spreadsheet or connect a database, and it explains what changed and why, forecasts what comes next, flags what looks wrong, and answers questions in plain English. Every number it shows links back to the query that produced it.

It is a full rebuild of an earlier Streamlit prototype (still in git history), written as a production-shaped SaaS: a FastAPI backend with Postgres row-level security, background workers, a Next.js frontend, and an AI layer that is checked against computed facts instead of trusted.

## What it does

**Analysis.** Each upload is profiled, its columns get roles (metric, dimension, time, entity), and an analysis run computes:

- KPIs, trends and period-over-period changes, with the change split by product, region, channel or any other dimension
- forecasts with an 80% range and a backtest of how accurate the method was on past data
- anomalies: robust z-scores within comparable groups for rows, and seasonal decomposition (STL) for periods. On labelled synthetic data this finds all 30 injected retail anomalies while flagging 30 rows; the prototype's isolation forest flagged 250 to find 28
- which dimension values are over-represented among anomalies (kept only if a corrected significance test says it isn't chance)
- drivers as correlations with 95% confidence intervals, labelled as correlation rather than cause, plus concentration risk and customer RFM segments

A written summary is generated from those facts. Every figure in it is matched against the computed values; a draft that cites a number that wasn't computed is sent back once, and if it fails again a plain template summary is used instead. Workspaces can require a person to approve a summary before it is published.

**Questions.** "Ask CortexBI" is a tool-calling agent (or a small team of agents: a lead, a data analyst and a chart designer) that can only read the data through read-only, sandboxed SQL. Answers show the SQL that ran, a table and a chart, and can be pinned to a dashboard.

**Around it:**

- data sources: CSV, Excel, Parquet and JSON uploads, plus Postgres, MongoDB and REST APIs with scheduled refresh
- dashboards with drag-and-resize widgets and read-only share links
- alerts when a scheduled analysis finds something, delivered in the app, by email, to Slack or to a signed webhook
- reports as PDF, HTML or Markdown, emailed on a schedule
- teams with roles (viewer, editor, admin, owner) and email invitations
- workspace API keys and Google sign-in
- a monthly AI budget per workspace, with a usage page that shows cost per agent and model
- a public demo: a throwaway workspace with sample data, deleted after 24 hours
- an MCP server that exposes the same read-only analysis tools to external agents

## Architecture

```mermaid
flowchart LR
    browser[Browser] -->|HTTPS| web[Next.js app]
    web -->|/api/v1 proxied, same-origin cookies| api[FastAPI]
    api --> pg[(Postgres<br/>row-level security)]
    api --> redis[(Redis<br/>queue, rate limits, events)]
    api --> s3[(S3-compatible storage<br/>uploads and Parquet)]
    worker[Arq worker] --> pg
    worker --> redis
    worker --> s3
    worker -->|DuckDB over Parquet| analytics[cortexbi_core<br/>analytics and agents]
    api --> analytics
    analytics -->|provider-neutral| llm[LLM: Groq or Claude]
    worker -->|email, Slack, webhooks| out[Notifications]
```

| Part | Where | Notes |
|---|---|---|
| Web app | `apps/web` | Next.js 16, TypeScript, Tailwind, TanStack Query, a generated OpenAPI client |
| API | `apps/api` | FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic v2 |
| Worker | `apps/api` (`cortexbi_api.jobs`) | Arq jobs: ingest, analysis, reports, email, alerts, scheduled runs, demo cleanup |
| Analytics and agents | `packages/cortexbi_core` | pandas, DuckDB, statsforecast, scikit-learn; LLM providers behind one interface |
| MCP server | `packages/cortexbi_mcp` | the agents' tools for Claude Desktop, IDEs and other agents |

## Design decisions

The reasoning behind each one, with the trade-offs and the alternatives turned down, is in [docs/adr](docs/adr/README.md).

- **Tenant isolation in the database, not just the code.** Every tenant table has a Postgres row-level security policy keyed on the current workspace, and the app connects as a role that can't bypass it. A missing `WHERE` clause returns nothing instead of another customer's data.
- **The AI never computes numbers.** Analytics are deterministic code; the language model writes about facts it is given, and a grounding check rejects any draft that uses a number it wasn't given. Chat reaches data only through SQL that is parsed, limited to a single `SELECT` over the dataset's own view, row-capped and time-limited.
- **Secrets stay secret.** Data source credentials are encrypted at rest and never returned to the browser. API keys, refresh tokens and invitation links are stored only as hashes. Outbound requests (REST sources, webhooks) block private networks and re-check redirects.
- **Cookies, not tokens in JavaScript.** The browser talks to the API through the web app's own origin, so the session lives in httpOnly cookies, with a rotating refresh token that revokes its whole family if one is reused.
- **Long work happens in the background.** Uploads, analyses and reports are queued jobs; the browser follows progress over server-sent events.
- **The LLM provider is a setting.** Groq is the default and Claude is supported; tests use a scripted provider, and `LLM_PROVIDER=none` runs everything without AI.

## Run it locally

You need [uv](https://docs.astral.sh/uv/), Node 24 with pnpm, and Docker.

```bash
cp .env.example .env              # then fill in at least GROQ_API_KEY, or set LLM_PROVIDER=none
make install                      # Python workspace and git hooks
make up                           # Postgres (port 5433), Redis and S3-compatible storage
make migrate                      # database schema
make api                          # http://localhost:8000
make worker                       # in another terminal (on Windows, run the same arq command)
cd apps/web && pnpm install && pnpm dev   # http://localhost:3000
```

Or run the whole product in containers, built from this repository:

```bash
docker compose -f infra/docker-compose.yml --profile app up --build   # http://localhost:3000
```

Email is optional. To see the emails the app sends without sending any, start the local mail catcher with `docker compose -f infra/docker-compose.yml --profile mail up -d mailpit`, point `SMTP_HOST` at `localhost:1025`, and read them at http://localhost:8025.

Every setting is listed, with what it does, in [`.env.example`](.env.example).

## Checks

```bash
make check                        # ruff, mypy (strict), and the Python test suites (API tests need `make up`)
make evals                        # the eval harness offline, for free
make evals-live                   # golden questions against Groq (uses API credits)
make evals-live ARGS="--min-accuracy 0.9 --require-grounded"  # exit 1 below the bar
cd apps/web && pnpm exec eslint src && pnpm typecheck && pnpm exec vitest run && pnpm build
cd apps/web && pnpm e2e           # Playwright + axe against the running stack (API, worker, web)
```

The API tests run against real Postgres, Redis and storage, including the row-level security policies. The end-to-end tests sign up a fresh account each run, upload a file, run and approve an analysis, check a cited number, create a dashboard, and scan every page with axe (WCAG 2.2 AA) in light and dark mode. CI runs all of the above, end-to-end tests included, and builds both production images.

A separate workflow (`.github/workflows/evals.yml`) runs the golden questions against Groq every Monday and on demand from the Actions tab. It fails below 90% accuracy or when a generated summary fails the grounding check, and attaches the full report. It needs a `GROQ_API_KEY` repository secret, which can hold several keys separated by commas; when one hits its rate limit, the run moves to the next. Each run uses Groq credits. If you are on Groq's free plan, set a `GROQ_TOKENS_PER_MINUTE` repository variable (8000) so the run stays under the limit.

## Deployment

**Vercel (free plan):** the web app, the API, background jobs (Vercel Queues), timed jobs (Vercel Schedules), Neon Postgres, Upstash Redis and private Vercel Blob storage, all in one project. Step-by-step guide: [docs/deploy/vercel.md](docs/deploy/vercel.md).

**Docker, anywhere else:** the images are in `infra/docker`:

- `api.Dockerfile` builds one image for the API (`uvicorn`, the default command), the worker (`arq cortexbi_api.jobs.WorkerSettings`) and migrations (`alembic upgrade head`, run once per release before the new API starts).
- `web.Dockerfile` builds the Next.js standalone server. The API address is fixed at build time (`--build-arg CORTEXBI_API_URL=...`), because the web server proxies `/api/v1` to it.

In production, set `CORTEXBI_ENV=production`; the API then refuses to start without a random `JWT_SECRET`, a `SECRETS_ENCRYPTION_KEY` and `COOKIE_SECURE=true`. Set `FORWARDED_ALLOW_IPS` to the web server's address so rate limits see each visitor's own IP.

## Monitoring

Each part is off until its setting is filled in (see the Monitoring section of `.env.example`):

- **Errors:** set `SENTRY_DSN` to report errors from the API and the worker to Sentry. Reports carry no user details, cookies, request bodies, query strings, SQL parameters, AI prompts or local variables, and only an allowlist of request headers.
- **Traces:** set `OTEL_EXPORTER_OTLP_ENDPOINT` to send OpenTelemetry traces (each request, its SQL queries and outgoing HTTP calls) to any OTLP collector, such as Jaeger, Grafana Tempo or Honeycomb.
- **Metrics:** set `METRICS_TOKEN` and scrape `/metrics` with `Authorization: Bearer <token>` for Prometheus metrics: requests and latency per route, and how many background jobs are waiting. Without the token the route returns 404.
- **AI traces:** set `LANGSMITH_API_KEY` to trace the AI agents to LangSmith. Each chat answer, analysis summary and column-role suggestion becomes one trace, with its model calls (model, tokens, cost) and tool calls (SQL, charts, delegations) nested inside. By default only names, timings, token counts, cost and errors are sent. `LANGSMITH_LOG_CONTENT=true` adds prompts, questions, SQL and query results, which are customer data. The evals trace with full content when the key is set, because their data is synthetic; in GitHub, add `LANGSMITH_API_KEY` as a secret and optionally a `LANGSMITH_PROJECT` variable (default `cortexbi-evals`).
- **Logs:** one JSON line per request, with a request ID that is also returned in the `X-Request-ID` header. `/healthz` reports that the process is up, and `/readyz` that it can reach Postgres and Redis.

## Load test

[`infra/k6/api.js`](infra/k6/api.js) signs in once, then has virtual users browse a workspace: the workspace list, datasets, analyses, one analysis's full results, dashboards and unread alerts. It goes through the web app's `/api` proxy, like a browser.

```bash
docker compose -f infra/docker-compose.yml --profile app up -d
docker run --rm -i -e BASE_URL=http://host.docker.internal:3000 -e VUS=100 \
  -e EMAIL=you@example.com -e PASSWORD=... grafana/k6 run - < infra/k6/api.js
```

Results on a laptop (8 GB RAM, everything in Docker Desktop, one API process), 1.5-minute runs:

| Virtual users | Requests | Throughput | Median | p95 | Errors |
| --- | --- | --- | --- | --- | --- |
| 20 | 2,253 | 24 req/s | 10 ms | 17 ms | 0 |
| 100 | 9,981 | 106 req/s | 70 ms | 339 ms | 0 |

The test fails if more than 1% of requests fail, or if p95 goes over 400 ms for lists or 800 ms for an analysis's full results. The first 100-user run turned up connection resets between the web server and the API: uvicorn was closing idle connections (after 5 seconds) just as the proxy reused them. The API image now keeps them open for 75 seconds.

## Project layout

```
apps/api/            FastAPI app, worker jobs, Alembic migrations, API tests
apps/web/            Next.js app
packages/cortexbi_core/   analytics, connectors, agents, evals, synthetic datasets
packages/cortexbi_mcp/    MCP server
infra/               docker-compose, Dockerfiles, Postgres and storage config
tests/               characterization tests against the original prototype's numbers
```

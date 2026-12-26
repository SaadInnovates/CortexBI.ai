# 0001. Rebuild the Streamlit prototype as a web app, an API and a background worker

- Status: Accepted
- Date: December 2026

## Context

The first CortexBI was a Streamlit app of about 6,000 lines. One `app.py` of roughly 1,400 lines mixed the interface, session state, persistence and serialisation. An analysis ran inside the request that started it, so the page froze until it finished, and the workflow object (with its LLM client) was rebuilt on every call.

It also had problems that a rewrite fixes more cheaply than patches would:

- Database passwords and raw CSV bytes were saved into the history collection with each run.
- User-supplied URLs were fetched server-side with no checks, so a REST source could reach internal addresses.
- There was no sign-in and no idea of separate customers.
- The "agents" were if/else templates, and chat matched keywords such as `"summary" in question`.

The goal for v2 was a multi-tenant product someone could actually use, built the way a team would build it.

## Decision

Split the product into three deployable parts in one repository:

- **Web app** (`apps/web`): Next.js and TypeScript. It renders the interface and proxies `/api/v1` to the API, so the browser only ever talks to one origin.
- **API** (`apps/api`): FastAPI with SQLAlchemy 2 (async), Alembic and Pydantic v2. It owns authentication, permissions and every read and write.
- **Worker** (`cortexbi_api.jobs`): Arq jobs on Redis for anything slow: ingesting files, importing from sources, analyses, reports, email, alerts and scheduled runs. The browser follows progress over server-sent events.

The analytics and the agents live in a separate package, `packages/cortexbi_core`, with no web dependencies, so the API, the worker, the evals and the MCP server all use the same code.

The legacy analytics were ported function by function behind characterisation tests, whose results are frozen in `packages/cortexbi_core/tests/data/legacy_parity.json`. Then the old code was deleted. It remains in git history.

## Consequences

- Slow work no longer blocks a request, and the worker scales separately from the API.
- The OpenAPI schema generates the web app's typed client, so a changed endpoint fails the type-check instead of failing in production.
- There are now four things to run instead of one: web, API, worker and their stores (Postgres, Redis, S3-compatible storage). Docker Compose and the CI end-to-end job start all of them.
- Arq needs POSIX signals, so the worker command in the Makefile does not run on Windows; local Windows runs start it with signal handling turned off.

## Alternatives considered

- **Keep Streamlit and refactor.** Cheaper at first, but Streamlit reruns the script on each interaction, has no real routing or auth model, and keeps long jobs in the user's session.
- **One Next.js app with server actions and no separate API.** Fewer moving parts, but the analytics stack is Python (pandas, DuckDB, statsforecast, scikit-learn), and a public REST API with keys was a requirement.
- **Celery instead of Arq.** More mature, but heavier to configure; Arq is async like the rest of the API and Redis was already needed for rate limits and progress events.

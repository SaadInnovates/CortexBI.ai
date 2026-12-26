# 0002. Keep workspaces apart with Postgres row-level security

- Status: Accepted
- Date: December 2026

## Context

CortexBI is multi-tenant: many workspaces share one database. Every tenant table carries a `workspace_id`, and every query has to filter on it. If isolation depends only on application code, one forgotten `WHERE workspace_id = ...` in one endpoint shows a customer someone else's data. That is the worst failure a product like this can have, and code review alone does not reliably catch it.

## Decision

Enforce the boundary in Postgres itself, and keep the application filter as a second layer.

- Every tenant table has row-level security enabled **and forced**, with one policy: `workspace_id = current_setting('app.workspace_id')`, for both reading (`USING`) and writing (`WITH CHECK`).
- The API connects as `cortexbi_app`, a role created `NOBYPASSRLS` and not the owner of the tables, so the policy applies to every query it runs. Migrations run as a separate owner role.
- For each request, the API sets the workspace with `set_config('app.workspace_id', ..., true)`. The `true` makes it local to the transaction, so it cannot leak into the next request that reuses the pooled connection.
- With no workspace set, the setting is empty and the policy matches no rows.

## Consequences

- A missing filter returns nothing instead of another workspace's rows. A bug becomes an empty page, not a data leak.
- The API tests run against real Postgres and cover the policies, including cross-workspace reads returning 404.
- Every new tenant table needs its policy in the migration that creates it. This is easy to forget, so the migrations repeat one pattern.
- Work that genuinely spans workspaces, such as the demo clean-up job and sign-in lookups, has to be written deliberately: user and membership tables sit outside the policy, and cross-workspace jobs set each workspace in turn.
- Postgres has to evaluate the policy on every query. At this scale the cost doesn't show up.

## Alternatives considered

- **Filter in the repository layer only.** Simpler, and it is still done, but on its own one mistake leaks data.
- **A schema or database per workspace.** Strong isolation, but migrations, connection pools and the free demo workspaces multiply with every customer.

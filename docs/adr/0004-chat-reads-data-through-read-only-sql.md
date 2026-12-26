# 0004. Chat reads data only through validated, sandboxed SQL

- Status: Accepted
- Date: December 2026

## Context

Chat answers questions by having agents write SQL against the user's dataset. That SQL is written by a model, so it has to be treated as untrusted input. The prompt can be steered by text inside the data itself, the model can simply make mistakes, and a single query engine can, if allowed, read files, open network connections, attach other databases or change its own settings.

## Decision

Run model-written SQL through two independent layers, in `cortexbi_core/agents/sql.py`, so a gap in one is covered by the other.

1. **Static validation with sqlglot.**
   - The input must parse as exactly one statement, and it must be a query (`SELECT`, a set operation or a CTE).
   - Every table reference must be the dataset's view, `data`, or a CTE defined in the same query. No schemas, file paths or table functions such as `read_csv('/etc/passwd')`.
   - Functions that touch files, the network, settings or the environment are denied by name.
2. **Sandboxed execution in DuckDB.**
   - The dataset is copied into an in-memory table.
   - Then `enable_external_access` is turned off and the configuration is locked, so even a query that slipped past validation cannot read files, attach databases or change settings.
   - Each query has a 10-second time limit and returns at most 1,000 rows. A larger result is marked as truncated.

Every answer shows the SQL that produced it, so a person can check it.

## Consequences

- Injection attempts such as `DROP`, `COPY`, `ATTACH` and file-reading functions are rejected; the core tests cover them.
- The agents can only see the one dataset the conversation is about.
- Some legitimate SQL is refused, for example a function whose name happens to match the deny list. A refused query comes back as an error the agent can recover from by rewriting it.
- The row cap means an agent asking for every row of a large table gets a sample. That is deliberate: answers should aggregate rather than dump rows.

## Alternatives considered

- **Give the model the real database connection with a read-only user.** It still leaves files, settings and expensive queries exposed, and it couples chat to the storage engine.
- **Only let the model call fixed tools ("sum this column by that one"), with no SQL.** Safer still, but too narrow: real questions need joins on the dataset, filters, windows and CTEs.
- **Validation only, or sandboxing only.** Each layer has blind spots on its own. Together they are cheap.

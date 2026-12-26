# Architecture decision records

Each record explains one decision that shapes CortexBI: the problem, what was chosen, what it costs, and what was turned down. They were written down in December 2026, at the end of the v2 rebuild, from decisions already in the code.

| # | Decision | Status |
|---|---|---|
| [0001](0001-rebuild-as-web-app-api-and-worker.md) | Rebuild the Streamlit prototype as a web app, an API and a background worker | Accepted |
| [0002](0002-tenant-isolation-with-row-level-security.md) | Keep workspaces apart with Postgres row-level security | Accepted |
| [0003](0003-ai-writes-about-numbers-it-never-computes.md) | The AI writes about numbers it never computes | Accepted |
| [0004](0004-chat-reads-data-through-read-only-sql.md) | Chat reads data only through validated, sandboxed SQL | Accepted |
| [0005](0005-datasets-as-parquet-queried-with-duckdb.md) | Store every dataset as Parquet and query it with DuckDB | Accepted |
| [0006](0006-sessions-in-httponly-cookies.md) | Keep sessions in httpOnly cookies with rotating refresh tokens | Accepted |

A new record gets the next number and the same sections: Context, Decision, Consequences, Alternatives considered. A decision that changes is not edited away; a new record replaces it and the old one is marked "Superseded by".

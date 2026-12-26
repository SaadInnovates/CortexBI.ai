# Security

## Reporting a vulnerability

Please report security problems privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Don't open a public issue.

Include what you found, how to reproduce it and what an attacker could do with it. You'll get a reply within a week. Please give us a reasonable time to fix it before you publish anything.

Test only against your own local copy (see "Run it locally" in the README) or a demo workspace. Don't access other people's data, run denial-of-service tests, or send spam through the email and webhook features.

## How CortexBI protects data

**Tenant isolation**
- Every table holding a workspace's data has a Postgres row-level security policy. The API connects as a role that can't bypass it and sets the current workspace for each request, so a missing filter returns no rows instead of another workspace's data.
- Requests for another workspace's resources return 404, not 403, so ids can't be probed.
- Roles (owner, admin, editor, viewer) are checked on every endpoint. API keys are limited to one workspace and to the lower of the key's role and its creator's current role.

**Accounts and sessions**
- Passwords are hashed with argon2. Sign-in checks take the same time for unknown emails, and sign-in is rate limited.
- Sessions live in httpOnly cookies, never in JavaScript. Access tokens last 15 minutes. Refresh tokens rotate on every use, and reusing an old one revokes the whole session family.
- Requests that change data and use cookies must come from an allowed origin (CSRF protection).
- API keys, refresh tokens and invitation links are stored only as hashes.

**Secrets and outbound requests**
- Data source passwords and API keys are encrypted at rest (Fernet) and never returned to the browser or written to logs or run settings.
- REST data sources and webhooks may reach only public HTTPS addresses. Each address is resolved and checked against private, loopback and link-local ranges, redirects are checked again, and responses have size and time limits.
- Webhooks are signed (HMAC-SHA256 over the message id, timestamp and body) so receivers can verify them.

**AI and SQL**
- Chat reaches data only through SQL that is parsed and allowed only if it is a single query over the dataset's own view; table functions, file paths and functions that touch files, the network or settings are rejected. Queries then run in an in-memory DuckDB with external access disabled and its configuration locked, with a timeout and a row cap, so a query that slipped past the first check still can't read files or attach databases.
- AI-written summaries are checked against the computed numbers; a summary that uses a number it wasn't given is retried once, then replaced with a template.

**Operations**
- Responses carry security headers (`nosniff`, `X-Frame-Options: DENY`, a strict Content Security Policy on the API, HSTS in production).
- In production the API refuses to start without a random `JWT_SECRET`, a `SECRETS_ENCRYPTION_KEY` and secure cookies.
- An append-only audit log (the app's database role can't change or delete entries) records sign-ins, membership changes, data source changes, key creation and similar events. Admins can read it in the app.
- Error reports to Sentry, when enabled, carry no personal data, cookies, request bodies or auth headers.
- The containers run as non-root users.

## Supported versions

Only the latest version on the `main` branch gets security fixes.

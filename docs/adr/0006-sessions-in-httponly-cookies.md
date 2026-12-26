# 0006. Keep sessions in httpOnly cookies with rotating refresh tokens

- Status: Accepted
- Date: December 2026

## Context

A common pattern for single-page apps is to keep a JWT in `localStorage` and send it in an `Authorization` header. Any script that runs on the page can read `localStorage`, though, so one cross-site scripting bug, or one compromised npm dependency, hands over the session. CortexBI also has to support long sessions (people leave dashboards open for days) without long-lived tokens that can't be withdrawn.

## Decision

- **Same origin.** The browser only talks to the Next.js app, which proxies `/api/v1` to the API. Cookies can then be first-party, `HttpOnly` and `SameSite`, with no cross-origin CORS setup for the main app.
- **Short access token, long refresh token, both in httpOnly cookies.** The access token lasts 15 minutes. The refresh token lasts 30 days, and only its hash is stored, like a password.
- **Rotation with reuse detection.** A refresh token works once: each refresh issues a new one. Each sign-in starts a token *family*. If a token that was already used is presented again, someone has a copy, so the whole family is revoked and both parties must sign in again.
- **Other credentials follow the same rule.** API keys, invitation links and dashboard share links are stored only as hashes and shown once.
- **Programmatic access uses API keys,** sent as a header, with their own rate limit. Cookies are for browsers only.

## Consequences

- Page scripts can't read the session, so an XSS bug can act as the user while the page is open but can't take the session away with it.
- A stolen refresh token stops working after the first time the real user or the thief uses it.
- The web app and the API must be served from the same site, or a proxy must make them appear so. Production keeps the same layout as local development.
- Because tokens are stored only as hashes, a lost link or key can't be shown again; the user creates a new one, which turns off the old one.

## Alternatives considered

- **Tokens in `localStorage`.** Simplest to build, but readable by any script on the page.
- **Server-side sessions only (a session ID looked up on every request).** Easy to revoke, but every request hits the session store, and API keys would still need a separate path.
- **A third-party auth service.** Faster to start, but adds a vendor dependency and cost, and email sign-in, Google sign-in, invitations and the guest demo all needed custom behaviour anyway.

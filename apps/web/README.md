# CortexBI web app

The Next.js frontend. Setup, architecture and the full stack are described in the [main README](../../README.md).

```bash
pnpm install
pnpm dev                 # http://localhost:3000; proxies /api/v1 to the API at CORTEXBI_API_URL (default http://127.0.0.1:8000)
pnpm run api:types       # regenerate the typed API client after changing the API
pnpm exec eslint src && pnpm exec tsc --noEmit && pnpm exec vitest run
```

Read `AGENTS.md` before changing Next.js code: this version of Next differs from older documentation.

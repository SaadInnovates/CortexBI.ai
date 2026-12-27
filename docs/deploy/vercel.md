# Deploying CortexBI to Vercel

Everything runs on Vercel, on the free Hobby plan:

| Part | On Vercel |
|---|---|
| Web app (`apps/web`, Next.js) | Vercel Services, service `web` |
| API (`apps/api`, FastAPI) | Vercel Services, service `api` (Python functions) |
| Background jobs (imports, analyses, summaries, emails) | Vercel Queues: each job runs in its own function (`apps/api/vercel_worker.py`) |
| Timed jobs (scheduled analyses, demo clean-up, daily digest) | Vercel Schedules (`schedules` in `vercel.json`) |
| Postgres | Neon, from the Vercel Marketplace |
| Redis (rate limits, live progress) | Upstash, from the Vercel Marketplace |
| Uploaded files and datasets | Vercel Blob, a private store |

`vercel.json` routes `/api/*`, `/healthz` and `/readyz` to the API and everything else to the
web app, on one domain, so login cookies work without cross-site settings. Locally nothing
changes: Docker Compose plus the Arq worker, as before.

## Limits to know first

- **Services, Queues, Schedules and Large Functions are in beta** on Vercel.
- **Uploads: at most 4.5 MB per file.** Vercel functions reject larger request bodies. Bigger
  datasets can come in through a data source (Postgres, MongoDB, REST), which the worker fetches
  itself.
- **Each request or job has 5 minutes** and 2 GB of memory on Hobby. Small and medium datasets fit
  well; very large ones may not.
- **Timed jobs can start up to 15 minutes late** on Hobby, and run at most every 15 minutes.
- Vercel's Hobby plan is meant for personal, non-commercial projects. Check Vercel's terms if this
  changes.

## 1. Create the Vercel project

1. Sign up at **vercel.com** with your GitHub account.
2. **Add New → Project**, then import the `CortexBI.ai` repository.
3. Leave the root directory as the repository root. Vercel reads `vercel.json` and finds the two
   services.
4. Click **Deploy**. This first build fails at the API's migration step because there is no
   database yet. That is expected; the next steps fix it.

## 2. Add the database (Neon)

1. In the project, open **Storage → Create Database → Neon** (Serverless Postgres), pick the free
   plan and the region closest to the project's functions (Washington, D.C. / `iad1` by default).
2. Connect it to the project for **Production** (and Preview, if previews should work).
   Vercel adds `DATABASE_URL` (pooled), `DATABASE_URL_UNPOOLED` (direct) and a few `PG*`
   variables. Both URLs log in as the database owner.

You don't set any database address yourself. Each production build uses
`DATABASE_URL_UNPOOLED` (the owner) to create the app's own login, `cortexbi_app`, with the
password in `DB_APP_PASSWORD` (step 4), and to migrate. The API then logs in as `cortexbi_app`
on Neon's pooled host. Row-level security applies to that role, so one workspace can never read
another's rows.

## 3. Add Redis (Upstash) and file storage (Blob)

1. **Storage → Create Database → Upstash for Redis**, free plan, same region. Connect it to the
   project. It adds `REDIS_URL`, which the API reads as is.
2. **Storage → Create → Blob**. Choose **Private** access (it can't be changed later) and connect
   it to the project. It adds `BLOB_STORE_ID`, which the API uses with the function's own
   credentials.

## 4. Set the environment variables

**Settings → Environment Variables.** Add these for **Production**; add them for **Preview** too
if you want previews to work. Values in angle brackets are yours to fill in.

| Name | Value |
|---|---|
| `CORTEXBI_ENV` | `production` |
| `DB_APP_PASSWORD` | a random string of at least 24 letters and digits (the app's database password) |
| `VERCEL_SUPPORT_LARGE_FUNCTIONS` | `1`: the API's bundle (about 530 MB, mostly the analytics libraries) is over the standard 500 MB Python limit. Large Functions (public beta) allow up to 5 GB |
| `DB_POOL_SIZE` | `2` |
| `JOB_QUEUE` | `vercel` |
| `STORAGE_BACKEND` | `vercel_blob` |
| `CRON_SECRET` | a random string of at least 16 characters |
| `JWT_SECRET` | a random string of at least 32 characters |
| `SECRETS_ENCRYPTION_KEY` | a random string (encrypts data-source passwords; keep it forever) |
| `COOKIE_SECURE` | `true` |
| `CLIENT_IP_HEADER` | `x-forwarded-for` |
| `MAX_UPLOAD_BYTES` | `4000000` |
| `WEB_URL` | your public address, `https://<your-project>.vercel.app` (or your own domain). Not the `-<team>.vercel.app` one, which only you can open |
| `CORS_ORIGINS` | `["https://<your-project>.vercel.app"]` |
| `LLM_PROVIDER` | `groq` |
| `GROQ_API_KEY` | your Groq key, or several separated by commas |
| `GROQ_TOKENS_PER_MINUTE` | `8000` on Groq's free plan |

Optional:

- Email: `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `MAIL_FROM`.
- Google sign-in: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`. Add
  `<WEB_URL>/api/v1/auth/google/callback` as a redirect URI in the Google Cloud console.
- AI fallbacks, used when Groq fails (rate limit, refused account, outage): `GEMINI_API_KEY`
  (from aistudio.google.com; free while no billing is linked), `COHERE_API_KEY` (a production key:
  Cohere's trial keys are not allowed for production use) and `OPENROUTER_API_KEY`, tried in that
  order. `GEMINI_MODEL`, `COHERE_MODEL` and `OPENROUTER_MODEL` choose the models; each can list
  several, comma-separated, tried in order.
- AI traces: `LANGSMITH_API_KEY`. Leave `LANGSMITH_LOG_CONTENT` off in production; it would send
  customer prompts and data to LangSmith.

To make random strings, run this on your machine and paste the output into Vercel:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Never put these values in the repository or in chat.

## 5. Deploy

1. **Deployments**, then the failed deployment's **⋯ → Redeploy** (or push a commit to `main`).
2. In the build log for the `api` service, look for:
   - `vercel_build: copied cortexbi_core into .../_vendor`
   - `vercel_build: the app's role 'cortexbi_app' is ready`
   - `vercel_build: database migrated`
   - `vercel_build: the app connects as 'cortexbi_app', which row-level security applies to`

   If the last check fails, `DB_APP_PASSWORD` is missing for Production. Add it and redeploy.
   A failed build never replaces the live version.
3. Open `https://<your-project>.vercel.app/healthz` (should show `{"status":"ok"}`) and `/readyz` (database and
   Redis reachable).
4. Sign up, upload a small CSV, run an analysis and approve the summary. The analysis runs on
   Vercel Queues; the project's logs show each job as `job.done`.
5. The project's schedules page lists the three timed jobs from `vercel.json`.

## How deployments work from here

- **Production:** every push to `main` builds both services, migrates the database, then goes
  live. Rolling back in Vercel rolls back the web app and the API together.
- **Previews:** every other branch and pull request gets its own URL. Preview builds don't run
  migrations, and they share the production database unless you give Preview its own database
  (Neon can create a database branch per preview; see Neon's Vercel integration docs).
- **Schema changes** must keep working with the previous version of the code for the few minutes
  between migration and go-live (add columns before using them; remove them a release later).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Build fails: `connect Neon (DATABASE_URL_UNPOOLED)` | Neon isn't connected to the project for Production. |
| Build fails: `bypasses row-level security` | `DB_APP_PASSWORD` is unset for Production. |
| `403 Cross-site request blocked` | The page and the API are on different domains. Use one domain, and add custom domains to `CORS_ORIGINS`. |
| Uploads fail with 413 | The file is over 4.5 MB. |
| Build fails: `LAMBDA_SIZE_EXCEEDED` | `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` is missing. Add it and redeploy. |
| Analyses stay "queued" | `JOB_QUEUE` isn't `vercel`, or the build log shows no queue subscriber. Check the function logs for `job.` lines. |
| Timed jobs never run | `CRON_SECRET` is missing, so the schedule routes answer 404. |

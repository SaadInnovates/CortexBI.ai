"""Typed, environment-driven configuration (12-factor). One instance per process."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

from .db import async_url

_REPO_ENV = Path(__file__).resolve().parents[4] / ".env"

_DEV_SECRET = "dev-only-insecure-secret-change-me-0123456789"  # noqa: S105 - rejected outside development


class Settings(BaseSettings):
    # The repo-root .env applies wherever the process starts; a .env in the working directory overrides it.
    model_config = SettingsConfigDict(env_file=(_REPO_ENV, ".env"), env_file_encoding="utf-8", extra="ignore")

    env: Literal["development", "test", "production"] = Field("development", alias="CORTEXBI_ENV")

    # The API connects as a non-superuser so Postgres row-level security applies.
    # Plain postgres:// URLs (as Neon and other hosts give them) are accepted too; see db.async_url.
    # CORTEXBI_DATABASE_URL wins over DATABASE_URL, which hosting integrations (Neon on Vercel)
    # set to their owner account: the app must use its own role (docs/deploy/vercel.md).
    database_url: str = Field(
        "postgresql+asyncpg://cortexbi_app:cortexbi_app@localhost:5433/cortexbi",
        validation_alias=AliasChoices("cortexbi_database_url", "database_url"),
    )
    # DATABASE_URL_UNPOOLED: Neon's direct owner connection on Vercel, used when this isn't set.
    migration_database_url: str = Field(
        "postgresql+asyncpg://cortexbi:cortexbi@localhost:5433/cortexbi",
        validation_alias=AliasChoices("migration_database_url", "database_url_unpooled"),
    )
    db_app_role: str = "cortexbi_app"
    # Set: the app logs in as db_app_role with this password, on DATABASE_URL's host and database.
    # On Vercel the build creates the role with it, so DATABASE_URL can stay Neon's owner URL.
    db_app_password: SecretStr | None = None
    # Connections each process keeps open. On serverless hosts (many small instances) keep it small.
    db_pool_size: int = 10
    redis_url: str = "redis://localhost:6379/0"

    # Background jobs: "arq" (a worker process reading Redis; local and Docker) or "vercel"
    # (Vercel Queues, which runs each job in a function; see docs/deploy/vercel.md).
    job_queue: Literal["arq", "vercel"] = "arq"
    # Vercel Schedules call /api/v1/internal/schedules/* with "Authorization: Bearer <CRON_SECRET>".
    # Unset: those routes answer 404.
    cron_secret: SecretStr | None = None

    s3_endpoint_url: str | None = "http://localhost:8333"
    s3_access_key_id: str = "cortexbi"
    s3_secret_access_key: SecretStr = SecretStr("cortexbi-dev-secret")
    s3_bucket: str = "cortexbi-datasets"
    s3_region: str = "us-east-1"
    # "vercel_blob": a private Vercel Blob store (BLOB_STORE_ID / BLOB_READ_WRITE_TOKEN from Vercel).
    storage_backend: Literal["s3", "local", "vercel_blob"] = "s3"
    local_storage_path: str = ".storage"

    jwt_secret: SecretStr = SecretStr(_DEV_SECRET)
    jwt_issuer: str = "cortexbi"
    access_token_ttl_seconds: int = 15 * 60
    refresh_token_ttl_seconds: int = 30 * 24 * 3600
    secrets_encryption_key: SecretStr = SecretStr("")

    cors_origins: list[str] = ["http://localhost:3000"]
    # Public address of the web app, for links in messages sent outside it (Slack alerts).
    web_url: str = "http://localhost:3000"
    cookie_secure: bool = False

    # AI layer. "groq" (default, GROQ_API_KEY) or "anthropic" (ANTHROPIC_API_KEY or `ant auth login`);
    # "none" disables chat and uses template narratives; "fake" is for tests.
    # llm_model empty means the provider's default model.
    llm_provider: Literal["groq", "anthropic", "fake", "none"] = "groq"
    llm_model: str | None = None
    # Read from the environment or from .env (pydantic only loads declared fields from .env,
    # so the key must be declared here to reach the Groq client).
    groq_api_key: SecretStr | None = None
    # Optional second Groq key (another Groq project or organisation), chosen per agent below.
    groq_api_key_secondary: SecretStr | None = None
    # Your Groq plan's tokens-per-minute limit per model (free plan: 8000). Groq counts the reply
    # space requested against it, so replies are capped to fit. 0 = no cap (higher tiers).
    groq_tokens_per_minute: int = 0
    # Per-agent models (Groq only). Empty means llm_model / the provider default. Groq's free plans
    # limit tokens per minute per model, so giving agents different models also spreads the load.
    lead_model: str | None = None
    analyst_model: str | None = None
    designer_model: str | None = None
    narrative_model: str | None = None
    # Which Groq key each agent uses.
    lead_key: Literal["primary", "secondary"] = "primary"
    analyst_key: Literal["primary", "secondary"] = "primary"
    designer_key: Literal["primary", "secondary"] = "primary"
    narrative_key: Literal["primary", "secondary"] = "primary"
    # "team": a lead agent delegating to a data analyst and a chart designer (multi-agent);
    # "single": one agent with every tool (fewer model calls).
    # Fallbacks, tried in this order when the main provider fails (rate limit, refused account,
    # outage). Each is on when its key is set. Both speak the OpenAI Chat Completions API.
    # Each model setting can list several models, comma-separated, tried in order.
    # Gemini: a key from aistudio.google.com (free tier: no billing linked).
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-flash-latest,gemini-flash-lite-latest"
    # Cohere: a key from dashboard.cohere.com. Trial keys: 1,000 calls a month, 20 a minute,
    # and not allowed for production or commercial use.
    cohere_api_key: SecretStr | None = None
    cohere_model: str = "command-a-plus-05-2026"
    # OpenRouter: a key from openrouter.ai. Models ending in ":free" cost nothing (50 requests a day).
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "openai/gpt-oss-120b"
    chat_mode: Literal["team", "single"] = "team"
    chat_rate_limit_per_minute: int = 20
    chat_max_exchanges: int = 40

    max_upload_bytes: int = 100 * 1024 * 1024
    max_ingest_rows: int = 5_000_000

    # Data connectors (PostgreSQL, MongoDB, REST APIs). They connect only to public hosts over
    # HTTPS unless these allow otherwise: turn them on for local development, where the source is a
    # database in Docker on this machine. Never in a hosted deployment (SSRF).
    connector_allow_private_hosts: bool = False
    connector_allow_http: bool = False
    connector_timeout_seconds: float = 30.0
    connector_max_rows: int = 1_000_000
    connector_max_bytes: int = 100 * 1024 * 1024
    auth_rate_limit_per_minute: int = 10
    # Header holding the visitor's IP when a proxy in front of the API sets it and drops any copy
    # the visitor sent (Vercel: x-forwarded-for). Unset: the TCP peer, which is the proxy itself
    # behind one. Never set it where clients reach the API directly: they could fake their IP.
    client_ip_header: str | None = None
    # Requests per minute for each API key.
    api_key_rate_limit_per_minute: int = 120

    # Public demo: "Try the demo" gives each visitor a temporary workspace with sample data, signed
    # in as a throwaway account, with a small AI allowance. Both are deleted after demo_hours.
    demo_enabled: bool = True
    demo_hours: int = 24
    demo_ai_budget_usd: float = 0.10
    demo_max_active: int = 200  # live demo workspaces at once, across all visitors
    demo_per_ip_per_hour: int = 5

    # "Continue with Google" appears once both are set (a Web application OAuth client whose
    # redirect URI is WEB_URL + /api/v1/auth/google/callback).
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    # Outgoing email (invitations; later alerts and reports). Without SMTP_HOST nothing is sent
    # and admins copy invitation links by hand. Locally, `docker compose up mailpit` and set
    # SMTP_HOST=localhost, SMTP_PORT=1025, SMTP_SECURITY=none, then read mail at localhost:8025.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    mail_from: str = "CortexBI <no-reply@cortexbi.local>"
    invitation_ttl_days: int = 7

    # Monitoring. Each part is off until configured.
    # Sentry error reports from the API and worker (no personal data, cookies or auth headers).
    sentry_dsn: SecretStr | None = None
    sentry_traces_sample_rate: float = Field(0.0, ge=0.0, le=1.0)
    # OpenTelemetry traces (requests, SQL, outgoing HTTP) to an OTLP/HTTP collector, e.g.
    # http://localhost:4318 for a local Jaeger or Grafana Alloy.
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "cortexbi-api"
    # Prometheus metrics at /metrics, readable with "Authorization: Bearer <METRICS_TOKEN>".
    metrics_token: SecretStr | None = None
    # LangSmith traces of the AI agents: each answer, summary or column-role suggestion with its
    # model calls and tool calls. Off until a key is set. Only names, timings, tokens, cost and
    # errors are sent; LANGSMITH_LOG_CONTENT=true also sends prompts, questions, SQL and results,
    # which are customer data, so leave it off in production.
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "cortexbi"
    langsmith_endpoint: str | None = None  # EU accounts: https://eu.api.smith.langchain.com
    langsmith_log_content: bool = False

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _async_driver(cls, url: str) -> str:
        return async_url(url)

    @model_validator(mode="after")
    def _app_role_credentials(self) -> Settings:
        if self.db_app_password is not None:
            url = make_url(self.database_url).set(
                username=self.db_app_role, password=self.db_app_password.get_secret_value()
            )
            self.database_url = url.render_as_string(hide_password=False)
        return self

    @model_validator(mode="after")
    def _production_requires_real_secrets(self) -> Settings:
        if self.env == "production":
            if (
                self.jwt_secret.get_secret_value() == _DEV_SECRET
                or len(self.jwt_secret.get_secret_value()) < 32
            ):
                raise ValueError(
                    "JWT_SECRET must be set to a random value of at least 32 characters in production"
                )
            if not self.secrets_encryption_key.get_secret_value():
                raise ValueError("SECRETS_ENCRYPTION_KEY must be set in production")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production")
            if self.cron_secret is not None and len(self.cron_secret.get_secret_value()) < 16:
                raise ValueError("CRON_SECRET must be at least 16 random characters")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

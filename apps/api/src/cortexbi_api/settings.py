"""Typed, environment-driven configuration (12-factor). One instance per process."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET = "dev-only-insecure-secret-change-me-0123456789"  # noqa: S105 - rejected outside development


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: Literal["development", "test", "production"] = Field("development", alias="CORTEXBI_ENV")

    # The API connects as a non-superuser so Postgres row-level security applies.
    database_url: str = "postgresql+asyncpg://cortexbi_app:cortexbi_app@localhost:5433/cortexbi"
    migration_database_url: str = "postgresql+asyncpg://cortexbi:cortexbi@localhost:5433/cortexbi"
    db_app_role: str = "cortexbi_app"
    redis_url: str = "redis://localhost:6379/0"

    s3_endpoint_url: str | None = "http://localhost:8333"
    s3_access_key_id: str = "cortexbi"
    s3_secret_access_key: SecretStr = SecretStr("cortexbi-dev-secret")
    s3_bucket: str = "cortexbi-datasets"
    s3_region: str = "us-east-1"
    storage_backend: Literal["s3", "local"] = "s3"
    local_storage_path: str = ".storage"

    jwt_secret: SecretStr = SecretStr(_DEV_SECRET)
    jwt_issuer: str = "cortexbi"
    access_token_ttl_seconds: int = 15 * 60
    refresh_token_ttl_seconds: int = 30 * 24 * 3600
    secrets_encryption_key: SecretStr = SecretStr("")

    cors_origins: list[str] = ["http://localhost:3000"]
    cookie_secure: bool = False

    # AI layer. "groq" (default, GROQ_API_KEY) or "anthropic" (ANTHROPIC_API_KEY or `ant auth login`);
    # "none" disables chat and uses template narratives; "fake" is for tests.
    # llm_model empty means the provider's default model.
    llm_provider: Literal["groq", "anthropic", "fake", "none"] = "groq"
    llm_model: str | None = None
    # "team": a lead agent delegating to a data analyst and a chart designer (multi-agent);
    # "single": one agent with every tool (fewer model calls).
    chat_mode: Literal["team", "single"] = "team"
    chat_rate_limit_per_minute: int = 20
    chat_max_exchanges: int = 40

    max_upload_bytes: int = 100 * 1024 * 1024
    max_ingest_rows: int = 5_000_000
    auth_rate_limit_per_minute: int = 10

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
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

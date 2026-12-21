"""Request/response contracts (the OpenAPI schema the frontend client is generated from)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from cortexbi_core.analytics.models import SemanticModel

from .models import DatasetStatus, Role, RunStatus


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ----------------------------------------------------------------------------- auth


class RegisterIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    # Upper bound stops multi-megabyte passwords from being used to burn argon2 CPU.
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()


class UserOut(Schema):
    id: uuid.UUID
    email: str
    name: str
    created_at: datetime


class AuthOut(BaseModel):
    """Tokens are also set as httpOnly cookies; the body serves non-browser clients."""

    user: UserOut
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int


# ----------------------------------------------------------------------------- workspaces


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceOut(Schema):
    id: uuid.UUID
    name: str
    slug: str
    role: Role
    created_at: datetime


class MemberIn(BaseModel):
    email: EmailStr
    role: Role = Role.VIEWER


class RoleIn(BaseModel):
    role: Role


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: Role
    joined_at: datetime


class AuditOut(Schema):
    id: int
    action: str
    actor_id: uuid.UUID | None
    target_type: str | None
    target_id: str | None
    details: dict[str, Any]
    created_at: datetime


# ----------------------------------------------------------------------------- datasets


class DatasetVersionOut(Schema):
    id: uuid.UUID
    version: int
    status: DatasetStatus
    source_filename: str
    source_format: str
    size_bytes: int
    row_count: int | None
    column_count: int | None
    error: str | None
    created_at: datetime


class DatasetVersionDetail(DatasetVersionOut):
    profile: dict[str, Any] | None
    semantic_model: dict[str, Any] | None


class DatasetOut(Schema):
    id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime
    latest_version: DatasetVersionOut | None = None


class DatasetDetail(DatasetOut):
    latest_version: DatasetVersionDetail | None = None


class PreviewOut(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]


SemanticModelIn = SemanticModel


# ----------------------------------------------------------------------------- runs


class RunIn(BaseModel):
    dataset_id: uuid.UUID
    targets: dict[str, float] = Field(default_factory=dict, max_length=50)
    sensitivity: Literal["low", "medium", "high"] = "medium"


class RunOut(Schema):
    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    status: RunStatus
    params: dict[str, Any]
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunDetail(RunOut):
    result: dict[str, Any] | None

"""Request/response contracts (the OpenAPI schema the frontend client is generated from)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator, model_validator

from cortexbi_core.analytics.models import SemanticModel
from cortexbi_core.connectors import ConnectionConfig, SourceQuery

from .models import DatasetStatus, ReviewPolicy, Role, RunStatus


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ----------------------------------------------------------------------------- auth


class AuthProviders(BaseModel):
    """Ways to sign in besides email and password that this server offers."""

    google: bool


class RegisterIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    # Upper bound stops multi-megabyte passwords from being used to burn argon2 CPU.
    password: str = Field(min_length=10, max_length=128)
    # From an invitation link: join that workspace instead of getting an empty one of your own.
    invitation_token: str | None = Field(None, max_length=64)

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
    # Set for a demo visitor: the account and its workspace are deleted at this time.
    demo_expires_at: datetime | None = None


class AuthOut(BaseModel):
    """Tokens are also set as httpOnly cookies; the body serves non-browser clients."""

    user: UserOut
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int


# ----------------------------------------------------------------------------- workspaces


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    review_policy: ReviewPolicy | None = None
    # Send null to remove the limit; omit to leave it unchanged.
    ai_monthly_budget_usd: float | None = Field(default=None, ge=0, le=1_000_000)


class WorkspaceOut(Schema):
    id: uuid.UUID
    name: str
    slug: str
    role: Role
    review_policy: ReviewPolicy
    ai_monthly_budget_usd: float | None = None
    created_at: datetime
    # Set for a demo workspace: it's deleted, with everything in it, at this time.
    demo_expires_at: datetime | None = None


class DemoOut(BaseModel):
    workspace_id: uuid.UUID
    expires_at: datetime


class MemberIn(BaseModel):
    email: EmailStr
    role: Role = Role.VIEWER


class RoleIn(BaseModel):
    role: Role


class InvitationIn(BaseModel):
    email: EmailStr
    role: Role = Role.VIEWER

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()


ApiKeyRole = Literal["viewer", "editor"]


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    # Keys read (viewer) or read and change (editor); anything an admin does needs a person.
    role: ApiKeyRole = "viewer"
    # None = never expires.
    expires_in_days: Literal[30, 90, 365] | None = 90


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    role: ApiKeyRole
    created_by_name: str | None
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    expired: bool


class ApiKeyCreated(ApiKeyOut):
    key: str  # shown once, now; only its hash is kept


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    invited_by_name: str | None
    sent_at: datetime
    expires_at: datetime
    expired: bool
    # Only right after creating or resending: the link itself, for sharing it another way.
    link: str | None = None
    # Whether an email went out (false when the server has no SMTP settings).
    emailed: bool = False


class InvitationPreview(BaseModel):
    """What the invitation page shows to whoever holds the link."""

    workspace_name: str
    invited_by_name: str | None
    email: str
    role: Role
    expired: bool
    account_exists: bool


class AcceptedOut(BaseModel):
    workspace_id: uuid.UUID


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
    actor_name: str | None = None
    actor_email: str | None = None
    ip: str | None = None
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
    semantic_confirmed_at: datetime | None = None


ColumnRoleName = Literal["time", "metric", "dimension", "entity", "identifier", "ignore"]


class ColumnSuggestionOut(BaseModel):
    column: str
    role: ColumnRoleName
    kind: Literal["revenue", "cost", "profit", "volume", "other"]
    aggregation: Literal["sum", "mean"]
    label: str | None
    reason: str
    changed: bool


class SemanticSuggestionOut(BaseModel):
    """A proposal only: nothing is saved until the editor PUTs a semantic model."""

    semantic_model: dict[str, Any]
    columns: list[ColumnSuggestionOut]
    source: Literal["ai", "rules"]
    note: str | None
    cost_usd: float


class DatasetSource(BaseModel):
    """Where an imported dataset's data comes from; ``connection_id`` is null if that source was deleted."""

    connection_id: uuid.UUID | None
    connection_name: str | None
    kind: Literal["postgres", "mongodb", "rest"]
    query: SourceQuery
    description: str


class DatasetOut(Schema):
    id: uuid.UUID
    name: str
    description: str | None
    created_at: datetime
    latest_version: DatasetVersionOut | None = None
    # A version newer than latest_version that isn't ready: still being read, or failed. Meanwhile the
    # dataset keeps using latest_version, so a failed refresh never replaces good data.
    newer_version: DatasetVersionOut | None = None
    source: DatasetSource | None = None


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
    llm_usage: dict[str, Any]
    review_reason: str | None
    review_decision: str | None
    reviewed_at: datetime | None


class RunDetail(RunOut):
    result: dict[str, Any] | None
    review_feedback: str | None


class ReviewIn(BaseModel):
    decision: Literal["approve", "request_changes"]
    feedback: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _feedback_required(self) -> ReviewIn:
        if self.decision == "request_changes" and not (self.feedback or "").strip():
            raise ValueError("feedback is required when requesting changes")
        return self


# ----------------------------------------------------------------------------- chat


class ConversationIn(BaseModel):
    dataset_id: uuid.UUID
    title: str | None = Field(default=None, max_length=200)


class ConversationOut(Schema):
    id: uuid.UUID
    dataset_id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ChatMessageOut(Schema):
    id: int
    seq: int
    role: str
    content: str
    artifacts: dict[str, Any]
    usage: dict[str, Any]
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[ChatMessageOut]


# ----------------------------------------------------------------------------- AI usage


class UsageTotals(BaseModel):
    cost_usd: float
    calls: int
    input_tokens: int
    output_tokens: int
    answers: int
    analyses: int


class UsageDay(BaseModel):
    date: date
    chat_cost_usd: float
    analysis_cost_usd: float
    other_cost_usd: float = 0.0  # column-role suggestions and other AI work


class UsageBreakdown(BaseModel):
    """Totals for one model or one agent."""

    name: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: int


class AiUsageOut(BaseModel):
    days: int
    since: datetime
    totals: UsageTotals
    month_to_date_usd: float
    budget_usd: float | None
    budget_used_pct: float | None
    daily: list[UsageDay]
    by_model: list[UsageBreakdown]
    by_agent: list[UsageBreakdown]


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


# ----------------------------------------------------------------------------- dashboards

WidgetKind = Literal["chart", "table", "note"]
WidgetSize = Literal["half", "full"]


class DashboardIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class DashboardUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class PinSource(BaseModel):
    """A chart or query result from a saved chat answer."""

    message_id: int
    kind: Literal["chart", "query"]
    index: int = Field(ge=0)


class WidgetIn(BaseModel):
    """Pin something from a chat answer (``source``), or add a written note (``text``)."""

    source: PinSource | None = None
    text: str | None = Field(default=None, min_length=1, max_length=4000)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    size: WidgetSize = "half"

    @model_validator(mode="after")
    def _one_kind(self) -> WidgetIn:
        if (self.source is None) == (self.text is None):
            raise ValueError("Give either a source to pin or the text of a note")
        return self


class WidgetUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    size: WidgetSize | None = None
    text: str | None = Field(default=None, min_length=1, max_length=4000)


class LayoutIn(BaseModel):
    widget_ids: list[uuid.UUID] = Field(max_length=200)


class WidgetOut(Schema):
    id: uuid.UUID
    kind: WidgetKind
    title: str
    spec: dict[str, Any]
    size: WidgetSize
    position: int
    refreshed_at: datetime | None
    created_at: datetime


class DashboardOut(Schema):
    id: uuid.UUID
    name: str
    description: str | None
    widget_count: int = 0
    shared: bool = False
    created_at: datetime
    updated_at: datetime


class DashboardDetail(DashboardOut):
    widgets: list[WidgetOut]


class ShareOut(BaseModel):
    """The token appears only here, once; the server keeps just its hash."""

    token: str
    path: str


class RefreshOut(BaseModel):
    refreshed: int
    failed: list[str]


class SharedDashboardOut(BaseModel):
    name: str
    description: str | None
    workspace_name: str
    updated_at: datetime
    widgets: list[WidgetOut]


# ----------------------------------------------------------------------------- alerts

AlertSeverity = Literal["info", "warning", "critical"]
ScheduleFrequency = Literal["off", "daily", "weekly"]


class AlertOut(Schema):
    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_name: str = ""
    run_id: uuid.UUID | None
    kind: str
    severity: AlertSeverity
    title: str
    body: str
    metric: str | None
    details: dict[str, Any]
    read_at: datetime | None
    created_at: datetime


class AlertsOut(BaseModel):
    items: list[AlertOut]
    unread: int


class UnreadOut(BaseModel):
    unread: int
    critical: int


class ReadAllOut(BaseModel):
    marked: int


class ScheduleIn(BaseModel):
    frequency: ScheduleFrequency
    # Members to email each scheduled run's report to; None keeps the current list, [] clears it.
    report_recipients: list[EmailStr] | None = Field(default=None, max_length=20)

    @field_validator("report_recipients")
    @classmethod
    def _lower(cls, value: list[str] | None) -> list[str] | None:
        return _lower_all(value)


class ScheduleOut(BaseModel):
    frequency: ScheduleFrequency
    next_run_at: datetime | None
    last_run_at: datetime | None
    report_recipients: list[str] = Field(default_factory=list)


class ReportEmailIn(BaseModel):
    recipients: list[EmailStr] = Field(min_length=1, max_length=20)

    @field_validator("recipients")
    @classmethod
    def _lower(cls, value: list[str]) -> list[str]:
        return _lower_all(value) or []


class ReportEmailOut(BaseModel):
    queued: int


# ----------------------------------------------------------------------------- notifications

NotifySeverity = Literal["critical", "warning", "info"]
NotifyMode = Literal["instant", "digest"]


ChannelKind = Literal["slack", "email", "webhook"]


def _lower_all(values: list[str] | None) -> list[str] | None:
    return None if values is None else sorted({v.strip().lower() for v in values})


class ChannelIn(BaseModel):
    """Slack and webhook channels need ``webhook_url``; email channels need ``recipients``."""

    kind: ChannelKind = "slack"
    name: str = Field(min_length=1, max_length=80)
    webhook_url: SecretStr | None = None
    recipients: list[EmailStr] | None = Field(default=None, max_length=20)
    min_severity: NotifySeverity = "warning"
    mode: NotifyMode = "instant"

    @field_validator("recipients")
    @classmethod
    def _lower(cls, value: list[str] | None) -> list[str] | None:
        return _lower_all(value)


class ChannelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    webhook_url: SecretStr | None = None
    recipients: list[EmailStr] | None = Field(default=None, max_length=20)
    min_severity: NotifySeverity | None = None
    mode: NotifyMode | None = None
    enabled: bool | None = None

    @field_validator("recipients")
    @classmethod
    def _lower(cls, value: list[str] | None) -> list[str] | None:
        return _lower_all(value)


class ChannelOut(BaseModel):
    """Never carries the Slack or webhook URL: only ``secret_hint``, its last characters.

    ``signing_secret`` is filled in only when a webhook channel is created or its secret rotated.
    """

    id: uuid.UUID
    kind: ChannelKind
    name: str
    secret_hint: str
    host: str | None
    recipients: list[str]
    min_severity: NotifySeverity
    mode: NotifyMode
    enabled: bool
    last_delivered_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None
    created_at: datetime
    signing_secret: str | None = None


class ChannelOptions(BaseModel):
    """What this server can send: email needs SMTP settings."""

    email: bool


class ChannelTestOut(BaseModel):
    ok: bool
    error: str | None = None


# ----------------------------------------------------------------------------- data sources


class ConnectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    config: ConnectionConfig
    secret: SecretStr | None = Field(default=None, max_length=4000)  # password or API key


class ConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    config: ConnectionConfig | None = None
    secret: SecretStr | None = Field(default=None, max_length=4000)  # omitted keeps the saved one


class ConnectionCheckIn(BaseModel):
    """Settings to try before saving. Without ``secret``, the saved connection's is used."""

    config: ConnectionConfig
    secret: SecretStr | None = Field(default=None, max_length=4000)
    connection_id: uuid.UUID | None = None


class ConnectionOut(BaseModel):
    """Never carries the password or API key: only whether one is saved."""

    id: uuid.UUID
    kind: Literal["postgres", "mongodb", "rest"]
    name: str
    config: ConnectionConfig
    has_secret: bool
    last_checked_at: datetime | None
    last_error: str | None
    dataset_count: int
    created_at: datetime


class CheckOut(BaseModel):
    ok: bool
    message: str


class SourceListOut(BaseModel):
    items: list[str]


class SourcePreviewIn(BaseModel):
    query: SourceQuery


class SourcePreviewOut(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]


class ConnectedDatasetIn(BaseModel):
    connection_id: uuid.UUID
    query: SourceQuery
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)

"""ORM models.

Tenant tables (``TENANT_TABLES``) carry ``workspace_id`` and get row-level
security policies in the initial migration. Identity tables (users,
workspaces, memberships, tokens, audit log) are protected in the service layer.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, IdMixin, TimestampMixin, utcnow


class Role(StrEnum):
    VIEWER = "viewer"
    EDITOR = "editor"
    ADMIN = "admin"
    OWNER = "owner"

    @property
    def rank(self) -> int:
        return list(Role).index(self)

    def at_least(self, other: Role) -> bool:
        return self.rank >= other.rank


class ReviewPolicy(StrEnum):
    """When a run's AI narrative must be approved by a person before it is final."""

    AUTO = "auto"  # when the model, the grounding check or the data quality signals doubt
    ALWAYS = "always"
    NEVER = "never"


class DatasetStatus(StrEnum):
    PENDING = "pending"
    INGESTING = "ingesting"
    READY = "ready"
    FAILED = "failed"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

    @property
    def terminal(self) -> bool:
        return self in (RunStatus.SUCCEEDED, RunStatus.FAILED)


def _uuid_fk(target: str, *, nullable: bool = False, ondelete: str = "CASCADE") -> Mapped[Any]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), nullable=nullable, index=True
    )


# ----------------------------------------------------------------------------- identity


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # "!" + a marker for accounts that only sign in with Google: no password can ever match it.
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Google's stable account id ("sub"), once the person has signed in with Google.
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True)
    # Set for a public demo visitor's throwaway account: deleted, with its workspace, after this time.
    demo_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class RefreshToken(IdMixin, Base):
    """Opaque refresh tokens, stored hashed. Rotated on use; reuse revokes the family."""

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = _uuid_fk("users.id")
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Workspace(IdMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    review_policy: Mapped[ReviewPolicy] = mapped_column(
        String(16), default=ReviewPolicy.AUTO, server_default=ReviewPolicy.AUTO.value, nullable=False
    )
    # Monthly AI spend limit in USD (calendar month, UTC); None means no limit.
    ai_monthly_budget_usd: Mapped[float | None] = mapped_column(Float)
    # Set for a public demo workspace: deleted, with everything in it, after this time.
    demo_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class Membership(IdMixin, TimestampMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_memberships_workspace_user"),)

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    user_id: Mapped[uuid.UUID] = _uuid_fk("users.id")
    role: Mapped[Role] = mapped_column(String(16), nullable=False)


class Invitation(IdMixin, Base):
    """An emailed invitation to join a workspace, for people with or without an account.

    Not a tenant table: whoever opens the link isn't a member yet, so the token's hash is what
    finds the row (like share links and refresh tokens). The token itself is never stored.
    """

    __tablename__ = "invitations"
    __table_args__ = (UniqueConstraint("workspace_id", "email", name="uq_invitations_workspace_email"),)

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[Role] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invited_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ApiKey(IdMixin, Base):
    """A key for scripts and other tools. It acts for the person who created it, in one workspace,
    with at most their current role (and never more than editor).

    Not a tenant table: the key's hash finds the row before the workspace is known. Only the hash
    is stored; the key is shown once, when it's created.
    """

    __tablename__ = "api_keys"

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    created_by: Mapped[uuid.UUID] = _uuid_fk("users.id")
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)  # shown to tell keys apart
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    role: Mapped[Role] = mapped_column(String(16), nullable=False)  # viewer | editor
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_workspace_created", "workspace_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(40))
    target_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ----------------------------------------------------------------------------- tenant data


class Connection(IdMixin, TimestampMixin, Base):
    """A saved data source: its settings, plus the password or API key encrypted (see crypto.py).

    ``config`` is a ``cortexbi_core.connectors.ConnectionConfig`` and never holds the secret.
    """

    __tablename__ = "connections"

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # postgres | mongodb | rest
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    secret: Mapped[str | None] = mapped_column(Text)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")


class Dataset(IdMixin, TimestampMixin, Base):
    __tablename__ = "datasets"

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    # Set for datasets imported from a connection: "Refresh data" pulls this query again. If the
    # connection is deleted the data stays, but it can no longer be refreshed.
    connection_id: Mapped[uuid.UUID | None] = _uuid_fk("connections.id", nullable=True, ondelete="SET NULL")
    source_query: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class DatasetVersion(IdMixin, TimestampMixin, Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (UniqueConstraint("dataset_id", "version", name="uq_dataset_versions_dataset_version"),)

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    dataset_id: Mapped[uuid.UUID] = _uuid_fk("datasets.id")
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[DatasetStatus] = mapped_column(String(16), default=DatasetStatus.PENDING, nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False)
    source_key: Mapped[str] = mapped_column(String(512), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    parquet_key: Mapped[str | None] = mapped_column(String(512))
    row_count: Mapped[int | None] = mapped_column(BigInteger)
    column_count: Mapped[int | None] = mapped_column(Integer)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    semantic_model: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The rule-based guess made at ingest, kept so AI suggestions always start from it.
    semantic_guess: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Set when a person saves the column roles (or they were carried over from a confirmed version).
    semantic_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    semantic_confirmed_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    error: Mapped[str | None] = mapped_column(Text)


class AnalysisRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (Index("ix_analysis_runs_workspace_created", "workspace_id", "created_at"),)

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    dataset_id: Mapped[uuid.UUID] = _uuid_fk("datasets.id")
    dataset_version_id: Mapped[uuid.UUID] = _uuid_fk("dataset_versions.id")
    status: Mapped[RunStatus] = mapped_column(String(16), default=RunStatus.QUEUED, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    llm_usage: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    review_reason: Mapped[str | None] = mapped_column(Text)
    review_decision: Mapped[str | None] = mapped_column(String(24))
    review_feedback: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunEvent(Base):
    """Append-only progress log; ``seq`` doubles as the SSE event ID for replay."""

    __tablename__ = "run_events"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_run_events_run_seq"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    run_id: Mapped[uuid.UUID] = _uuid_fk("analysis_runs.id")
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Conversation(IdMixin, TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_workspace_updated", "workspace_id", "updated_at"),)

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    dataset_id: Mapped[uuid.UUID] = _uuid_fk("datasets.id")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")


class ChatMessage(Base):
    """One displayed message. Assistant rows also store the provider turns needed to replay history."""

    __tablename__ = "chat_messages"
    __table_args__ = (UniqueConstraint("conversation_id", "seq", name="uq_chat_messages_conversation_seq"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    conversation_id: Mapped[uuid.UUID] = _uuid_fk("conversations.id")
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    artifacts: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    turns: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Dashboard(IdMixin, TimestampMixin, Base):
    __tablename__ = "dashboards"
    __table_args__ = (Index("ix_dashboards_workspace_updated", "workspace_id", "updated_at"),)

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")


class DashboardWidget(IdMixin, TimestampMixin, Base):
    """A pinned chart, table or note. ``spec`` is a snapshot: it renders without re-running anything.

    ``source`` remembers where it came from (dataset, conversation, message), which is what
    refreshing a widget re-runs its SQL against.
    """

    __tablename__ = "dashboard_widgets"

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    dashboard_id: Mapped[uuid.UUID] = _uuid_fk("dashboards.id")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # chart | table | note
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    size: Mapped[str] = mapped_column(String(8), default="half", nullable=False)  # half | full
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DashboardShare(IdMixin, Base):
    """A public read-only link. Not a tenant table: a visitor's request has no workspace yet,
    so this row is what tells the API which workspace to scope the rest of the lookup to.
    Only the token's SHA-256 is stored; the token itself is shown once, when created."""

    __tablename__ = "dashboard_shares"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dashboards.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Alert(IdMixin, Base):
    """Something an analysis found that deserves attention. One per (dataset, fingerprint):
    the same finding on a re-run is not raised twice."""

    __tablename__ = "alerts"
    __table_args__ = (
        UniqueConstraint("dataset_id", "fingerprint", name="uq_alerts_dataset_fingerprint"),
        Index("ix_alerts_workspace_created", "workspace_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    dataset_id: Mapped[uuid.UUID] = _uuid_fk("datasets.id")
    run_id: Mapped[uuid.UUID | None] = _uuid_fk("analysis_runs.id", nullable=True, ondelete="SET NULL")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    metric: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(300), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AnalysisSchedule(Base):
    """Re-analyse a dataset on a timer. Not a tenant table: the scheduler finds due datasets
    across all workspaces, then scopes each run to its workspace like any other job."""

    __tablename__ = "analysis_schedules"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    frequency: Mapped[str] = mapped_column(String(8), nullable=False)  # daily | weekly
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    # Members' emails; each finished scheduled run emails them its report (as a PDF).
    report_recipients: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )


class AiCall(IdMixin, Base):
    """AI work outside chat answers and analysis runs (e.g. column-role suggestions), so it counts
    towards the workspace's usage report and monthly budget like everything else."""

    __tablename__ = "ai_calls"
    __table_args__ = (Index("ix_ai_calls_workspace_created", "workspace_id", "created_at"),)

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class NotificationChannel(IdMixin, Base):
    """Where a workspace's alerts are sent: Slack, email to members, or a signed webhook.

    ``secret`` is the encrypted Slack or webhook URL and ``signing_secret`` the encrypted key a
    webhook's requests are signed with (see crypto.py); email channels have neither, and keep their
    recipients in ``config``.
    """

    __tablename__ = "notification_channels"

    workspace_id: Mapped[uuid.UUID] = _uuid_fk("workspaces.id")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # slack | email | webhook
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    secret: Mapped[str | None] = mapped_column(Text)
    secret_hint: Mapped[str] = mapped_column(String(16), nullable=False)
    signing_secret: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    min_severity: Mapped[str] = mapped_column(String(8), nullable=False)  # critical | warning | info
    mode: Mapped[str] = mapped_column(String(8), nullable=False)  # instant | digest
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    digest_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = _uuid_fk("users.id", nullable=True, ondelete="SET NULL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


TENANT_TABLES = (
    "datasets",
    "dataset_versions",
    "analysis_runs",
    "run_events",
    "conversations",
    "chat_messages",
    "dashboards",
    "dashboard_widgets",
    "alerts",
    "notification_channels",
    "ai_calls",
    "connections",
)
# Tables that existed when RLS was first enabled (migration 0001); later migrations add their own.
TENANT_TABLES_0001 = TENANT_TABLES[:4]

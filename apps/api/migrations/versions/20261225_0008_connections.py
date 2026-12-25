"""Data connections (encrypted secrets) with RLS; datasets remember their source and query

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-25 18:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from cortexbi_api.settings import get_settings

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "connections",
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("secret", sa.Text(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_connections_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_connections_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connections")),
    )
    op.create_index(op.f("ix_connections_created_by"), "connections", ["created_by"], unique=False)
    op.create_index(op.f("ix_connections_workspace_id"), "connections", ["workspace_id"], unique=False)

    op.add_column("datasets", sa.Column("connection_id", sa.UUID(), nullable=True))
    op.add_column(
        "datasets", sa.Column("source_query", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.create_index(op.f("ix_datasets_connection_id"), "datasets", ["connection_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_datasets_connection_id_connections"),
        "datasets",
        "connections",
        ["connection_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- Hand-written: grants and row-level security. ---
    role = get_settings().db_app_role
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON connections TO "{role}"')
    op.execute("ALTER TABLE connections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE connections FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON connections
        USING (workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid)
        WITH CHECK (workspace_id = NULLIF(current_setting('app.workspace_id', true), '')::uuid)
        """
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_datasets_connection_id_connections"), "datasets", type_="foreignkey")
    op.drop_index(op.f("ix_datasets_connection_id"), table_name="datasets")
    op.drop_column("datasets", "source_query")
    op.drop_column("datasets", "connection_id")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON connections")
    op.drop_index(op.f("ix_connections_workspace_id"), table_name="connections")
    op.drop_index(op.f("ix_connections_created_by"), table_name="connections")
    op.drop_table("connections")

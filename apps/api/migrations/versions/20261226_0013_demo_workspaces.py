"""Public demo: expiry times on throwaway accounts and their workspaces

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-26 14:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("users", "workspaces"):
        op.add_column(table, sa.Column("demo_expires_at", sa.DateTime(timezone=True), nullable=True))
        op.create_index(op.f(f"ix_{table}_demo_expires_at"), table, ["demo_expires_at"])


def downgrade() -> None:
    for table in ("workspaces", "users"):
        op.drop_index(op.f(f"ix_{table}_demo_expires_at"), table_name=table)
        op.drop_column(table, "demo_expires_at")

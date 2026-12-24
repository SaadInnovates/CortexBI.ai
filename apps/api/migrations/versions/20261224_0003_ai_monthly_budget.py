"""Monthly AI budget per workspace

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("ai_monthly_budget_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("workspaces", "ai_monthly_budget_usd")

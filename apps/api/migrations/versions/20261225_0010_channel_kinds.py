"""Email and signed-webhook notification channels

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-25 23:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("notification_channels", "secret", existing_type=sa.Text(), nullable=True)
    op.add_column("notification_channels", sa.Column("signing_secret", sa.Text(), nullable=True))
    op.add_column(
        "notification_channels",
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
    )


def downgrade() -> None:
    op.execute("DELETE FROM notification_channels WHERE kind <> 'slack'")
    op.drop_column("notification_channels", "config")
    op.drop_column("notification_channels", "signing_secret")
    op.alter_column("notification_channels", "secret", existing_type=sa.Text(), nullable=False)

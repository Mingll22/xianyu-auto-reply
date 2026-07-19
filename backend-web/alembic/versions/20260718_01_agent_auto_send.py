"""add owner-scoped Agent auto-send switch"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260718_01"
down_revision = "20260717_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "xy_agent_user_settings",
        sa.Column("auto_send_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("xy_agent_user_settings", "auto_send_enabled")

"""track resumable conversation sync windows and batch metadata"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260722_02"
down_revision = "20260722_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "xy_conversation_sync_cursors",
        sa.Column("backfill_completed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "xy_conversation_sync_cursors",
        sa.Column("active_window_start_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_cursors",
        sa.Column("active_window_end_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("batch_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column(
            "sync_mode",
            sa.String(length=24),
            nullable=False,
            server_default="initial_backfill",
        ),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("window_start_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("window_end_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("truncated", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index(
        "ix_xy_conversation_sync_runs_batch_id",
        "xy_conversation_sync_runs",
        ["batch_id"],
    )
    # Older code persisted the last observed page cursor even after declaring a
    # run successful, but never used it for continuation. It is not a durable
    # resume point, so the new resumable protocol must start a verified backfill.
    op.execute("UPDATE xy_conversation_sync_cursors SET remote_cursor = NULL")


def downgrade() -> None:
    op.drop_index(
        "ix_xy_conversation_sync_runs_batch_id",
        table_name="xy_conversation_sync_runs",
    )
    op.drop_column("xy_conversation_sync_runs", "truncated")
    op.drop_column("xy_conversation_sync_runs", "page_count")
    op.drop_column("xy_conversation_sync_runs", "window_end_at")
    op.drop_column("xy_conversation_sync_runs", "window_start_at")
    op.drop_column("xy_conversation_sync_runs", "sync_mode")
    op.drop_column("xy_conversation_sync_runs", "batch_id")
    op.drop_column("xy_conversation_sync_cursors", "active_window_end_at")
    op.drop_column("xy_conversation_sync_cursors", "active_window_start_at")
    op.drop_column("xy_conversation_sync_cursors", "backfill_completed")

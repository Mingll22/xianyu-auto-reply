"""harden conversation sync operations and purge orphan account history"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260722_03"
down_revision = "20260722_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("retry_of_sync_run_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("requested_by", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("current_scope", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("current_conversation_id", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("processed_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "xy_conversation_sync_runs",
        sa.Column("total_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "ix_xy_conversation_sync_runs_retry_of_sync_run_id",
        "xy_conversation_sync_runs",
        ["retry_of_sync_run_id"],
    )
    op.create_index(
        "idx_csr_owner_queue",
        "xy_conversation_sync_runs",
        ["platform_user_id", "scope", "status", "started_at"],
    )

    # Canonical chat data belongs only to current owner/account identities. Old
    # aliases are not useful history: they duplicate current conversations and
    # would contaminate later style distillation. Clear dependent rows in FK-safe
    # order, then clear their sync cursors and task history.
    op.execute(
        """
        UPDATE xy_agent_conversations ac
        JOIN xy_canonical_conversations c
          ON c.id = ac.source_canonical_conversation_id
        LEFT JOIN xy_accounts a
          ON a.owner_id = c.platform_user_id AND a.account_id = c.account_id
        SET ac.source_canonical_conversation_id = NULL
        WHERE a.id IS NULL
        """
    )
    op.execute(
        """
        DELETE s FROM xy_conversation_summaries s
        JOIN xy_canonical_conversations c ON c.id = s.conversation_id
        LEFT JOIN xy_accounts a
          ON a.owner_id = c.platform_user_id AND a.account_id = c.account_id
        WHERE a.id IS NULL
        """
    )
    op.execute(
        """
        DELETE p FROM xy_conversation_message_provenance p
        LEFT JOIN xy_accounts a
          ON a.owner_id = p.platform_user_id AND a.account_id = p.account_id
        WHERE a.id IS NULL
        """
    )
    op.execute(
        """
        DELETE m FROM xy_canonical_conversation_messages m
        LEFT JOIN xy_accounts a
          ON a.owner_id = m.platform_user_id AND a.account_id = m.account_id
        WHERE a.id IS NULL
        """
    )
    op.execute(
        """
        DELETE c FROM xy_canonical_conversations c
        LEFT JOIN xy_accounts a
          ON a.owner_id = c.platform_user_id AND a.account_id = c.account_id
        WHERE a.id IS NULL
        """
    )
    op.execute(
        """
        DELETE c FROM xy_conversation_sync_cursors c
        LEFT JOIN xy_accounts a
          ON a.owner_id = c.platform_user_id AND a.account_id = c.account_id
        WHERE a.id IS NULL
        """
    )
    op.execute(
        """
        DELETE r FROM xy_conversation_sync_runs r
        LEFT JOIN xy_accounts a
          ON a.owner_id = r.platform_user_id AND a.account_id = r.account_id
        WHERE a.id IS NULL
        """
    )


def downgrade() -> None:
    # Purged orphan data is intentionally not recreated on downgrade.
    op.drop_index("idx_csr_owner_queue", table_name="xy_conversation_sync_runs")
    op.drop_index(
        "ix_xy_conversation_sync_runs_retry_of_sync_run_id",
        table_name="xy_conversation_sync_runs",
    )
    op.drop_column("xy_conversation_sync_runs", "total_count")
    op.drop_column("xy_conversation_sync_runs", "processed_count")
    op.drop_column("xy_conversation_sync_runs", "current_conversation_id")
    op.drop_column("xy_conversation_sync_runs", "current_scope")
    op.drop_column("xy_conversation_sync_runs", "heartbeat_at")
    op.drop_column("xy_conversation_sync_runs", "attempt")
    op.drop_column("xy_conversation_sync_runs", "requested_by")
    op.drop_column("xy_conversation_sync_runs", "retry_of_sync_run_id")

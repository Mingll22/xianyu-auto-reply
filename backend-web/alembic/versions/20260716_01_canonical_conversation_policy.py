"""add canonical conversation synchronization and reviewed reply policy tables

Revision ID: 20260716_01
Revises:
Create Date: 2026-07-16 21:10:00
"""
from __future__ import annotations

from alembic import op

from common.db.base_class import Base
import common.models  # noqa: F401

revision = "20260716_01"
down_revision = None
branch_labels = None
depends_on = None


TABLE_NAMES = (
    "xy_canonical_conversations",
    "xy_canonical_conversation_messages",
    "xy_conversation_sync_cursors",
    "xy_conversation_sync_runs",
    "xy_conversation_message_provenance",
    "xy_conversation_summaries",
    "xy_reply_policy_candidates",
    "xy_reviewed_reply_policies",
    "xy_agent_run_policy_selections",
    "xy_reply_policy_audit_events",
)


def upgrade() -> None:
    bind = op.get_bind()
    for name in TABLE_NAMES:
        Base.metadata.tables[name].create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for name in reversed(TABLE_NAMES):
        Base.metadata.tables[name].drop(bind=bind, checkfirst=True)

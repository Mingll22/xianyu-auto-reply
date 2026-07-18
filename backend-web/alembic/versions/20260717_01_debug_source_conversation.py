"""add safe conversation display metadata and debug source linkage

Revision ID: 20260717_01
Revises: 20260716_01
Create Date: 2026-07-17 10:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260717_01"
down_revision = "20260716_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "xy_canonical_conversations",
        sa.Column("counterparty_name", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "xy_canonical_conversations",
        sa.Column("item_id", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "xy_canonical_conversations",
        sa.Column("item_title", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "xy_canonical_conversations",
        sa.Column("last_message_preview", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "xy_agent_conversations",
        sa.Column("source_canonical_conversation_id", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        "idx_ac_source_canonical_conversation",
        "xy_agent_conversations",
        ["source_canonical_conversation_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_ac_source_canonical_conversation",
        "xy_agent_conversations",
        "xy_canonical_conversations",
        ["source_canonical_conversation_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_ac_source_canonical_conversation",
        "xy_agent_conversations",
        type_="foreignkey",
    )
    op.drop_index(
        "idx_ac_source_canonical_conversation",
        table_name="xy_agent_conversations",
    )
    op.drop_column("xy_agent_conversations", "source_canonical_conversation_id")
    op.drop_column("xy_canonical_conversations", "last_message_preview")
    op.drop_column("xy_canonical_conversations", "item_title")
    op.drop_column("xy_canonical_conversations", "item_id")
    op.drop_column("xy_canonical_conversations", "counterparty_name")

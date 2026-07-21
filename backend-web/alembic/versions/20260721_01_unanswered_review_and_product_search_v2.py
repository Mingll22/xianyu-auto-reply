"""add unanswered review queue and standardize eight search candidates"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260721_01"
down_revision = "20260718_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "xy_agent_unanswered_reviews",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("platform_user_id", sa.BigInteger(), nullable=False),
        sa.Column("agent_run_id", sa.BigInteger(), nullable=False),
        sa.Column("agent_conversation_id", sa.BigInteger(), nullable=False),
        sa.Column("canonical_conversation_id", sa.BigInteger(), nullable=True),
        sa.Column("run_source", sa.String(length=32), nullable=False),
        sa.Column("source_message_id", sa.String(length=160), nullable=False),
        sa.Column("buyer_message", sa.Text(), nullable=False),
        sa.Column("context_messages_json", sa.JSON(), nullable=False),
        sa.Column("product_evidence_json", sa.JSON(), nullable=False),
        sa.Column("context_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("failure_code", sa.String(length=120), nullable=False),
        sa.Column("failure_stage", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column("linked_candidate_id", sa.BigInteger(), nullable=True),
        sa.Column("resolution_note", sa.String(length=500), nullable=True),
        sa.Column("resolved_by", sa.BigInteger(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["canonical_conversation_id"], ["xy_canonical_conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["linked_candidate_id"], ["xy_reply_policy_candidates.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_run_id", name="uk_aur_agent_run"),
    )
    op.create_index(
        "idx_aur_owner_status_created",
        "xy_agent_unanswered_reviews",
        ["platform_user_id", "status", "created_at"],
    )
    op.alter_column(
        "xy_agent_user_settings",
        "max_grounded_products",
        existing_type=sa.Integer(),
        server_default="8",
        existing_nullable=False,
    )
    op.execute("UPDATE xy_agent_user_settings SET max_grounded_products = 8")
    # Learned policy content belongs to the retired response contract. The
    # product explicitly replaces it instead of dual-running it: keep the
    # canonical human conversations, but require every strategy to be mined
    # and reviewed again under the new seller-voice and pricing boundaries.
    op.execute("DELETE FROM xy_agent_run_policy_selections")
    op.execute("DELETE FROM xy_reviewed_reply_policies")
    op.execute("DELETE FROM xy_reply_policy_candidates")


def downgrade() -> None:
    op.alter_column(
        "xy_agent_user_settings",
        "max_grounded_products",
        existing_type=sa.Integer(),
        server_default="3",
        existing_nullable=False,
    )
    op.drop_index("idx_aur_owner_status_created", table_name="xy_agent_unanswered_reviews")
    op.drop_table("xy_agent_unanswered_reviews")

"""Canonical conversation, synchronization, provenance, and reviewed reply policies."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base


class CanonicalConversation(Base):
    __tablename__ = "xy_canonical_conversations"
    __table_args__ = (
        UniqueConstraint(
            "platform_user_id",
            "account_id",
            "platform_conversation_id",
            name="uk_canonical_conversation_remote",
        ),
        Index("idx_cc_owner_updated", "platform_user_id", "remote_updated_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_id: Mapped[str] = mapped_column(String(80), nullable=False)
    platform_conversation_id: Mapped[str] = mapped_column(String(160), nullable=False)
    counterparty_id: Mapped[str | None] = mapped_column(String(160))
    counterparty_name: Mapped[str | None] = mapped_column(String(160))
    item_id: Mapped[str | None] = mapped_column(String(160))
    item_title: Mapped[str | None] = mapped_column(String(500))
    last_message_preview: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    source_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="remote")
    fixture_namespace: Mapped[str | None] = mapped_column(String(128))
    needs_message_sync: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    remote_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CanonicalConversationMessage(Base):
    __tablename__ = "xy_canonical_conversation_messages"
    __table_args__ = (
        UniqueConstraint(
            "platform_user_id",
            "account_id",
            "platform_conversation_id",
            "remote_identity_key",
            name="uk_ccm_remote_identity",
        ),
        Index("idx_ccm_conversation_time", "conversation_id", "remote_created_at", "id"),
        Index("idx_ccm_owner_origin", "platform_user_id", "content_origin", "origin_confidence"),
        Index("idx_ccm_reconciliation", "platform_user_id", "reconciliation_status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_id: Mapped[str] = mapped_column(String(80), nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("xy_canonical_conversations.id", ondelete="RESTRICT"), nullable=False)
    platform_conversation_id: Mapped[str] = mapped_column(String(160), nullable=False)
    platform_message_id: Mapped[str | None] = mapped_column(String(200))
    remote_identity_key: Mapped[str] = mapped_column(String(200), nullable=False)
    sender_role: Mapped[str] = mapped_column(String(24), nullable=False)
    direction: Mapped[str] = mapped_column(String(24), nullable=False)
    sender_platform_id: Mapped[str | None] = mapped_column(String(160))
    message_type: Mapped[str] = mapped_column(String(32), nullable=False, default="text")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_normalized_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attachment_summary_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    content_origin: Mapped[str] = mapped_column(String(32), nullable=False)
    dispatch_origin: Mapped[str] = mapped_column(String(32), nullable=False)
    reply_type: Mapped[str] = mapped_column(String(32), nullable=False)
    origin_confidence: Mapped[str] = mapped_column(String(16), nullable=False)
    origin_evidence_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    reconciliation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unmatched")
    remote_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    remote_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    delivery_status: Mapped[str] = mapped_column(String(32), nullable=False, default="observed")
    is_recalled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    agent_run_id: Mapped[int | None] = mapped_column(BigInteger)
    agent_draft_id: Mapped[int | None] = mapped_column(BigInteger)
    send_attempt_id: Mapped[int | None] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ConversationSyncCursor(Base):
    __tablename__ = "xy_conversation_sync_cursors"
    __table_args__ = (
        UniqueConstraint(
            "platform_user_id", "account_id", "scope", "platform_conversation_id",
            name="uk_conversation_sync_cursor_scope",
        ),
        Index("idx_csc_owner_attempt", "platform_user_id", "last_attempt_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_id: Mapped[str] = mapped_column(String(80), nullable=False)
    scope: Mapped[str] = mapped_column(String(24), nullable=False)
    platform_conversation_id: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    remote_cursor: Mapped[str | None] = mapped_column(String(200))
    backfill_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active_window_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active_window_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    watermark_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error_code: Mapped[str | None] = mapped_column(String(120))
    cursor_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ConversationSyncRun(Base):
    __tablename__ = "xy_conversation_sync_runs"
    __table_args__ = (
        UniqueConstraint("sync_run_id", name="uk_conversation_sync_run_public_id"),
        Index("idx_csr_owner_started", "platform_user_id", "started_at"),
        Index("idx_csr_owner_queue", "platform_user_id", "scope", "status", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sync_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_id: Mapped[str] = mapped_column(String(80), nullable=False)
    scope: Mapped[str] = mapped_column(String(24), nullable=False)
    platform_conversation_id: Mapped[str | None] = mapped_column(String(160))
    batch_id: Mapped[str | None] = mapped_column(String(64), index=True)
    retry_of_sync_run_id: Mapped[str | None] = mapped_column(String(64), index=True)
    requested_by: Mapped[int | None] = mapped_column(BigInteger)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    trigger_source: Mapped[str] = mapped_column(String(24), nullable=False, default="manual")
    sync_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="initial_backfill")
    window_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    window_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_scope: Mapped[str | None] = mapped_column(String(32))
    current_conversation_id: Mapped[str | None] = mapped_column(String(160))
    processed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fetched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deduplicated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ambiguous_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_code: Mapped[str | None] = mapped_column(String(120))
    safe_event_counts_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConversationMessageProvenance(Base):
    __tablename__ = "xy_conversation_message_provenance"
    __table_args__ = (
        UniqueConstraint("event_id", name="uk_cmp_event_id"),
        Index("idx_cmp_owner_message", "platform_user_id", "canonical_message_id", "created_at"),
        Index("idx_cmp_external", "platform_user_id", "account_id", "platform_message_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_id: Mapped[str] = mapped_column(String(80), nullable=False)
    platform_conversation_id: Mapped[str] = mapped_column(String(160), nullable=False)
    canonical_message_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("xy_canonical_conversation_messages.id", ondelete="SET NULL"))
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    match_method: Mapped[str | None] = mapped_column(String(32))
    match_confidence: Mapped[str] = mapped_column(String(16), nullable=False)
    platform_message_id: Mapped[str | None] = mapped_column(String(200))
    client_message_id: Mapped[str | None] = mapped_column(String(200))
    correlation_id: Mapped[str | None] = mapped_column(String(200))
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    content_normalized_hash: Mapped[str | None] = mapped_column(String(64))
    agent_run_id: Mapped[int | None] = mapped_column(BigInteger)
    agent_draft_id: Mapped[int | None] = mapped_column(BigInteger)
    send_attempt_id: Mapped[int | None] = mapped_column(BigInteger)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    safe_evidence_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    corrected_by: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConversationSummary(Base):
    __tablename__ = "xy_conversation_summaries"
    __table_args__ = (
        UniqueConstraint("conversation_id", "summary_version", name="uk_conversation_summary_version"),
        Index("idx_cs_owner_conversation", "platform_user_id", "conversation_id", "generated_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("xy_canonical_conversations.id", ondelete="CASCADE"), nullable=False)
    summary_until_message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("xy_canonical_conversation_messages.id", ondelete="RESTRICT"), nullable=False)
    summary_until_remote_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    open_questions_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    mentioned_products_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    commitments_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    pending_actions_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    summary_version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReplyPolicyCandidate(Base):
    __tablename__ = "xy_reply_policy_candidates"
    __table_args__ = (
        UniqueConstraint("platform_user_id", "dedup_key", name="uk_rpc_owner_dedup"),
        Index("idx_rpc_owner_status", "platform_user_id", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    candidate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    intent: Mapped[str] = mapped_column(String(80), nullable=False)
    trigger_conditions_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    scope_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    proposed_rule: Mapped[str] = mapped_column(Text, nullable=False)
    response_guideline: Mapped[str] = mapped_column(Text, nullable=False)
    prohibited_behavior_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    required_tools_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    manual_review_conditions_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    source_message_ids_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    support_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    conflict_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    dedup_key: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_model: Mapped[str | None] = mapped_column(String(120))
    extraction_model_version: Mapped[str | None] = mapped_column(String(120))
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(500))
    merged_into_policy_key: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ReviewedReplyPolicy(Base):
    __tablename__ = "xy_reviewed_reply_policies"
    __table_args__ = (
        UniqueConstraint("platform_user_id", "policy_key", "version", name="uk_rrp_owner_key_version"),
        Index("idx_rrp_runtime", "platform_user_id", "status", "effective_from", "effective_until"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    policy_key: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    scope_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    conditions_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    instructions: Mapped[str] = mapped_column(Text, nullable=False)
    safety_constraints_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_candidate_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("xy_reply_policy_candidates.id", ondelete="SET NULL"))
    reviewed_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentRunPolicySelection(Base):
    __tablename__ = "xy_agent_run_policy_selections"
    __table_args__ = (
        UniqueConstraint("agent_run_id", "policy_id", name="uk_arps_run_policy"),
        Index("idx_arps_owner_run", "platform_user_id", "agent_run_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    policy_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("xy_reviewed_reply_policies.id", ondelete="RESTRICT"), nullable=False)
    policy_key: Mapped[str] = mapped_column(String(120), nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    selection_reason_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReplyPolicyAuditEvent(Base):
    __tablename__ = "xy_reply_policy_audit_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="uk_rpae_event_id"),
        Index("idx_rpae_owner_created", "platform_user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("xy_reply_policy_candidates.id", ondelete="SET NULL"))
    policy_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("xy_reviewed_reply_policies.id", ondelete="SET NULL"))
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger)
    safe_details_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentUnansweredReview(Base):
    """Owner-scoped queue for answers that failed or had to defer.

    Stores buyer-visible context and model-safe product evidence, never a full
    system prompt, reasoning content, credentials, raw provider responses or
    protected pricing fields.
    """

    __tablename__ = "xy_agent_unanswered_reviews"
    __table_args__ = (
        UniqueConstraint("agent_run_id", name="uk_aur_agent_run"),
        Index("idx_aur_owner_status_created", "platform_user_id", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    canonical_conversation_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("xy_canonical_conversations.id", ondelete="SET NULL"),
    )
    run_source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_message_id: Mapped[str] = mapped_column(String(160), nullable=False)
    buyer_message: Mapped[str] = mapped_column(Text, nullable=False)
    context_messages_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    product_evidence_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    context_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    failure_code: Mapped[str] = mapped_column(String(120), nullable=False)
    failure_stage: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")
    linked_candidate_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("xy_reply_policy_candidates.id", ondelete="SET NULL"),
    )
    resolution_note: Mapped[str | None] = mapped_column(String(500))
    resolved_by: Mapped[int | None] = mapped_column(BigInteger)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

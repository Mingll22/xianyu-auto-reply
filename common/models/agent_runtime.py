"""MVP Agent 会话、运行、工具调用和草稿持久化模型。"""
from __future__ import annotations

from datetime import datetime
from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from common.db.base_class import Base


class AgentConversation(Base):
    __tablename__ = "xy_agent_conversations"
    __table_args__ = (UniqueConstraint("conversation_key", name="uk_agent_conversation_key"), Index("idx_ac_cookie_chat_item", "cookie_id", "chat_id", "item_id"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_key: Mapped[str] = mapped_column(String(300), nullable=False)
    cookie_id: Mapped[str] = mapped_column(String(80), nullable=False)
    chat_id: Mapped[str] = mapped_column(String(128), nullable=False)
    buyer_id: Mapped[str | None] = mapped_column(String(80))
    item_id: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    fixture_namespace: Mapped[str | None] = mapped_column(String(128), index=True)
    platform_user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    source_canonical_conversation_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    history_watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AgentConversationMessage(Base):
    __tablename__ = "xy_agent_conversation_messages"
    __table_args__ = (UniqueConstraint("conversation_id", "source_message_id", name="uk_agent_conversation_source_message"), Index("idx_acm_conversation_created", "conversation_id", "created_at"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_message_id: Mapped[str] = mapped_column(String(160), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    message_type: Mapped[str] = mapped_column(String(32), nullable=False, default="text")
    agent_run_id: Mapped[int | None] = mapped_column(BigInteger)
    external_message_id: Mapped[str | None] = mapped_column(String(160))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reply_group_id: Mapped[str | None] = mapped_column(String(64), index=True)
    dedup_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentRun(Base):
    __tablename__ = "xy_agent_runs"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uk_agent_run_idempotency"), Index("idx_ar_conversation_created", "conversation_id", "created_at"), Index("idx_ar_status_created", "status", "created_at"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_message_id: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(400), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    run_source: Mapped[str] = mapped_column(String(32), nullable=False, default="message")
    platform_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    agent_settings_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    settings_version: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    credential_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    effective_prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    context_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    context_snapshot_json: Mapped[dict | None] = mapped_column(JSON)
    pricing_policy_version: Mapped[int | None] = mapped_column(BigInteger)
    pricing_source_version: Mapped[int | None] = mapped_column(BigInteger)
    sales_strategy_version: Mapped[int | None] = mapped_column(BigInteger)
    safety_policy_version: Mapped[int | None] = mapped_column(BigInteger)
    safety_policy_hash: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    credential_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    provider_call_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    tool_call_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cached_prompt_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    final_reply: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(120))
    error_message_summary: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    client_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    server_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    client_to_server_latency_ms: Mapped[int | None] = mapped_column(BigInteger)
    queue_duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    processing_duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    total_duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AgentToolCall(Base):
    __tablename__ = "xy_agent_tool_calls"
    __table_args__ = (UniqueConstraint("agent_run_id", "sequence_no", name="uk_agent_tool_sequence"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    agent_run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sequence_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    arguments_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    result_summary_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(120))
    latency_ms: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentExecutionEvent(Base):
    """Append-only, privacy-safe runtime trace.  Never stores prompts or raw IO."""
    __tablename__ = "xy_agent_execution_events"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="uk_agent_execution_event_sequence"),
        Index("idx_aee_run_sequence", "run_id", "sequence"),
        Index("idx_aee_platform_created", "platform_user_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    debug_session_id: Mapped[str | None] = mapped_column(String(128))
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    phase: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    safe_summary_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    config_snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    context_hash: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latency_ms: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentReplyDraft(Base):
    __tablename__ = "xy_agent_reply_drafts"
    __table_args__ = (
        UniqueConstraint("agent_run_id", name="uk_agent_draft_run"),
        UniqueConstraint("send_idempotency_key", name="uk_agent_draft_send_idempotency"),
        Index("idx_ard_conversation_status", "conversation_id", "status"),
        Index("idx_ard_run", "agent_run_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    agent_run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    edited_content: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    # Bumped on each edit.  It is part of the send idempotency family, so an
    # old confirmation can never send newly edited text.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    fixture_namespace: Mapped[str | None] = mapped_column(String(128), index=True)
    send_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quote_id: Mapped[str | None] = mapped_column(String(128))
    pricing_policy_version: Mapped[int | None] = mapped_column(Integer)
    pricing_snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    price_validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_applicable")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AgentApprovalAction(Base):
    __tablename__ = "xy_agent_approval_actions"
    __table_args__ = (Index("idx_aaa_draft_created", "draft_id", "created_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    draft_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    before_content: Mapped[str | None] = mapped_column(Text)
    after_content: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentDraftSendAttempt(Base):
    """Privacy-safe, durable record for exactly-one draft send operations."""
    __tablename__ = "xy_agent_draft_send_attempts"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uk_agent_send_attempt_idempotency"),
        Index("idx_ads_owner_draft", "platform_user_id", "draft_id", "created_at"),
        Index("idx_ads_draft_status", "draft_id", "status"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    draft_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    draft_version: Mapped[int] = mapped_column(Integer, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    adapter_type: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="created")
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    final_text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    quote_id: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latency_ms: Mapped[int | None] = mapped_column(BigInteger)
    safe_error_code: Mapped[str | None] = mapped_column(String(120))
    result_certainty: Mapped[str | None] = mapped_column(String(32))
    external_message_id: Mapped[str | None] = mapped_column(String(160))
    fixture_namespace: Mapped[str | None] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AgentFixtureNamespace(Base):
    """Server-side ownership anchor for development/test-only fixture data."""
    __tablename__ = "xy_agent_fixture_namespaces"
    __table_args__ = (
        UniqueConstraint("platform_user_id", "namespace", name="uk_agent_fixture_owner_namespace"),
        Index("idx_agent_fixture_owner_created", "platform_user_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    mock_next_result: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

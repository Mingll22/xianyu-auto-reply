"""Versioned owner-scoped Agent policy and reply-group persistence."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base


class AgentSafetyPolicy(Base):
    __tablename__ = "xy_agent_safety_policies"
    __table_args__ = (UniqueConstraint("platform_user_id", name="uk_agent_safety_policy_owner"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    registry_version: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    rules_json: Mapped[list[dict]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AgentReplyGroup(Base):
    __tablename__ = "xy_agent_reply_groups"
    __table_args__ = (
        UniqueConstraint("reply_group_id", name="uk_agent_reply_group_public_id"),
        UniqueConstraint("platform_user_id", "source_run_id", name="uk_agent_reply_group_owner_run"),
        Index("idx_agent_reply_group_conversation", "platform_user_id", "conversation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    reply_group_id: Mapped[str] = mapped_column(String(64), nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    assistant_message_id: Mapped[int | None] = mapped_column(BigInteger)
    canonical_text: Mapped[str] = mapped_column(Text, nullable=False)
    segments_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False)
    delimiter_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

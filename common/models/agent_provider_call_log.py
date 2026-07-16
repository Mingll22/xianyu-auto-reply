"""DeepSeek Provider 调用审计模型。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base


class AgentProviderCallLog(Base):
    """每次真实 Provider 请求一条记录；不存请求或响应正文。"""

    __tablename__ = "xy_agent_provider_call_logs"
    __table_args__ = (
        Index("idx_apcl_started_request", "started_at", "request_type"),
        Index("idx_apcl_success_started", "success", "started_at"),
        Index("idx_apcl_credential_started", "credential_version", "started_at"),
        Index("idx_apcl_run", "agent_run_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    agent_run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, comment="后续 Agent Run 关联")
    platform_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    phase: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    provider_config_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    credential_version: Mapped[int] = mapped_column(Integer, nullable=False)
    credential_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    credential_name_snapshot: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provider_preset: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    request_type: Mapped[str] = mapped_column(String(32), nullable=False, default="agent_completion")
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    finish_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cached_prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cache_miss_prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

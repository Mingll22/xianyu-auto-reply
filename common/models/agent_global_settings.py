"""全局 DeepSeek Agent 配置模型。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base


class AgentGlobalSettings(Base):
    """本地 MVP 的全局单例 Agent 配置，服务层固定使用 id=1。"""

    __tablename__ = "xy_agent_global_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1, comment="固定单例ID")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否启用Agent")
    provider_preset: Mapped[str] = mapped_column(String(64), nullable=False, default="deepseek_official")
    base_url: Mapped[str] = mapped_column(String(512), nullable=False, default="https://api.deepseek.com")
    api_key: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="仅管理员可读")
    credential_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active_credential_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    default_model: Mapped[str] = mapped_column(String(120), nullable=False, default="deepseek-v4-flash")
    thinking_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reply_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    # 触发策略独立于回复模式：所有 Agent 回复都必须经过人工确认。
    trigger_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    max_tool_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    request_timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    allowed_tools_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return (
            "AgentGlobalSettings("
            f"id={self.id!r}, enabled={self.enabled!r}, provider_preset={self.provider_preset!r}, "
            "api_key=<redacted>)"
        )

"""平台用户作用域的 Agent 运行配置。"""
from __future__ import annotations
from datetime import datetime
from sqlalchemy import BigInteger, Boolean, DateTime, Float, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from common.db.base_class import Base


class AgentUserSettings(Base):
    __tablename__ = "xy_agent_user_settings"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    trigger_mode: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    auto_send_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), default="deepseek_official", nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), default="https://api.deepseek.com", nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="deepseek-v4-flash", nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.7, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=1024, nullable=False)
    business_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    prompt_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    product_intelligence_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    product_intelligence_base_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    product_timeout_seconds: Mapped[int] = mapped_column(Integer, default=8, nullable=False)
    product_retry_policy: Mapped[str] = mapped_column(String(32), default="transient_once", nullable=False)
    max_grounded_products: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    product_last_test_status: Mapped[str | None] = mapped_column(String(32))
    product_last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    product_last_test_latency_ms: Mapped[int | None] = mapped_column(Integer)
    product_last_test_error_code: Mapped[str | None] = mapped_column(String(120))
    max_tool_rounds: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    request_timeout_seconds: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    allowed_tools_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    active_credential_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Product Intelligence v1 is retained for read-only compatibility.  New
    # product tools resolve only this explicit, user-owned source selection.
    active_product_source_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    settings_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

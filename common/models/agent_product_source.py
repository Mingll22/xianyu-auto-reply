"""User-scoped, declarative Product Source configuration.

Secrets never live in this model: ``credential_reference`` is an opaque server
side handle and only the HTTP adapter resolves it at request time.
"""
from __future__ import annotations

from datetime import datetime
from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from common.db.base_class import Base


class AgentProductSource(Base):
    __tablename__ = "xy_agent_product_sources"
    __table_args__ = (
        Index("idx_aps_platform_enabled", "platform_user_id", "enabled"),
        Index("idx_aps_platform_created", "platform_user_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="http_product_v1")
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    categories_endpoint: Mapped[str] = mapped_column(String(256), nullable=False, default="/api/categories/tree")
    search_endpoint: Mapped[str] = mapped_column(String(256), nullable=False, default="/api/products")
    detail_endpoint: Mapped[str] = mapped_column(String(256), nullable=False, default="/api/products/{product_id}")
    parameter_mapping_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    response_mapping_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    protected_price_mapping_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    authentication_type: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    credential_reference: Mapped[str | None] = mapped_column(String(160))
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    last_test_status: Mapped[str | None] = mapped_column(String(32))
    last_test_error_code: Mapped[str | None] = mapped_column(String(120))
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

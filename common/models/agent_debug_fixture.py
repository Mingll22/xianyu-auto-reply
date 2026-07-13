"""Development/test-only product fixture ownership and restoration state."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base


class AgentDebugFixture(Base):
    __tablename__ = "xy_agent_debug_fixtures"
    __table_args__ = (
        UniqueConstraint("platform_user_id", "namespace", name="uk_agent_debug_fixture_owner_namespace"),
        Index("idx_agent_debug_fixture_source", "product_source_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    namespace: Mapped[str] = mapped_column(String(96), nullable=False)
    product_source_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_active_product_source_id: Mapped[int | None] = mapped_column(BigInteger)
    previous_allowed_tools_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

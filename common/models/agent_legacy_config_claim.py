"""Audit record for an explicit one-time legacy Agent configuration claim."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base


class AgentLegacyConfigClaim(Base):
    __tablename__ = "xy_agent_legacy_config_claims"
    __table_args__ = (
        Index("uk_alcc_global_settings", "legacy_global_settings_id", unique=True),
        Index("uk_alcc_credential", "credential_id", unique=True),
        Index("uk_alcc_target_user", "platform_user_id", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    legacy_global_settings_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    credential_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    settings_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    settings_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

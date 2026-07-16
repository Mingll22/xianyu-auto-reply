"""User-scoped pricing policy and quote persistence."""
from __future__ import annotations

from datetime import datetime
from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from common.db.base_class import Base


class PricingPolicySettings(Base):
    __tablename__ = "pricing_policy_settings"
    __table_args__ = (UniqueConstraint("platform_user_id", name="uk_pricing_policy_user"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    pricing_basis_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="legacy_gross_margin_v1")
    selected_cost_fields_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    cost_aggregation_rule: Mapped[str] = mapped_column(String(32), nullable=False, default="max_positive")
    cost_mapping_name: Mapped[str | None] = mapped_column(String(120))
    minimum_profit_rate_bps: Mapped[int | None] = mapped_column(Integer)
    target_profit_rate_min_bps: Mapped[int | None] = mapped_column(Integer)
    target_profit_rate_max_bps: Mapped[int | None] = mapped_column(Integer)
    shipping_cost_fen: Mapped[int | None] = mapped_column(BigInteger)
    shipping_included: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    min_gross_margin_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    min_absolute_profit_fen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    initial_target_margin_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    counter_target_margin_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    final_target_margin_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    initial_markup_bps: Mapped[int | None] = mapped_column(Integer)
    counter_markup_bps: Mapped[int | None] = mapped_column(Integer)
    final_markup_bps: Mapped[int | None] = mapped_column(Integer)
    max_auto_negotiation_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    below_floor_action: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_review")
    invalid_price_action: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_review")
    shipping_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="unconfirmed")
    shipping_bearer: Mapped[str] = mapped_column(String(32), nullable=False, default="unconfirmed")
    fixed_shipping_fen: Mapped[int | None] = mapped_column(BigInteger)
    dispatch_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="unconfirmed")
    after_sales_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_confirmation")
    return_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="manual_confirmation")
    quote_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=900)
    price_freshness_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=86400)
    max_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PricingProductOverride(Base):
    __tablename__ = "pricing_product_overrides"
    __table_args__ = (UniqueConstraint("platform_user_id", "product_id", name="uk_pricing_override_product"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    product_id: Mapped[str] = mapped_column(String(80), nullable=False)
    min_gross_margin_bps: Mapped[int | None] = mapped_column(Integer)
    min_absolute_profit_fen: Mapped[int | None] = mapped_column(BigInteger)
    initial_target_margin_bps: Mapped[int | None] = mapped_column(Integer)
    counter_target_margin_bps: Mapped[int | None] = mapped_column(Integer)
    final_target_margin_bps: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actor: Mapped[int | None] = mapped_column(BigInteger)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PricingQuoteDecision(Base):
    __tablename__ = "pricing_quote_decisions"
    __table_args__ = (
        Index("idx_pricing_quote_owner_created", "platform_user_id", "created_at"),
        Index("idx_pricing_quote_scope", "platform_user_id", "conversation_id", "product_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    quote_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[int | None] = mapped_column(BigInteger)
    debug_session_id: Mapped[str | None] = mapped_column(String(128))
    run_id: Mapped[int | None] = mapped_column(BigInteger)
    product_id: Mapped[str] = mapped_column(String(80), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    negotiation_stage: Mapped[str] = mapped_column(String(16), nullable=False)
    buyer_offer_fen: Mapped[int | None] = mapped_column(BigInteger)
    approved_price_fen: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    decision: Mapped[str] = mapped_column(String(24), nullable=False)
    public_reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    policy_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    product_source_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_source_version: Mapped[int] = mapped_column(Integer, nullable=False)
    product_price_freshness_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    quote_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    private_cost_fen: Mapped[int | None] = mapped_column(BigInteger)
    private_hard_floor_fen: Mapped[int | None] = mapped_column(BigInteger)
    private_target_fen: Mapped[int | None] = mapped_column(BigInteger)
    private_snapshot_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

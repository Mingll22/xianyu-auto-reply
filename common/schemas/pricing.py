from __future__ import annotations

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class PricingPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    currency: str = Field(default="CNY", pattern="^CNY$")
    cost_mapping_name: Literal["cost_price"] | None = None
    minimum_profit_rate_bps: int | None = Field(default=None, ge=0, lt=10000)
    target_profit_rate_min_bps: int | None = Field(default=None, ge=0, lt=10000)
    target_profit_rate_max_bps: int | None = Field(default=None, ge=0, lt=10000)
    shipping_cost_fen: int | None = Field(default=None, ge=0)
    shipping_included: bool = False
    min_absolute_profit_fen: int = Field(ge=0)
    initial_target_margin_bps: int = Field(ge=0, lt=10000)
    counter_target_margin_bps: int = Field(ge=0, lt=10000)
    final_target_margin_bps: int = Field(ge=0, lt=10000)
    quote_ttl_seconds: int = Field(ge=1, le=86400)
    price_freshness_seconds: int = Field(ge=1, le=31536000)
    max_quantity: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def ordering(self):
        required = (
            self.cost_mapping_name,
            self.minimum_profit_rate_bps,
            self.target_profit_rate_min_bps,
            self.target_profit_rate_max_bps,
            self.shipping_cost_fen,
        )
        if self.enabled and any(value is None or value == "" for value in required):
            raise ValueError("pricing_policy_incomplete")
        if self.minimum_profit_rate_bps is None:
            return self
        if self.target_profit_rate_min_bps is None or self.target_profit_rate_max_bps is None:
            raise ValueError("pricing_policy_invalid")
        if not (
            self.target_profit_rate_max_bps >= self.initial_target_margin_bps
            >= self.counter_target_margin_bps >= self.final_target_margin_bps
            >= self.target_profit_rate_min_bps >= self.minimum_profit_rate_bps
        ):
            raise ValueError("pricing_policy_invalid")
        return self


class PricingPolicyResponse(PricingPolicyInput):
    id: int
    platform_user_id: int
    version: int
    created_at: datetime
    updated_at: datetime

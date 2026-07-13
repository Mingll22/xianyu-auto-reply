from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator


class PricingPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    currency: str = Field(default="CNY", pattern="^CNY$")
    min_gross_margin_bps: int = Field(ge=0, lt=10000)
    min_absolute_profit_fen: int = Field(ge=0)
    initial_target_margin_bps: int = Field(ge=0, lt=10000)
    counter_target_margin_bps: int = Field(ge=0, lt=10000)
    final_target_margin_bps: int = Field(ge=0, lt=10000)
    quote_ttl_seconds: int = Field(ge=1, le=86400)
    price_freshness_seconds: int = Field(ge=1, le=31536000)
    max_quantity: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def ordering(self):
        if not (self.initial_target_margin_bps >= self.counter_target_margin_bps >= self.final_target_margin_bps >= self.min_gross_margin_bps):
            raise ValueError("pricing_policy_invalid")
        return self


class PricingPolicyResponse(PricingPolicyInput):
    id: int
    platform_user_id: int
    version: int
    created_at: datetime
    updated_at: datetime

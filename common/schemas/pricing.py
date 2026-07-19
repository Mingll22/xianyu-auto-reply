from __future__ import annotations

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from common.agent.policies import validate_public_fulfillment_policy


class PricingPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    currency: str = Field(default="CNY", pattern="^CNY$")
    pricing_basis_mode: Literal["legacy_gross_margin_v1", "cost_markup_v1"] = "legacy_gross_margin_v1"
    selected_cost_fields_json: list[Literal["recprice", "costprice", "dprecprice", "preprice"]] = Field(default_factory=list, max_length=4)
    cost_aggregation_rule: Literal["max_positive"] = "max_positive"
    cost_mapping_name: Literal["cost_price", "protected_cost_candidates_v1"] | None = None
    minimum_profit_rate_bps: int | None = Field(default=None, ge=0, lt=10000)
    target_profit_rate_min_bps: int | None = Field(default=None, ge=0, lt=10000)
    target_profit_rate_max_bps: int | None = Field(default=None, ge=0, lt=10000)
    shipping_cost_fen: int | None = Field(default=None, ge=0)
    shipping_included: bool = False
    min_absolute_profit_fen: int = Field(ge=0)
    initial_target_margin_bps: int = Field(ge=0, lt=10000)
    counter_target_margin_bps: int = Field(ge=0, lt=10000)
    final_target_margin_bps: int = Field(ge=0, lt=10000)
    initial_markup_bps: int | None = Field(default=None, ge=0, lt=10000)
    counter_markup_bps: int | None = Field(default=None, ge=0, lt=10000)
    final_markup_bps: int | None = Field(default=None, ge=0, lt=10000)
    max_auto_negotiation_rounds: int = Field(default=2, ge=0, le=10)
    below_floor_action: Literal["reject", "manual_review"] = "manual_review"
    invalid_price_action: Literal["manual_review"] = "manual_review"
    shipping_policy: Literal["unconfirmed", "free_shipping", "buyer_paid", "seller_paid"] = "unconfirmed"
    shipping_bearer: Literal["unconfirmed", "buyer", "seller"] = "unconfirmed"
    fixed_shipping_fen: int | None = Field(default=None, ge=0)
    dispatch_policy: Literal["unconfirmed", "same_day", "within_24h", "within_48h", "within_72h"] = "unconfirmed"
    after_sales_policy: Literal["manual_confirmation", "standard_support", "seven_day_support", "warranty_support"] = "manual_confirmation"
    return_policy: Literal["manual_confirmation", "seven_day_no_reason", "quality_issue_only", "not_supported"] = "manual_confirmation"
    quote_ttl_seconds: int = Field(ge=1, le=86400)
    price_freshness_seconds: int = Field(ge=1, le=31536000)
    max_quantity: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def ordering(self):
        validate_public_fulfillment_policy(self)
        if self.pricing_basis_mode != "cost_markup_v1":
            if self.enabled:
                raise ValueError("legacy_pricing_requires_explicit_upgrade")
            return self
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
        if self.target_profit_rate_min_bps is None or self.target_profit_rate_max_bps is None or any(value is None for value in (self.initial_markup_bps, self.counter_markup_bps, self.final_markup_bps)):
            raise ValueError("pricing_policy_invalid")
        if not (
            self.target_profit_rate_max_bps >= self.initial_markup_bps
            >= self.counter_markup_bps >= self.target_profit_rate_min_bps
            >= self.final_markup_bps >= self.minimum_profit_rate_bps
        ):
            raise ValueError("pricing_policy_invalid")
        if len(set(self.selected_cost_fields_json)) != len(self.selected_cost_fields_json):
            raise ValueError("pricing_policy_invalid")
        return self


class PricingPolicyResponse(PricingPolicyInput):
    id: int
    platform_user_id: int
    version: int
    created_at: datetime
    updated_at: datetime

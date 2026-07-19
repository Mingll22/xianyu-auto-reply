from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SafetyPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[dict[str, Any]] = Field(min_length=1, max_length=32)


class SafetyPolicyResponse(BaseModel):
    platform_user_id: int
    version: int
    registry_version: str
    policy_hash: str
    rules: list[dict[str, Any]]
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SafetyRuleObservationStats(BaseModel):
    total_count: int
    success_count: int
    failed_count: int
    success_rate: float | None = None
    # Compatibility names retained for existing clients.
    evaluated_count: int
    pass_count: int
    violation_count: int
    skipped_count: int
    pass_rate: float | None = None


class SafetyRuleObservationSummary(BaseModel):
    rule_code: str
    stats: SafetyRuleObservationStats


class SafetyPolicyObservabilityResponse(BaseModel):
    rules: list[SafetyRuleObservationSummary]


class SafetyRuleObservationItem(BaseModel):
    event_id: int
    run_id: int
    run_source: str
    debug_session_id: str | None = None
    model: str
    safety_policy_version: int | None = None
    attempt: int | None = None
    status: str
    consultation: str | None = None
    candidate_answer: str | None = None
    failure_fragment: str | None = None
    check_object: str | None = None
    failure_reason: str | None = None
    validation_code: str | None = None
    error_code: str | None = None
    created_at: datetime


class SafetyRuleObservabilityResponse(BaseModel):
    rule_code: str
    stats: SafetyRuleObservationStats
    page: int
    page_size: int
    total: int
    items: list[SafetyRuleObservationItem]


class PromptCompositionResponse(BaseModel):
    platform_prompt_version: str
    platform_prompt: str
    safety_registry_version: str
    safety_policy_version: int
    safety_policy_hash: str
    dynamic_safety_prompt: str
    dynamic_rules: list[dict[str, Any]]
    business_prompt: str
    business_prompt_version: int
    sales_policy_version: int
    sales_policy_hash: str
    dynamic_sales_prompt: str
    public_sales_policy: dict[str, Any]
    effective_prompt: str
    effective_prompt_hash: str
    settings_version: int
    duplicate_markers: list[dict[str, str]]
    duplicate_warnings: list[dict[str, str]]

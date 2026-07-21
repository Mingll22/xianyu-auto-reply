from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SafetyPolicyOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_code: str
    enabled: bool | None = None
    severity: Literal["error", "warning"] | None = None
    value: int | None = None
    min_value: int | None = None
    max_value: int | None = None
    owner_keywords: list[str] | None = Field(default=None, max_length=32)


class SafetyPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int | None = Field(default=None, ge=0)
    overrides: list[SafetyPolicyOverride] | None = Field(default=None, max_length=32)
    # Compatibility-only input for clients from agent-safety-v3. New clients
    # send bounded overrides and never submit system-owned registry semantics.
    rules: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=32)


class SafetyPolicyResponse(BaseModel):
    platform_user_id: int
    version: int
    registry_version: str
    policy_hash: str
    rules: list[dict[str, Any]]
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SafetyPolicySimulationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    buyer_message: str = Field(min_length=1, max_length=2000)
    candidate_answer: str = Field(min_length=1, max_length=4000)
    confirmed_user_messages: list[Annotated[str, Field(min_length=1, max_length=2000)]] = Field(default_factory=list, max_length=20)
    source_run_id: int | None = Field(default=None, ge=1)


class SafetyPolicySimulationResponse(BaseModel):
    status: Literal["PASS", "WARN", "FAIL"]
    normalized_answer: str
    source_run_id: int | None = None
    checks: list[dict[str, Any]]
    correction_prompt: str | None = None


class SafetyRuleObservationStats(BaseModel):
    total_count: int
    success_count: int
    failed_count: int
    warning_count: int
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

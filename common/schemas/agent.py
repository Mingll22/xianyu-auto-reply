"""全局 Agent 配置与可观测性 API 契约。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


DEFAULT_ALLOWED_TOOLS = [
    "product.list_categories",
    "product.search_products",
    "product.get_product_detail",
    "pricing.propose_quote",
]
ALLOWED_TOOL_NAMES = set(DEFAULT_ALLOWED_TOOLS)


class AgentSettingsUpdate(BaseModel):
    enabled: bool | None = None
    auto_send_enabled: bool | None = None
    provider_preset: Literal["deepseek_official"] | None = None
    base_url: str | None = Field(default=None, max_length=512)
    default_model: str | None = Field(default=None, min_length=1, max_length=120)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=16384)
    thinking_enabled: bool | None = None
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    system_prompt: str | None = Field(default=None, max_length=20000)
    # 保留旧字段兼容历史配置；发送只由 auto_send_enabled 决定。
    reply_mode: Literal["draft", "auto"] | None = None
    trigger_mode: Literal["manual", "incoming_draft"] | None = None
    max_tool_rounds: int | None = Field(default=None, ge=0, le=10)
    request_timeout_seconds: int | None = Field(default=None, ge=5, le=120)
    allowed_tools: list[str] | None = Field(default=None, max_length=len(DEFAULT_ALLOWED_TOOLS))
    product_intelligence_enabled: bool | None = None
    product_intelligence_base_url: str | None = Field(default=None, max_length=512)
    product_timeout_seconds: int | None = Field(default=None, ge=1, le=120)
    product_retry_policy: str | None = Field(default=None, max_length=32)
    max_grounded_products: int | None = Field(default=None, ge=1, le=8)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        normalized = value.strip().rstrip("/")
        if not normalized.startswith(("https://", "http://")):
            raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
        return normalized

    @field_validator("allowed_tools")
    @classmethod
    def validate_allowed_tools(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return value
        normalized = list(dict.fromkeys(tool.strip() for tool in value if tool.strip()))
        unknown = set(normalized) - ALLOWED_TOOL_NAMES
        if unknown:
            raise ValueError(f"不支持的工具: {', '.join(sorted(unknown))}")
        return normalized


class AgentSettingsAdminResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    settings_version: int
    prompt_version: int
    enabled: bool
    auto_send_enabled: bool
    provider_preset: str
    base_url: str
    active_credential_id: int | None
    active_product_source_id: int | None
    default_model: str
    temperature: float
    max_tokens: int
    thinking_enabled: bool
    reasoning_effort: str | None
    system_prompt: str
    reply_mode: str
    trigger_mode: str
    max_tool_rounds: int
    request_timeout_seconds: int
    allowed_tools: list[str]
    product_intelligence_enabled: bool
    product_intelligence_base_url: str
    product_timeout_seconds: int
    product_retry_policy: str
    max_grounded_products: int
    product_last_test_status: str | None
    product_last_test_at: datetime | None
    product_last_test_latency_ms: int | None
    product_last_test_error_code: str | None
    updated_by: int | None
    created_at: datetime
    updated_at: datetime


class AgentRuntimeStatusResponse(BaseModel):
    enabled: bool
    auto_send_enabled: bool
    configured: bool
    available: bool
    health_status: Literal["unconfigured", "unknown", "healthy", "degraded", "unavailable", "disabled"]
    default_model: str
    trigger_mode: Literal["manual", "incoming_draft"]


class HealthCheckSummary(BaseModel):
    service_type: str
    status: str
    checked_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    error_message_summary: str | None = None
    credential_version: int | None = None


class AgentHealthOverviewResponse(BaseModel):
    deepseek: HealthCheckSummary
    product_intelligence: HealthCheckSummary


class MetricsBucket(BaseModel):
    start_at: datetime
    end_at: datetime | None = None
    provider_calls: int = 0
    provider_success_count: int = 0
    provider_failed_count: int = 0
    provider_success_rate: float | None = None
    agent_runs: int = 0
    agent_success_count: int = 0
    agent_failed_count: int = 0
    agent_success_rate: float | None = None
    tool_calls: int = 0
    tool_success_count: int = 0
    tool_failed_count: int = 0
    tool_success_rate: float | None = None
    tool_result_count: int = 0
    tool_name_summary: dict[str, int] = Field(default_factory=dict)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_prompt_tokens: int = 0
    cache_rate: float | None = None
    total_tokens: int = 0
    average_latency_ms: float | None = None
    provider_average_latency_ms: float | None = None
    tool_average_latency_ms: float | None = None
    agent_average_latency_ms: float | None = None
    agent_p95_latency_ms: float | None = None
    provider_p95_latency_ms: float | None = None
    tool_p95_latency_ms: float | None = None
    agent_last_completed_at: datetime | None = None
    provider_last_completed_at: datetime | None = None
    tool_last_completed_at: datetime | None = None
    last_completed_at: datetime | None = None


class AgentObservabilityMetricsResponse(MetricsBucket):
    range: Literal["24h", "7d", "30d"]
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    buckets: list[MetricsBucket]
    health: AgentHealthOverviewResponse


class AgentProviderFailureResponse(BaseModel):
    id: int
    started_at: datetime
    model: str
    error_type: str | None
    http_status: int | None
    latency_ms: int | None
    request_type: str
    credential_version: int


class AgentRunLogResponse(BaseModel):
    id: int
    conversation_id: int
    source_message_id: str
    status: str
    run_source: str
    debug_session_id: str | None = None
    model: str
    credential_version: int
    provider_call_count: int
    tool_call_count: int
    prompt_tokens: int
    completion_tokens: int
    cached_prompt_tokens: int = 0
    total_tokens: int
    error_code: str | None
    error_message_summary: str | None
    started_at: datetime | None
    finished_at: datetime | None
    client_submitted_at: datetime | None = None
    server_received_at: datetime | None = None
    processing_started_at: datetime | None = None
    completed_at: datetime | None = None
    client_to_server_latency_ms: int | None = None
    queue_duration_ms: int | None = None
    processing_duration_ms: int | None = None
    total_duration_ms: int | None = None
    created_at: datetime


class AgentProviderCallLogResponse(BaseModel):
    id: int
    agent_run_id: int | None
    credential_id: int | None
    credential_name_snapshot: str | None
    conversation_id: int | None = None
    debug_session_id: str | None = None
    provider_preset: str
    model: str
    request_type: str
    phase: str | None = None
    attempt: int
    success: bool
    http_status: int | None
    finish_reason: str | None = None
    error_type: str | None
    error_code: str | None
    latency_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_prompt_tokens: int | None = None
    total_tokens: int | None
    tool_call_count: int
    credential_version: int
    started_at: datetime
    finished_at: datetime


class AgentToolCallLogResponse(BaseModel):
    id: int
    agent_run_id: int
    conversation_id: int | None = None
    debug_session_id: str | None = None
    sequence_no: int
    attempt: int = 1
    tool_name: str
    tool_group: str | None = None
    success: bool
    error_code: str | None
    latency_ms: int | None
    result_count: int | None = None
    created_at: datetime


class AgentRunLogPageResponse(BaseModel):
    page: int
    page_size: int
    total: int
    items: list[AgentRunLogResponse]


class AgentProviderCallLogPageResponse(BaseModel):
    page: int
    page_size: int
    total: int
    items: list[AgentProviderCallLogResponse]


class AgentToolCallLogPageResponse(BaseModel):
    page: int
    page_size: int
    total: int
    items: list[AgentToolCallLogResponse]

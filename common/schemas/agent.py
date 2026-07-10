"""全局 Agent 配置与可观测性 API 契约。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


DEFAULT_ALLOWED_TOOLS = [
    "search_products",
    "get_product_detail",
    "list_product_categories",
    "search_products_by_category",
]
ALLOWED_TOOL_NAMES = set(DEFAULT_ALLOWED_TOOLS)


class AgentSettingsUpdate(BaseModel):
    enabled: bool | None = None
    provider_preset: Literal["deepseek_official"] | None = None
    base_url: str | None = Field(default=None, max_length=512)
    api_key: str | None = Field(default=None, repr=False, max_length=4096)
    default_model: str | None = Field(default=None, min_length=1, max_length=120)
    thinking_enabled: bool | None = None
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    system_prompt: str | None = Field(default=None, max_length=20000)
    reply_mode: Literal["draft", "auto"] | None = None
    max_tool_rounds: int | None = Field(default=None, ge=0, le=10)
    request_timeout_seconds: int | None = Field(default=None, ge=5, le=120)
    allowed_tools: list[str] | None = Field(default=None, max_length=len(DEFAULT_ALLOWED_TOOLS))

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        normalized = value.strip().rstrip("/")
        if not normalized.startswith(("https://", "http://")):
            raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
        return normalized

    @field_validator("api_key")
    @classmethod
    def normalize_api_key(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return value.replace("\r", "").replace("\n", "").strip()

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
    enabled: bool
    provider_preset: str
    base_url: str
    api_key: str = Field(repr=False)
    credential_version: int
    default_model: str
    thinking_enabled: bool
    reasoning_effort: str | None
    system_prompt: str
    reply_mode: str
    max_tool_rounds: int
    request_timeout_seconds: int
    allowed_tools: list[str]
    updated_by: int | None
    created_at: datetime
    updated_at: datetime


class AgentRuntimeStatusResponse(BaseModel):
    enabled: bool
    configured: bool
    available: bool
    health_status: Literal["unconfigured", "unknown", "healthy", "degraded", "unavailable", "disabled"]
    default_model: str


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
    provider_calls: int = 0
    provider_success_count: int = 0
    provider_failed_count: int = 0
    provider_success_rate: float | None = None
    agent_runs: int = 0
    agent_success_count: int = 0
    agent_failed_count: int = 0
    agent_success_rate: float | None = None
    tool_calls: int = 0
    tool_success_rate: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    average_latency_ms: float | None = None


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
    model: str
    credential_version: int
    provider_call_count: int
    tool_call_count: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    error_code: str | None
    error_message_summary: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class AgentProviderCallLogResponse(BaseModel):
    id: int
    agent_run_id: int | None
    model: str
    request_type: str
    success: bool
    http_status: int | None
    error_type: str | None
    error_code: str | None
    latency_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    tool_call_count: int
    credential_version: int
    started_at: datetime


class AgentToolCallLogResponse(BaseModel):
    id: int
    agent_run_id: int
    sequence_no: int
    tool_name: str
    success: bool
    error_code: str | None
    latency_ms: int | None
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

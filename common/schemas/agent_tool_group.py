"""Secret-free API contracts for managed Agent tool groups."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AgentToolDefinitionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    group_id: int
    stable_tool_name: str
    display_name: str
    description: str
    tool_kind: str
    read_only: bool
    method: str
    path_template: str
    parameter_mapping_json: dict
    response_mapping_json: dict
    safe_output_schema_json: dict
    input_schema_json: dict = Field(default_factory=dict)
    output_schema_json: dict = Field(default_factory=dict)
    model_visible_fields: list[str] = Field(default_factory=list)
    debug_visible_fields: list[str] = Field(default_factory=list)
    timeout_seconds: int
    enabled: bool
    version: int
    last_test_status: str | None
    last_tested_at: datetime | None


class AgentToolGroupResponse(BaseModel):
    id: int
    name: str
    group_type: str
    provider_source_id: int | None
    enabled: bool
    active: bool
    version: int
    runtime_mode: str
    safety_class: str
    allow_all: bool
    tool_overrides: dict[str, bool]
    tools: list[AgentToolDefinitionResponse]


class AgentToolPermissionUpdate(BaseModel):
    allow_all: bool = False
    tool_overrides: dict[str, bool] = Field(default_factory=dict)


class AgentToolDefinitionUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=1000)
    read_only: bool = True
    method: str = "GET"
    path_template: str = Field(min_length=1, max_length=256)
    parameter_mapping_json: dict = Field(default_factory=dict)
    response_mapping_json: dict = Field(default_factory=dict)
    safe_output_schema_json: dict = Field(default_factory=dict)
    timeout_seconds: int = Field(default=8, ge=1, le=30)
    enabled: bool = True

    @field_validator("method")
    @classmethod
    def get_only(cls, value: str) -> str:
        if value.upper() != "GET":
            raise ValueError("managed_tool_method_not_allowed")
        return "GET"

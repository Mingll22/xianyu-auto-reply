"""Secret-free API contracts for managed Agent tool groups."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    debug_input_schema_json: dict = Field(default_factory=dict)
    output_schema_json: dict = Field(default_factory=dict)
    model_visible_fields: list[str] = Field(default_factory=list)
    debug_visible_fields: list[str] = Field(default_factory=list)
    field_mapping_json: dict = Field(default_factory=dict)
    imported_from: str | None = None
    timeout_seconds: int
    enabled: bool
    version: int
    last_test_status: str | None
    last_tested_at: datetime | None


class AgentToolDebugRequest(BaseModel):
    """Owner-scoped arguments for a read-only managed tool probe."""

    model_config = ConfigDict(extra="forbid")
    arguments: dict[str, object] = Field(default_factory=dict)


class AgentToolFieldUpdate(BaseModel):
    """Only descriptions and allow-mapping flags are editable in the tree."""

    model_config = ConfigDict(extra="forbid")
    input_schema_json: dict = Field(default_factory=dict)
    output_schema_json: dict = Field(default_factory=dict)
    field_mapping_json: dict = Field(default_factory=dict)


class OpenAPIImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=8, max_length=512)
    mode: Literal["new", "append"] = "new"
    source_id: int | None = None
    selected_operation_ids: list[str] = Field(default_factory=list, max_length=100)
    capability_operation_ids: dict[Literal["categories", "search", "detail"], str] = Field(default_factory=dict)
    document: dict

    @model_validator(mode="after")
    def exactly_one_operation_per_product_capability(self) -> "OpenAPIImportRequest":
        expected = {"categories", "search", "detail"}
        if set(self.capability_operation_ids) != expected:
            raise ValueError("openapi_product_capabilities_required")
        capabilities = list(self.capability_operation_ids.values())
        if len(set(capabilities)) != len(capabilities) or any(not value.strip() for value in capabilities):
            raise ValueError("openapi_product_capabilities_must_be_unique")
        selected = self.selected_operation_ids or capabilities
        if any(not value.strip() for value in selected) or len(set(selected)) != len(selected):
            raise ValueError("openapi_selected_operations_must_be_unique")
        if not set(capabilities).issubset(selected):
            raise ValueError("openapi_product_capabilities_must_be_selected")
        self.selected_operation_ids = selected
        return self


class OpenAPIOperationPreview(BaseModel):
    operation_id: str
    display_name: str
    description: str
    method: str
    path_template: str
    input_schema_json: dict
    output_schema_json: dict


class OpenAPIImportPreviewResponse(BaseModel):
    operations: list[OpenAPIOperationPreview]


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

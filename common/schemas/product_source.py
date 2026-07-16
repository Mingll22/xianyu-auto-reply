"""Public, secret-free API schema for managed Product Sources."""
from __future__ import annotations
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from common.services.product_source_router import AUTH_TYPES, validate_endpoint_path, validate_source_mapping, validate_protected_price_mapping


class ProductSourceInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_type: Literal["http_product_v1"] = "http_product_v1"
    base_url: str = Field(min_length=8, max_length=512)
    enabled: bool = False
    categories_endpoint: str = "/api/categories/tree"
    search_endpoint: str = "/api/products"
    detail_endpoint: str = "/api/products/{product_id}"
    parameter_mapping_json: dict = Field(default_factory=dict)
    response_mapping_json: dict = Field(default_factory=dict)
    protected_price_mapping_json: dict = Field(default_factory=dict)
    authentication_type: Literal["none", "bearer_token_reference", "api_key_header_reference"] = "none"
    credential_reference: str | None = Field(default=None, max_length=160)
    timeout_seconds: int = Field(default=8, ge=1, le=30)

    @field_validator("base_url")
    @classmethod
    def url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not normalized.startswith(("http://", "https://")):
            raise ValueError("source_mapping_invalid")
        return normalized

    @field_validator("detail_endpoint")
    @classmethod
    def detail_path(cls, value: str) -> str:
        return validate_endpoint_path(value, needs_product_id=True)

    @field_validator("categories_endpoint", "search_endpoint")
    @classmethod
    def path(cls, value: str) -> str:
        return validate_endpoint_path(value)

    def model_post_init(self, __context) -> None:
        validate_source_mapping(self.parameter_mapping_json, self.response_mapping_json)
        validate_protected_price_mapping(self.protected_price_mapping_json)


class ProductSourceUpdate(ProductSourceInput):
    pass


class ProductSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    source_type: str
    base_url: str
    enabled: bool
    active: bool = False
    version: int
    categories_endpoint: str
    search_endpoint: str
    detail_endpoint: str
    parameter_mapping_json: dict
    response_mapping_json: dict
    protected_price_mapping_json: dict
    authentication_type: str
    credential_configured: bool
    timeout_seconds: int
    last_test_status: str | None
    last_test_error_code: str | None
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProductSourceTestRequest(BaseModel):
    capability: Literal["connection", "categories", "search", "detail", "protected_price"] = "connection"
    query: str = Field(default="fixture", max_length=100)
    product_id: str = Field(default="fixture-racket-1", max_length=64)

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

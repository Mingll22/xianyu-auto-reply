"""Owner-scoped managed Agent tool groups and permissions.

Definitions are declarative metadata for server-approved tool kinds.  They do
not contain executable code or secret header values.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from common.db.base_class import Base


class AgentToolGroup(Base):
    __tablename__ = "xy_agent_tool_groups"
    __table_args__ = (
        UniqueConstraint("platform_user_id", "group_type", "provider_source_id", name="uk_agent_tool_group_source"),
        Index("idx_atg_owner_active", "platform_user_id", "active", "enabled"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    group_type: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_source_id: Mapped[int | None] = mapped_column(BigInteger)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    auth_reference: Mapped[str | None] = mapped_column(String(160))
    runtime_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="managed_http")
    safety_class: Mapped[str] = mapped_column(String(32), nullable=False, default="read_only")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AgentToolDefinition(Base):
    __tablename__ = "xy_agent_tool_definitions"
    __table_args__ = (
        UniqueConstraint("group_id", "stable_tool_name", name="uk_agent_tool_definition_name"),
        Index("idx_atd_group_enabled", "group_id", "enabled"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stable_tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    tool_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    read_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    method: Mapped[str] = mapped_column(String(8), nullable=False, default="GET")
    path_template: Mapped[str] = mapped_column(String(256), nullable=False)
    parameter_mapping_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    response_mapping_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    safe_output_schema_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    input_schema_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    output_schema_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    field_mapping_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    imported_from: Mapped[str | None] = mapped_column(String(32))
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_test_status: Mapped[str | None] = mapped_column(String(32))
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AgentToolPermission(Base):
    __tablename__ = "xy_agent_tool_permissions"
    __table_args__ = (
        UniqueConstraint("platform_user_id", "group_id", name="uk_agent_tool_permission_owner_group"),
        Index("idx_atp_group_owner", "group_id", "platform_user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    group_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    allow_all: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tool_overrides_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

"""Managed, owner-scoped tool-group synchronization and authorization."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.agent.product_tools import ProductToolRegistry
from common.models import AgentProductSource, AgentToolDefinition, AgentToolGroup, AgentToolPermission, AgentUserSettings
from common.services.product_source_router import validate_endpoint_path, validate_source_mapping


APPROVED_TOOL_KINDS = frozenset({"product_http_get_v1", "openapi_http_get_v1"})
PRODUCT_TOOL_META = {
    "product.list_categories": ("读取商品分类", "categories", "category_tree"),
    "product.search_products": ("搜索商品", "search", "product_search"),
    "product.get_product_detail": ("读取商品详情", "detail", "product_detail"),
}


class ManagedToolGroupError(ValueError):
    pass


async def ensure_product_source_tool_group(
    session: AsyncSession,
    *,
    source: AgentProductSource,
    setting: AgentUserSettings | None = None,
) -> AgentToolGroup:
    """Idempotently mirror one existing Product Source into managed metadata."""
    parameter_mappings, response_mappings = validate_source_mapping(
        source.parameter_mapping_json, source.response_mapping_json,
    )
    endpoints = {
        "categories": validate_endpoint_path(source.categories_endpoint),
        "search": validate_endpoint_path(source.search_endpoint),
        "detail": validate_endpoint_path(source.detail_endpoint, needs_product_id=True),
    }
    group = (await session.execute(select(AgentToolGroup).where(
        AgentToolGroup.platform_user_id == source.platform_user_id,
        AgentToolGroup.group_type == "product_source_v1",
        AgentToolGroup.provider_source_id == source.id,
    ))).scalar_one_or_none()
    # Every enabled owner-scoped source participates in Runtime. The legacy
    # active source remains only a preferred ordering hint for old clients.
    active = bool(source.enabled)
    if group is None:
        group = AgentToolGroup(
            platform_user_id=source.platform_user_id,
            name=source.name,
            group_type="product_source_v1",
            provider_source_id=source.id,
            enabled=source.enabled,
            active=active,
            version=source.version,
            auth_reference=source.credential_reference,
            runtime_mode="managed_http",
            safety_class="read_only",
        )
        session.add(group)
        await session.flush()
    else:
        group.name = source.name
        group.enabled = source.enabled
        group.active = active
        group.version = source.version
        group.auth_reference = source.credential_reference
        group.runtime_mode = "managed_http"
        group.safety_class = "read_only"

    registry = ProductToolRegistry.default()
    existing = {
        row.stable_tool_name: row
        for row in (await session.execute(select(AgentToolDefinition).where(
            AgentToolDefinition.group_id == group.id,
        ))).scalars()
    }
    for stable_name, (display_name, capability, schema_name) in PRODUCT_TOOL_META.items():
        registry_definition = registry.definition(stable_name)
        if registry_definition is None:
            raise ManagedToolGroupError("approved_tool_definition_missing")
        row = existing.get(stable_name)
        values: dict[str, Any] = {
            "display_name": display_name,
            "description": registry_definition.description,
            "tool_kind": "product_http_get_v1",
            "read_only": True,
            "method": "GET",
            "path_template": endpoints[capability],
            "parameter_mapping_json": parameter_mappings[capability],
            "response_mapping_json": response_mappings[capability],
            "safe_output_schema_json": {"schema": schema_name, "version": "v1"},
            "timeout_seconds": source.timeout_seconds,
            "enabled": source.enabled,
            "version": source.version,
        }
        if row is None:
            session.add(AgentToolDefinition(group_id=group.id, stable_tool_name=stable_name, **values))
        else:
            for key, value in values.items():
                setattr(row, key, value)

    for row in existing.values():
        if row.tool_kind != "openapi_http_get_v1":
            continue
        row.read_only = True
        row.method = "GET"
        row.timeout_seconds = source.timeout_seconds
        row.enabled = source.enabled
        row.version = source.version

    permission = (await session.execute(select(AgentToolPermission).where(
        AgentToolPermission.platform_user_id == source.platform_user_id,
        AgentToolPermission.group_id == group.id,
    ))).scalar_one_or_none()
    if permission is None:
        configured = set(setting.allowed_tools_json or []) if setting else set()
        product_names = set(PRODUCT_TOOL_META)
        permission = AgentToolPermission(
            platform_user_id=source.platform_user_id,
            group_id=group.id,
            allow_all=product_names.issubset(configured),
            tool_overrides_json={name: name in configured for name in sorted(product_names)},
            version=1,
        )
        session.add(permission)
    await session.flush()
    return group


async def sync_owner_product_tool_groups(session: AsyncSession, platform_user_id: int) -> list[AgentToolGroup]:
    setting = (await session.execute(select(AgentUserSettings).where(
        AgentUserSettings.platform_user_id == platform_user_id,
    ))).scalar_one_or_none()
    sources = list((await session.execute(select(AgentProductSource).where(
        AgentProductSource.platform_user_id == platform_user_id,
    ))).scalars())
    groups = [await ensure_product_source_tool_group(session, source=source, setting=setting) for source in sources]
    active_source_ids = {source.id for source in sources}
    stale_groups = list((await session.execute(select(AgentToolGroup).where(
        AgentToolGroup.platform_user_id == platform_user_id,
        AgentToolGroup.group_type == "product_source_v1",
    ))).scalars())
    for group in stale_groups:
        if group.provider_source_id not in active_source_ids:
            group.enabled = False
            group.active = False
    return groups


async def resolve_managed_tool_names(session: AsyncSession, platform_user_id: int) -> set[str] | None:
    """Return approved active permissions, or ``None`` for pre-migration fallback."""
    groups = list((await session.execute(select(AgentToolGroup).where(
        AgentToolGroup.platform_user_id == platform_user_id,
        AgentToolGroup.active.is_(True),
        AgentToolGroup.enabled.is_(True),
    ).order_by(AgentToolGroup.id.asc()))).scalars())
    if not groups:
        return None
    allowed: set[str] = set()
    for group in groups:
        permission = (await session.execute(select(AgentToolPermission).where(
            AgentToolPermission.platform_user_id == platform_user_id,
            AgentToolPermission.group_id == group.id,
        ))).scalar_one_or_none()
        if permission is None:
            continue
        definitions = list((await session.execute(select(AgentToolDefinition).where(
            AgentToolDefinition.group_id == group.id,
            AgentToolDefinition.enabled.is_(True),
        ))).scalars())
        overrides = permission.tool_overrides_json if isinstance(permission.tool_overrides_json, dict) else {}
        for definition in definitions:
            if definition.tool_kind not in APPROVED_TOOL_KINDS or not definition.read_only or definition.method != "GET":
                continue
            enabled = bool(permission.allow_all)
            if definition.stable_tool_name in overrides:
                enabled = bool(overrides[definition.stable_tool_name])
            if enabled:
                allowed.add(definition.stable_tool_name)
    return allowed

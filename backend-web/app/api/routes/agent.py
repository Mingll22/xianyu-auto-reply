"""管理员全局 Agent 配置与可观测性 API。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
import json
import os
import time
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models import AgentGlobalSettings, AgentLegacyConfigClaim, AgentProviderCallLog, AgentProviderCredential, AgentProductSource, AgentReplyDraft, AgentRun, AgentToolCall, AgentUserSettings, AgentExecutionEvent, AgentToolDefinition, AgentToolGroup, AgentToolPermission, User
from common.schemas.agent_credentials import CredentialCreate, CredentialDetail, CredentialListItem, CredentialUpdate
from common.schemas.product_source import ProductSourceInput, ProductSourceResponse, ProductSourceTestRequest
from common.schemas.agent_tool_group import AgentToolDefinitionResponse, AgentToolDefinitionUpdate, AgentToolGroupResponse, AgentToolPermissionUpdate
from common.schemas.agent import (
    AgentObservabilityMetricsResponse,
    AgentProviderFailureResponse,
    AgentProviderCallLogPageResponse,
    AgentProviderCallLogResponse,
    AgentRunLogPageResponse,
    AgentRunLogResponse,
    AgentRuntimeStatusResponse,
    AgentSettingsAdminResponse,
    AgentSettingsUpdate,
    AgentToolCallLogPageResponse,
    AgentToolCallLogResponse,
)
from common.schemas.common import ApiResponse
from common.agent.prompts import (
    PLATFORM_BASE_PROMPT,
    PLATFORM_PROMPT_VERSION,
    RECOMMENDED_BUSINESS_PROMPT,
    business_prompt_duplicate_markers,
    business_prompt_duplicate_warnings,
)
from common.agent.product_tools import ProductToolRegistry, safe_historical_debug_message_content, safe_historical_product_projection
from common.agent.runtime import AgentRuntime, conversation_key
from common.models.xy_catalog_item import XYCatalogItem
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService, product_intelligence_error_contract
from common.models import AgentConversation, AgentConversationMessage, PricingPolicySettings
from pydantic import BaseModel, ConfigDict, Field
import uuid
from common.services.agent_global_service import AgentObservabilityService, AgentProviderCallRecorder
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver
from common.services.product_intelligence_service import normalize_product_intelligence_error_code
from common.services.product_source_router import ProductSourceError, ProductSourceRouter, source_config_hash, validate_endpoint_path, validate_protected_price_mapping, validate_source_mapping
from common.services.agent_tool_groups import PRODUCT_TOOL_META, ensure_product_source_tool_group, sync_owner_product_tool_groups
from common.schemas.product_intelligence import ProductSearchInput
from common.schemas.pricing import PricingPolicyInput, PricingPolicyResponse
from common.agent.pricing import validate_policy_values
from common.agent.policies import (
    SAFETY_REGISTRY_VERSION,
    default_safety_policy_rules,
    safety_policy_hash,
    rule_model_instruction,
    render_safety_policy_prompt,
    safety_rule_prompt_projection,
    upgrade_safety_policy_rules,
    validate_safety_policy_rules,
)
from common.models.agent_policy import AgentReplyGroup, AgentSafetyPolicy
from common.schemas.agent_policy import PromptCompositionResponse, SafetyPolicyInput, SafetyPolicyResponse, SafetyRuleObservabilityResponse
from common.services.agent_provider_client import AgentProviderClient
from app.services.agent_execution_steps import build_execution_steps, build_persisted_execution_steps

admin_settings_router = APIRouter(prefix="/agent-settings", tags=["Agent设置"])
admin_observability_router = APIRouter(prefix="/agent-observability", tags=["Agent可观测性"])
status_router = APIRouter(prefix="/agent", tags=["Agent状态"])
debug_router = APIRouter(prefix="/agent-debug", tags=["Agent调试台"])
product_sources_router = APIRouter(prefix="/agent-product-sources", tags=["Agent商品数据源"])
tool_groups_router = APIRouter(prefix="/agent-tool-groups", tags=["Agent工具调用权限"])
pricing_router = APIRouter(prefix="/agent-pricing", tags=["Agent价格策略"])


def _fixture_enabled() -> bool:
    """Keep the synthetic catalog unreachable in production deployments."""
    return (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "").casefold() in {"development", "dev", "test", "testing"}


def _pricing_response(row: PricingPolicySettings | None) -> PricingPolicyResponse | None:
    if row is None:
        return None
    return PricingPolicyResponse.model_validate(row, from_attributes=True)


@pricing_router.get("/policy", response_model=PricingPolicyResponse | None)
async def get_pricing_policy(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    row = (await session.execute(select(PricingPolicySettings).where(PricingPolicySettings.platform_user_id == current.id))).scalar_one_or_none()
    return _pricing_response(row)


@pricing_router.put("/policy", response_model=PricingPolicyResponse)
async def update_pricing_policy(payload: PricingPolicyInput, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    row = (await session.execute(select(PricingPolicySettings).where(PricingPolicySettings.platform_user_id == current.id))).scalar_one_or_none()
    values = payload.model_dump()
    if payload.pricing_basis_mode == "cost_markup_v1":
        values["cost_mapping_name"] = "protected_cost_candidates_v1"
        values["initial_target_margin_bps"] = int(payload.initial_markup_bps or 0)
        values["counter_target_margin_bps"] = int(payload.counter_markup_bps or 0)
        values["final_target_margin_bps"] = int(payload.final_markup_bps or 0)
    legacy_minimum = int(payload.minimum_profit_rate_bps or 0)
    if row is None:
        row = PricingPolicySettings(platform_user_id=current.id, min_gross_margin_bps=legacy_minimum, **values)
        session.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
        row.min_gross_margin_bps = legacy_minimum
        row.version += 1
    try:
        validate_policy_values(row)
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(422, "pricing_policy_invalid") from exc
    if payload.pricing_basis_mode == "cost_markup_v1":
        settings = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
        source = (await session.execute(select(AgentProductSource).where(
            AgentProductSource.id == settings.active_product_source_id,
            AgentProductSource.platform_user_id == current.id,
            AgentProductSource.enabled.is_(True),
        ))).scalar_one_or_none()
        if source is None:
            await session.rollback()
            raise HTTPException(409, "pricing_source_missing")
        protected_mapping = {field: field for field in payload.selected_cost_fields_json}
        validate_protected_price_mapping(protected_mapping)
        if source.protected_price_mapping_json != protected_mapping:
            source.protected_price_mapping_json = protected_mapping
            source.version += 1
        allowed = [name for name in (settings.allowed_tools_json or []) if name != "pricing.propose_quote"]
        if payload.enabled:
            allowed.append("pricing.propose_quote")
        settings.allowed_tools_json = allowed
        settings.settings_version += 1
    await session.commit(); await session.refresh(row)
    return _pricing_response(row)


def _safety_policy_response(current_id: int, row: AgentSafetyPolicy | None) -> SafetyPolicyResponse:
    rules = upgrade_safety_policy_rules(row.rules_json, row.registry_version) if row else default_safety_policy_rules()
    projected_rules = [dict(rule, effective_model_instruction=rule_model_instruction(rule)) for rule in rules]
    return SafetyPolicyResponse(
        platform_user_id=current_id,
        version=row.version if row else 0,
        registry_version=SAFETY_REGISTRY_VERSION,
        policy_hash=safety_policy_hash(rules),
        rules=projected_rules,
        created_at=row.created_at if row else None,
        updated_at=row.updated_at if row else None,
    )


@admin_settings_router.get("/safety-policy", response_model=SafetyPolicyResponse)
async def get_safety_policy(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    row = (await session.execute(select(AgentSafetyPolicy).where(AgentSafetyPolicy.platform_user_id == current.id))).scalar_one_or_none()
    return _safety_policy_response(current.id, row)


@admin_settings_router.get("/safety-policy/rules/{rule_code}/observability", response_model=SafetyRuleObservabilityResponse)
async def get_safety_rule_observability(
    rule_code: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=50),
    status: Literal["FAIL", "PASS", "ALL"] = Query("FAIL"),
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> SafetyRuleObservabilityResponse:
    known_codes = {rule["code"] for rule in default_safety_policy_rules()}
    if rule_code not in known_codes:
        raise HTTPException(404, "safety_rule_not_found")
    rule_marker = json.dumps({"code": rule_code}, ensure_ascii=False)
    events = list((await session.execute(select(AgentExecutionEvent).where(
        AgentExecutionEvent.platform_user_id == current.id,
        AgentExecutionEvent.event_type.in_(("output_validation_completed", "output_validation_failed")),
        or_(
            func.json_contains(AgentExecutionEvent.safe_summary_json, rule_marker, "$.validation_checks"),
            func.json_contains(AgentExecutionEvent.safe_summary_json, rule_marker, "$.validation_rules"),
        ),
    ).order_by(AgentExecutionEvent.created_at.desc(), AgentExecutionEvent.id.desc()))).scalars())
    observations: list[tuple[AgentExecutionEvent, dict, str]] = []
    counts = {"PASS": 0, "FAIL": 0, "SKIPPED": 0}
    for event in events:
        summary = event.safe_summary_json if isinstance(event.safe_summary_json, dict) else {}
        checks = summary.get("validation_checks") or summary.get("validation_rules") or []
        check = next((item for item in checks if isinstance(item, dict) and item.get("code") == rule_code), None)
        if not check:
            continue
        check_status = str(check.get("status") or "SKIPPED").upper()
        if check_status not in {"PASS", "FAIL"}:
            check_status = "SKIPPED"
        counts[check_status] += 1
        observations.append((event, check, check_status))
    filtered = observations if status == "ALL" else [item for item in observations if item[2] == status]
    selected = filtered[(page - 1) * page_size:page * page_size]
    run_ids = {event.run_id for event, _, _ in selected}
    runs = {row.id: row for row in (await session.execute(select(AgentRun).where(
        AgentRun.id.in_(run_ids), AgentRun.platform_user_id == current.id,
    ))).scalars()} if run_ids else {}
    request_events = list((await session.execute(select(AgentExecutionEvent).where(
        AgentExecutionEvent.platform_user_id == current.id,
        AgentExecutionEvent.run_id.in_(run_ids),
        AgentExecutionEvent.event_type == "request_received",
    ).order_by(AgentExecutionEvent.sequence.asc()))).scalars()) if run_ids else []
    consultations = {
        event.run_id: (event.safe_summary_json or {}).get("user_message")
        for event in request_events
        if isinstance(event.safe_summary_json, dict)
    }
    evaluated = counts["PASS"] + counts["FAIL"]
    return SafetyRuleObservabilityResponse(
        rule_code=rule_code,
        stats={
            "evaluated_count": evaluated,
            "pass_count": counts["PASS"],
            "violation_count": counts["FAIL"],
            "skipped_count": counts["SKIPPED"],
            "pass_rate": round(counts["PASS"] / evaluated * 100, 2) if evaluated else None,
        },
        page=page, page_size=page_size, total=len(filtered),
        items=[{
            "event_id": event.id,
            "run_id": event.run_id,
            "run_source": runs[event.run_id].run_source if event.run_id in runs else "unknown",
            "debug_session_id": event.debug_session_id,
            "model": runs[event.run_id].model if event.run_id in runs else "unknown",
            "safety_policy_version": runs[event.run_id].safety_policy_version if event.run_id in runs else None,
            "status": check_status,
            "consultation": consultations.get(event.run_id),
            "candidate_answer": (event.safe_summary_json or {}).get("candidate_answer") if isinstance(event.safe_summary_json, dict) else None,
            "failure_fragment": check.get("failure_fragment") or ((event.safe_summary_json or {}).get("failure_fragment") if isinstance(event.safe_summary_json, dict) else None),
            "error_code": check.get("error_code") or event.error_code,
            "created_at": event.created_at,
        } for event, check, check_status in selected],
    )


@admin_settings_router.put("/safety-policy", response_model=SafetyPolicyResponse)
async def update_safety_policy(payload: SafetyPolicyInput, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    try:
        rules = validate_safety_policy_rules(payload.rules)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    row = (await session.execute(select(AgentSafetyPolicy).where(AgentSafetyPolicy.platform_user_id == current.id))).scalar_one_or_none()
    digest = safety_policy_hash(rules)
    if row is None:
        row = AgentSafetyPolicy(platform_user_id=current.id, version=1, registry_version=SAFETY_REGISTRY_VERSION, policy_hash=digest, rules_json=rules)
        session.add(row)
    else:
        row.version += 1
        row.registry_version = SAFETY_REGISTRY_VERSION
        row.policy_hash = digest
        row.rules_json = rules
    await session.commit()
    await session.refresh(row)
    return _safety_policy_response(current.id, row)


def _fixture_catalog_products() -> list[dict]:
    # Deliberately synthetic and price-free.  It is only an adapter test
    # target, never a Product Intelligence fallback.
    return [
        {"id": "fixture-racket-1", "title": "演示网球拍 控制型100", "brand": "演示品牌", "sku": "控制型100", "category_id": "tennis", "category_path": "运动/网球", "specification": "100平方英寸演示款", "image": True, "availability": True, "updated_at": "2026-07-14T00:00:00Z"},
        {"id": "fixture-racket-2", "title": "演示网球拍 旋转型98", "brand": "演示品牌", "sku": "旋转型98", "category_id": "tennis", "category_path": "运动/网球", "specification": "98平方英寸演示款", "image": False, "availability": True, "updated_at": "2026-07-14T00:00:00Z"},
    ]


@product_sources_router.get("/fixture/catalog/categories")
async def fixture_product_categories() -> dict:
    if not _fixture_enabled():
        raise HTTPException(404, "not_found")
    return {"items": [
        {"id": "tennis", "name": "网球", "path": "运动/网球", "parent_id": "sports", "level": 2},
        {"id": "accessory", "name": "运动配件", "path": "运动/配件", "parent_id": "sports", "level": 2},
    ]}


@product_sources_router.get("/fixture/catalog/products")
async def fixture_product_search(query: str = "") -> dict:
    if not _fixture_enabled():
        raise HTTPException(404, "not_found")
    needle = query.casefold().strip()
    rows = [row for row in _fixture_catalog_products() if not needle or needle in row["title"].casefold() or needle in row["brand"].casefold()]
    return {"items": rows}


@product_sources_router.get("/fixture/catalog/products/{product_id}")
async def fixture_product_detail(product_id: str) -> dict:
    if not _fixture_enabled():
        raise HTTPException(404, "not_found")
    for row in _fixture_catalog_products():
        if row["id"] == product_id:
            # The private field exists only in the development server-to-server
            # fixture response and is consumed by ProductSourceRouter; it is
            # never returned by a managed source API or Debug projection.
            return {"data": {**row, "internal": {"cost_fen": 10_000}}}
    raise HTTPException(404, "fixture_product_not_found")


class DebugRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # UUID 是调试会话的唯一公开标识，禁止把任意字符串当作会话 key 使用。
    session_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=1000)
    item_id: str | None = Field(default=None, max_length=80)
    # Generated once by the UI and reused by network retries.  It is not a
    # caller-selected adapter or execution mode; it only stabilizes the
    # business idempotency key for this explicit Debug submission.
    request_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    client_submitted_at: datetime | None = None


class DebugSessionRenamePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=80)


class DebugSessionLinkedItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str | None = Field(default=None, max_length=64)


class DebugRerunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    client_submitted_at: datetime | None = None


def _validated_client_timestamp(value: datetime | None, server_received_at: datetime) -> datetime | None:
    """Client clocks are observability hints, never ordering facts."""
    if value is None:
        return None
    normalized = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return normalized if abs((server_received_at - normalized).total_seconds()) <= 300 else None


class LegacyConfigClaimPayload(BaseModel):
    confirm: Literal[True]


def _product_source_response(source: AgentProductSource, *, active_id: int | None) -> ProductSourceResponse:
    return ProductSourceResponse(
        id=source.id, name=source.name, source_type=source.source_type, base_url=source.base_url,
        enabled=source.enabled, active=source.id == active_id, version=source.version,
        categories_endpoint=source.categories_endpoint, search_endpoint=source.search_endpoint,
        detail_endpoint=source.detail_endpoint, parameter_mapping_json=source.parameter_mapping_json or {},
        response_mapping_json=source.response_mapping_json or {}, protected_price_mapping_json=source.protected_price_mapping_json or {}, authentication_type=source.authentication_type,
        credential_configured=bool(source.credential_reference), timeout_seconds=source.timeout_seconds,
        last_test_status=source.last_test_status, last_test_error_code=source.last_test_error_code,
        last_tested_at=source.last_tested_at, created_at=source.created_at, updated_at=source.updated_at,
    )


async def _owned_product_source(session: AsyncSession, source_id: int, user_id: int) -> AgentProductSource:
    source = (await session.execute(select(AgentProductSource).where(AgentProductSource.id == source_id, AgentProductSource.platform_user_id == user_id))).scalar_one_or_none()
    if source is None:
        raise HTTPException(404, "商品数据源不存在")
    return source


def _catalog_http_error(exc: ProductSourceError) -> HTTPException:
    status = {
        "product_not_found": 404,
        "source_not_configured": 409,
        "source_disabled": 409,
        "source_timeout": 504,
        "source_unavailable": 502,
        "source_schema_invalid": 502,
        "source_mapping_invalid": 422,
    }.get(exc.code, 403 if exc.code in {"source_not_allowed", "source_ssrf_blocked"} else 502)
    return HTTPException(status, exc.code)


def _category_dict(row) -> dict:
    return {
        "category_id": row.type_id or row.id,
        "category_name": row.name,
        "parent_id": row.parent_id,
        "path": row.path,
        "level": row.level,
        "child_count": len(row.children),
        "direct_product_count": row.direct_product_count or 0,
        "subtree_product_count": (
            row.subtree_product_count
            if row.subtree_product_count is not None
            else (row.direct_product_count or 0)
        ),
        "children": [_category_dict(child) for child in row.children],
    }


@product_sources_router.get("/catalog/health")
async def product_catalog_health(
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> dict:
    router = ProductSourceRouter(session, current.id)
    try:
        source = await router.resolve()
        await router.category_tree()
    except ProductSourceError as exc:
        raise _catalog_http_error(exc) from exc
    return {
        "status": "healthy",
        "source": {
            "id": source.id,
            "name": source.name,
            "version": source.version,
            "config_hash": source_config_hash(source),
            "last_test_status": source.last_test_status,
            "last_test_error_code": source.last_test_error_code,
            "last_tested_at": source.last_tested_at,
        },
    }


@product_sources_router.get("/catalog/categories")
async def product_catalog_categories(
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> dict:
    try:
        rows = await ProductSourceRouter(session, current.id).category_tree()
    except ProductSourceError as exc:
        raise _catalog_http_error(exc) from exc
    return {"items": [_category_dict(row) for row in rows]}


@product_sources_router.get("/catalog/products")
async def product_catalog_products(
    q: str = Query("", max_length=100),
    category_re: str | None = Query(None, max_length=100),
    brand: str | None = Query(None, max_length=100),
    usercode: str | None = Query(None, max_length=200),
    fullname: str | None = Query(None, max_length=500),
    category_typeid: str | None = Query(None, max_length=64),
    include_children: bool = True,
    only_in_stock: bool = False,
    only_updated: bool = False,
    updated_after: str | None = Query(None, max_length=100),
    sort: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=20, le=50),
    offset: int = Query(0, ge=0, le=100_000),
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> dict:
    filters = ProductSearchInput(
        query=q,
        category_re=category_re,
        brand=brand,
        usercode=usercode,
        fullname=fullname,
        category_id=category_typeid,
        include_children=include_children,
        only_in_stock=only_in_stock,
        only_updated=only_updated,
        updated_after=updated_after,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    try:
        page = await ProductSourceRouter(session, current.id).catalog_page(filters)
    except ProductSourceError as exc:
        raise _catalog_http_error(exc) from exc
    return page.model_dump()


@product_sources_router.get("/catalog/products/{product_id}")
async def product_catalog_detail(
    product_id: str,
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> dict:
    try:
        row = await ProductSourceRouter(session, current.id).product(product_id)
    except ProductSourceError as exc:
        raise _catalog_http_error(exc) from exc
    return {
        "product_id": row.product_id,
        "title": row.title,
        "brand": row.brand,
        "model": row.model,
        "sku": row.sku,
        "model_or_sku": row.model_or_sku,
        "category_id": row.category_id,
        "category_name": row.category_name,
        "category_path": row.category_path,
        "availability_state": row.availability_state,
        "specification": row.specification,
        "description": row.description,
        "image_available": row.image_available,
        "updated_at": row.updated_at,
    }


@product_sources_router.get("", response_model=list[ProductSourceResponse])
async def list_product_sources(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> list[ProductSourceResponse]:
    setting = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
    rows = list((await session.execute(select(AgentProductSource).where(AgentProductSource.platform_user_id == current.id).order_by(AgentProductSource.created_at.desc()))).scalars())
    return [_product_source_response(row, active_id=setting.active_product_source_id) for row in rows]


@product_sources_router.post("", response_model=ProductSourceResponse, status_code=201)
async def create_product_source(payload: ProductSourceInput, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> ProductSourceResponse:
    if payload.authentication_type != "none" and not payload.credential_reference:
        raise HTTPException(422, "source_auth_failed")
    try:
        validate_protected_price_mapping(payload.protected_price_mapping_json)
    except ProductSourceError as exc:
        raise HTTPException(422, exc.code)
    source = AgentProductSource(platform_user_id=current.id, **payload.model_dump())
    session.add(source)
    await session.flush()
    await ensure_product_source_tool_group(
        session,
        source=source,
        setting=await AgentUserConfigResolver(session).get_or_create_settings(current.id),
    )
    await session.commit()
    await session.refresh(source)
    return _product_source_response(source, active_id=None)


@product_sources_router.get("/{source_id}", response_model=ProductSourceResponse)
async def get_product_source(source_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> ProductSourceResponse:
    source = await _owned_product_source(session, source_id, current.id)
    setting = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
    return _product_source_response(source, active_id=setting.active_product_source_id)


@product_sources_router.put("/{source_id}", response_model=ProductSourceResponse)
async def update_product_source(source_id: int, payload: ProductSourceInput, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> ProductSourceResponse:
    source = await _owned_product_source(session, source_id, current.id)
    try:
        validate_protected_price_mapping(payload.protected_price_mapping_json)
    except ProductSourceError as exc:
        raise HTTPException(422, exc.code)
    setting = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
    for key, value in payload.model_dump().items():
        # Editing never returns a reference to the browser.  A blank field
        # therefore preserves the existing protected reference instead of
        # accidentally deleting it.
        if key == "credential_reference" and value is None and source.credential_reference:
            continue
        setattr(source, key, value)
    source.version += 1
    if not source.enabled and setting.active_product_source_id == source.id:
        setting.active_product_source_id = None
        setting.settings_version += 1
    await ensure_product_source_tool_group(session, source=source, setting=setting)
    await session.commit()
    await session.refresh(source)
    return _product_source_response(source, active_id=setting.active_product_source_id)


@product_sources_router.post("/{source_id}/activate", response_model=ProductSourceResponse)
async def activate_product_source(source_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> ProductSourceResponse:
    source = await _owned_product_source(session, source_id, current.id)
    if not source.enabled:
        raise HTTPException(409, "source_disabled")
    setting = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
    setting.active_product_source_id = source.id
    setting.settings_version += 1
    await sync_owner_product_tool_groups(session, current.id)
    await session.commit()
    return _product_source_response(source, active_id=source.id)


@product_sources_router.post("/{source_id}/enable", response_model=ProductSourceResponse)
async def enable_product_source(source_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> ProductSourceResponse:
    source = await _owned_product_source(session, source_id, current.id)
    source.enabled = True
    source.version += 1
    await ensure_product_source_tool_group(
        session,
        source=source,
        setting=await AgentUserConfigResolver(session).get_or_create_settings(current.id),
    )
    await session.commit()
    return _product_source_response(source, active_id=(await AgentUserConfigResolver(session).get_or_create_settings(current.id)).active_product_source_id)


@product_sources_router.post("/{source_id}/disable", response_model=ProductSourceResponse)
async def disable_product_source(source_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> ProductSourceResponse:
    source = await _owned_product_source(session, source_id, current.id)
    setting = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
    source.enabled = False
    source.version += 1
    if setting.active_product_source_id == source.id:
        setting.active_product_source_id = None
        setting.settings_version += 1
    await ensure_product_source_tool_group(session, source=source, setting=setting)
    await session.commit()
    return _product_source_response(source, active_id=setting.active_product_source_id)


@product_sources_router.delete("/{source_id}", status_code=204)
async def delete_product_source(source_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> None:
    source = await _owned_product_source(session, source_id, current.id)
    setting = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
    if setting.active_product_source_id == source.id:
        raise HTTPException(409, "active_source_must_be_deactivated")
    group = (await session.execute(select(AgentToolGroup).where(
        AgentToolGroup.platform_user_id == current.id,
        AgentToolGroup.provider_source_id == source.id,
    ))).scalar_one_or_none()
    if group is not None:
        group.enabled = False
        group.active = False
    await session.delete(source)
    await session.commit()


@product_sources_router.post("/{source_id}/test")
async def test_product_source(source_id: int, payload: ProductSourceTestRequest, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> dict:
    source = await _owned_product_source(session, source_id, current.id)
    router = ProductSourceRouter(session, current.id)
    router.source = source
    started = time.perf_counter()
    status = "healthy"
    error_code = None
    sample: list[dict] = []
    result_count = 0
    try:
        if payload.capability == "connection":
            await router.category_tree()
        elif payload.capability == "categories":
            rows = await router.category_tree(); result_count = len(rows); sample = [{"category_id": row.type_id or row.id, "name": row.name, "path": row.path, "parent_id": row.parent_id, "level": row.level} for row in rows[:3]]
        elif payload.capability == "search":
            from common.schemas.product_intelligence import ProductSearchInput
            rows, _ = await router.search_page(ProductSearchInput(query=payload.query, limit=3)); result_count = len(rows); sample = [{"product_id": row.product_id, "title": row.title, "brand": row.brand, "model_or_sku": row.model_or_sku, "category_path": row.category_path, "image_available": row.image_available, "availability_state": row.availability_state, "updated_at": row.updated_at} for row in rows]
        elif payload.capability == "detail":
            row = await router.product(payload.product_id); result_count = 1; sample = [{"product_id": row.product_id, "title": row.title, "brand": row.brand, "model_or_sku": row.model_or_sku, "category_path": row.category_path, "specification": row.specification, "image_available": row.image_available, "availability_state": row.availability_state, "updated_at": row.updated_at}]
        else:
            protected = await router.protected_price(payload.product_id)
            result_count = 1
            sample = [{"protected_price_mapping_configured": True, "cost_price_present": bool(protected.get("cost_price_fen")), "cost_price_valid": isinstance(protected.get("cost_price_fen"), int), "freshness_at": protected.get("freshness_at")}]
    except ProductSourceError as exc:
        status, error_code = "failed", exc.code
    except Exception:
        # A test endpoint must preserve the same fail-closed, secret-free
        # contract as Runtime even if an adapter has an unexpected defect.
        status, error_code = "failed", "source_schema_invalid"
    source.last_test_status = status
    source.last_test_error_code = error_code
    source.last_tested_at = datetime.now().astimezone()
    await session.commit()
    return {"success": status == "healthy", "status": status, "error_code": error_code, "latency_ms": round((time.perf_counter() - started) * 1000), "result_count": result_count, "sample": sample, "source_version": source.version, "source_hash": source_config_hash(source)}


async def _tool_group_response(session: AsyncSession, group: AgentToolGroup) -> AgentToolGroupResponse:
    tools = list((await session.execute(select(AgentToolDefinition).where(
        AgentToolDefinition.group_id == group.id,
    ).order_by(AgentToolDefinition.id.asc()))).scalars())
    permission = (await session.execute(select(AgentToolPermission).where(
        AgentToolPermission.platform_user_id == group.platform_user_id,
        AgentToolPermission.group_id == group.id,
    ))).scalar_one_or_none()
    return AgentToolGroupResponse(
        id=group.id,
        name=group.name,
        group_type=group.group_type,
        provider_source_id=group.provider_source_id,
        enabled=group.enabled,
        active=group.active,
        version=group.version,
        runtime_mode=group.runtime_mode,
        safety_class=group.safety_class,
        allow_all=bool(permission and permission.allow_all),
        tool_overrides=dict(permission.tool_overrides_json or {}) if permission else {},
        tools=[_tool_definition_response(tool) for tool in tools],
    )


def _tool_definition_response(tool: AgentToolDefinition) -> AgentToolDefinitionResponse:
    response = AgentToolDefinitionResponse.model_validate(tool, from_attributes=True)
    definition = ProductToolRegistry.default().definition(tool.stable_tool_name)
    if definition is None:
        return response
    return response.model_copy(update={
        "input_schema_json": definition.input_schema(),
        "output_schema_json": definition.output_schema(),
        "model_visible_fields": list(definition.model_visible_fields),
        "debug_visible_fields": list(definition.debug_visible_fields),
    })


async def _owned_tool_group(session: AsyncSession, group_id: int, platform_user_id: int) -> AgentToolGroup:
    group = (await session.execute(select(AgentToolGroup).where(
        AgentToolGroup.id == group_id,
        AgentToolGroup.platform_user_id == platform_user_id,
    ))).scalar_one_or_none()
    if group is None:
        raise HTTPException(404, "tool_group_not_found")
    return group


@tool_groups_router.get("", response_model=list[AgentToolGroupResponse])
async def list_agent_tool_groups(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    await sync_owner_product_tool_groups(session, current.id)
    await session.commit()
    groups = list((await session.execute(select(AgentToolGroup).where(
        AgentToolGroup.platform_user_id == current.id,
    ).order_by(AgentToolGroup.active.desc(), AgentToolGroup.id.asc()))).scalars())
    return [await _tool_group_response(session, group) for group in groups]


@tool_groups_router.get("/{group_id}", response_model=AgentToolGroupResponse)
async def get_agent_tool_group(group_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    group = await _owned_tool_group(session, group_id, current.id)
    return await _tool_group_response(session, group)


@tool_groups_router.put("/{group_id}/permission", response_model=AgentToolGroupResponse)
async def update_agent_tool_permission(group_id: int, payload: AgentToolPermissionUpdate, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    group = await _owned_tool_group(session, group_id, current.id)
    if not group.enabled or not group.active:
        raise HTTPException(409, "tool_group_not_active")
    definitions = list((await session.execute(select(AgentToolDefinition).where(
        AgentToolDefinition.group_id == group.id,
    ))).scalars())
    supported = {row.stable_tool_name for row in definitions if row.read_only and row.method == "GET" and row.enabled}
    if set(payload.tool_overrides) - supported:
        raise HTTPException(422, "tool_permission_unknown_tool")
    permission = (await session.execute(select(AgentToolPermission).where(
        AgentToolPermission.platform_user_id == current.id,
        AgentToolPermission.group_id == group.id,
    ))).scalar_one_or_none()
    if permission is None:
        permission = AgentToolPermission(platform_user_id=current.id, group_id=group.id, allow_all=False, tool_overrides_json={})
        session.add(permission)
    permission.allow_all = payload.allow_all
    permission.tool_overrides_json = dict(payload.tool_overrides)
    permission.version += 1
    setting = await AgentUserConfigResolver(session).get_or_create_settings(current.id)
    resolved = {
        name for name in supported
        if bool(payload.tool_overrides.get(name, payload.allow_all))
    }
    existing_non_product = [name for name in (setting.allowed_tools_json or []) if not str(name).startswith("product.")]
    setting.allowed_tools_json = [*existing_non_product, *sorted(resolved)]
    setting.settings_version += 1
    await session.commit()
    return await _tool_group_response(session, group)


@tool_groups_router.put("/{group_id}/tools/{tool_id}", response_model=AgentToolDefinitionResponse)
async def update_agent_tool_definition(group_id: int, tool_id: int, payload: AgentToolDefinitionUpdate, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    group = await _owned_tool_group(session, group_id, current.id)
    tool = (await session.execute(select(AgentToolDefinition).where(
        AgentToolDefinition.id == tool_id,
        AgentToolDefinition.group_id == group.id,
    ))).scalar_one_or_none()
    if tool is None or tool.stable_tool_name not in PRODUCT_TOOL_META:
        raise HTTPException(404, "tool_definition_not_found")
    if not payload.read_only or payload.method != "GET":
        raise HTTPException(422, "managed_tool_write_not_allowed")
    source = await _owned_product_source(session, int(group.provider_source_id or 0), current.id)
    _, capability, _ = PRODUCT_TOOL_META[tool.stable_tool_name]
    path = validate_endpoint_path(payload.path_template, needs_product_id=capability == "detail")
    parameters = dict(source.parameter_mapping_json or {})
    responses = dict(source.response_mapping_json or {})
    parameters[capability] = payload.parameter_mapping_json
    responses[capability] = payload.response_mapping_json
    validate_source_mapping(parameters, responses)
    setattr(source, f"{capability}_endpoint", path)
    source.parameter_mapping_json = parameters
    source.response_mapping_json = responses
    source.timeout_seconds = payload.timeout_seconds
    source.version += 1
    await ensure_product_source_tool_group(
        session,
        source=source,
        setting=await AgentUserConfigResolver(session).get_or_create_settings(current.id),
    )
    refreshed = (await session.execute(select(AgentToolDefinition).where(
        AgentToolDefinition.id == tool.id,
    ))).scalar_one()
    refreshed.display_name = payload.display_name
    refreshed.description = payload.description
    refreshed.enabled = payload.enabled
    await session.commit()
    await session.refresh(refreshed)
    return _tool_definition_response(refreshed)


_TRACE_EXTRA_FIELDS = frozenset({
    "history_message_count", "item_attached", "allowed_tool_count",
    "provider_call_index", "model", "finish_reason", "prompt_tokens",
    "completion_tokens", "total_tokens", "success", "http_status",
    "tool_name", "arguments_summary", "result_count", "error_code",
    "error",
    "sequence_no", "credential_name", "credential_version",
    "query", "products", "quote_id", "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code",
})


def _trace_event(sequence: int, type: str, status: str, title: str, summary: str, latency_ms: int | None = None, **extra: object) -> dict:
    """调试台只返回字段白名单；永不透传异常、请求、响应或工具原始结果。"""
    event = {"sequence": sequence, "type": type, "status": status, "title": title, "summary": summary, "latency_ms": latency_ms, "created_at": datetime.now().astimezone().isoformat()}
    event.update({key: value for key, value in extra.items() if key in _TRACE_EXTRA_FIELDS and value is not None})
    return event


def _safe_error(code: str | None) -> dict | None:
    """规范化新旧持久化错误码；只返回面向管理员的安全字段。"""
    normalized = normalize_product_intelligence_error_code(code)
    if not normalized:
        return None
    product_error = product_intelligence_error_contract(normalized)
    if normalized.startswith(("product_", "tool_")):
        return product_error
    if normalized == "output_validation_failed":
        return {
            "code": normalized,
            "message": "回复未通过安全输出校验",
            "stage": "output_validation",
            "retryable": False,
            "action": "请调整回复内容后重新运行。",
            "safe_detail": "候选回复不符合安全输出约束。",
        }
    provider_errors = {
        "provider_timeout": ("Provider 响应超时", True, "请稍后重试；如持续发生，请检查 Provider 服务状态。", "Provider 在限定时间内未完成响应。"),
        "provider_network_error": ("Provider 网络连接失败", True, "请稍后重试；如持续发生，请检查网络或 Provider 服务状态。", "Provider 网络请求未能完成。"),
        "provider_network_failed": ("Provider 网络连接失败", True, "请稍后重试；如持续发生，请检查网络或 Provider 服务状态。", "Provider 网络请求未能完成。"),
        "provider_rate_limited": ("Provider 请求受限", True, "请稍后重试。", "Provider 暂时限制了请求频率。"),
        "provider_auth_failed": ("Provider 凭据认证失败", False, "请检查当前用户凭据状态。", "Provider 拒绝了当前凭据。"),
        "provider_model_not_supported": ("Provider 不支持当前模型", False, "请在 Agent 配置中选择 Provider 支持的模型。", "当前模型未被 Provider 接受。"),
        "provider_model_not_found": ("Provider 未找到当前模型", False, "请在 Agent 配置中选择 Provider 可用模型。", "当前模型未被 Provider 接受。"),
        "provider_schema_invalid": ("Provider 不接受请求结构", False, "请检查当前 Provider 的工具兼容性与配置。", "Provider 拒绝了受限请求结构。"),
        "provider_schema_incompatible": ("Provider 请求结构不兼容", False, "请检查当前 Provider 的工具兼容性与配置。", "Provider 拒绝了受限请求结构。"),
        "provider_bad_request": ("Provider 拒绝请求", False, "请检查当前模型与 Agent 配置。", "Provider 返回了安全分类后的请求错误。"),
        "provider_endpoint_not_found": ("Provider 接口地址无效", False, "请检查 Provider Base URL。", "Provider 未找到请求接口。"),
        "provider_response_invalid": ("Provider 响应格式无效", False, "请检查 Provider 兼容性。", "Provider 未返回可安全解析的响应。"),
        "provider_unavailable": ("Provider 服务不可用", True, "请稍后重试；如持续发生，请检查 Provider 服务状态。", "Provider 返回了服务端错误。"),
        "provider_upstream_5xx": ("Provider 上游服务异常", True, "请稍后重试；如持续发生，请检查 Provider 服务状态。", "Provider 返回了服务端错误。"),
        "provider_request_failed": ("Provider 请求失败", True, "请稍后重试；如持续发生，请检查 Provider 服务状态。", "Provider 请求未能完成。"),
        "provider_http_error": ("Provider 服务返回异常", True, "请稍后重试；如持续发生，请检查 Provider 服务状态。", "Provider 返回了非成功状态。"),
        "agent_timeout": ("Agent 运行超时", True, "请稍后重试；如持续发生，请检查运行超时设置。", "运行在限定时间内未完成。"),
        "agent_no_active_credential": ("未配置可用凭据", False, "请在 Agent 设置中配置并启用当前用户的凭据。", "当前用户没有可用于调用 Provider 的凭据。"),
    }
    message, retryable, action, safe_detail = provider_errors.get(normalized, ("Agent 运行失败", False, "请查看本次运行的安全诊断信息。", "系统未能识别具体失败类型。"))
    source_errors = {
        "source_not_configured": ("商品源未配置", False, "请初始化开发调试数据或配置当前用户商品源。"),
        "source_disabled": ("商品源已停用", False, "请启用当前用户商品源后重试。"),
        "source_not_allowed": ("商品源不符合安全策略", False, "请检查商品源类型和服务端安全配置。"),
        "source_timeout": ("商品源响应超时", True, "请稍后重试或检查商品源超时设置。"),
        "source_unavailable": ("商品源暂时不可用", True, "请稍后重试或检查商品源服务状态。"),
        "source_schema_invalid": ("商品源响应结构无效", False, "请检查商品源响应映射。"),
        "source_response_too_large": ("商品源响应过大", False, "请缩小商品源响应并重试。"),
    }
    if normalized in source_errors:
        source_message, source_retryable, source_action = source_errors[normalized]
        return {"code": normalized, "message": source_message, "stage": "tool_execution", "retryable": source_retryable, "action": source_action, "safe_detail": source_message}
    return {"code": normalized, "message": message, "stage": "provider_call", "retryable": retryable, "action": action, "safe_detail": safe_detail}


async def _debug_conversation(session: AsyncSession, admin_id: int, session_id: str) -> AgentConversation | None:
    # 同时以 cookie/chat 精确约束，避免 LIKE 前缀边界或猜测 UUID 越权。
    return (await session.execute(select(AgentConversation).where(
        AgentConversation.cookie_id == f"debug:{admin_id}",
        AgentConversation.chat_id == session_id,
        AgentConversation.conversation_key.like(f"debug:{admin_id}:{session_id}:%"),
    ))).scalar_one_or_none()


def _debug_conversation_conditions(admin_id: int) -> list:
    prefix = f"debug:{admin_id}:"
    return [AgentConversation.cookie_id == f"debug:{admin_id}", AgentConversation.conversation_key.like(f"{prefix}%")]


def _debug_title(value: str | None) -> str:
    normalized = " ".join((value or "").split())
    return f"{normalized[:30]}…" if len(normalized) > 30 else normalized or "未命名调试会话"


_DEBUG_TITLE_MESSAGE_TYPE = "debug_session_title"
_DEBUG_TITLE_SOURCE_MESSAGE_ID = "debug:session-title"


def _normalize_debug_session_title(value: str) -> str:
    normalized = " ".join(value.split())
    if not normalized or len(normalized) > 80 or any(ord(character) < 32 for character in normalized):
        raise ValueError("debug_session_title_invalid")
    return normalized


def _rerun_source_run_id(source_message_id: str | None) -> int | None:
    parts = (source_message_id or "").split(":", 3)
    if len(parts) != 4 or parts[:2] != ["debug", "rerun"]:
        return None
    try:
        value = int(parts[2])
    except ValueError:
        return None
    return value if value > 0 else None


def _run_has_terminal_failure(status: str | None) -> bool:
    """Only terminally failed runs may expose a failed-step summary.

    A successful run can legitimately contain failed validation attempts that
    were corrected later.  Those immutable attempts remain visible in the
    timeline, but they must not make the run-level summary look failed.
    """

    return status in {"failed", "provider_failed", "tool_failed", "validation_failed"}


def _debug_run_item(run: AgentRun, *, credential_id: int | None = None, credential_name: str | None = None, retry_count: int | None = None) -> dict:
    error = _safe_error(run.error_code)
    elapsed_ms = getattr(run, "total_duration_ms", None)
    if elapsed_ms is None and run.finished_at and run.started_at:
        elapsed_ms = round((run.finished_at - run.started_at).total_seconds() * 1000)
    return {
        "run_id": run.id,
        "status": run.status,
        "source_message_id": run.source_message_id,
        "source_run_id": _rerun_source_run_id(run.source_message_id),
        "model": run.model,
        "credential_id": credential_id,
        "credential_name": credential_name,
        "credential_version": run.credential_version,
        "provider_call_count": run.provider_call_count,
        "tool_call_count": run.tool_call_count,
        "prompt_tokens": run.prompt_tokens,
        "completion_tokens": run.completion_tokens,
        "cached_prompt_tokens": getattr(run, "cached_prompt_tokens", 0),
        "total_tokens": run.total_tokens,
        "elapsed_ms": elapsed_ms,
        "client_submitted_at": getattr(run, "client_submitted_at", None),
        "server_received_at": getattr(run, "server_received_at", None),
        "processing_started_at": getattr(run, "processing_started_at", None),
        "completed_at": getattr(run, "completed_at", None),
        "client_to_server_latency_ms": getattr(run, "client_to_server_latency_ms", None),
        "queue_duration_ms": getattr(run, "queue_duration_ms", None),
        "processing_duration_ms": getattr(run, "processing_duration_ms", None),
        "total_duration_ms": getattr(run, "total_duration_ms", None),
        "retry_count": max(0, retry_count if retry_count is not None else run.provider_call_count - 1),
        "failure_phase": (error or {}).get("stage"),
        "final_reply": safe_historical_debug_message_content("assistant", run.final_reply),
        "error_code": (error or {}).get("code", run.error_code),
        "error": error,
        "error_message_summary": run.error_message_summary,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "created_at": run.created_at,
    }


def _historical_trace_event(sequence: int, type: str, status: str, title: str, summary: str, created_at, latency_ms: int | None = None, **extra: object) -> dict:
    event = {"sequence": sequence, "type": type, "status": status, "title": title, "summary": summary, "latency_ms": latency_ms, "created_at": created_at}
    event.update({key: value for key, value in extra.items() if key in _TRACE_EXTRA_FIELDS and value is not None})
    return event


def _safe_product_grounding(summary: object) -> tuple[str | None, list[dict]]:
    """防御性投影持久化 JSON；历史异常字段也不能穿透到调试页面。"""
    data = summary if isinstance(summary, dict) else {}
    query = data.get("query")
    matches = data.get("products", data.get("top_matches"))
    safe = []
    if isinstance(matches, list):
        for row in matches[:5]:
            if not isinstance(row, dict):
                continue
            safe.append(safe_historical_product_projection(row))
    return (str(query)[:100] if isinstance(query, str) else None, safe)


def _debug_linked_item(row: XYCatalogItem | None) -> dict | None:
    return AgentRuntime._linked_item_snapshot(row)


async def _owned_debug_item(session: AsyncSession, owner_id: int, item_id: str | None) -> XYCatalogItem | None:
    value = str(item_id or "").strip()
    if not value:
        return None
    row = (await session.execute(select(XYCatalogItem).where(
        XYCatalogItem.owner_id == owner_id,
        XYCatalogItem.item_id == value,
    ).order_by(XYCatalogItem.updated_at.desc(), XYCatalogItem.id.desc()).limit(1))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "debug_linked_item_not_found")
    return row


@debug_router.get("/items")
async def search_debug_items(
    query: str | None = Query(None, max_length=100),
    limit: int = Query(20, ge=1, le=50),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    conditions = [XYCatalogItem.owner_id == current.id]
    if query and query.strip():
        pattern = f"%{query.strip()}%"
        conditions.append(or_(XYCatalogItem.item_id.like(pattern), XYCatalogItem.title.like(pattern)))
    rows = list((await session.execute(select(XYCatalogItem).where(*conditions).order_by(
        XYCatalogItem.updated_at.desc(), XYCatalogItem.id.desc(),
    ).limit(limit))).scalars())
    return {"items": [_debug_linked_item(row) for row in rows]}


@debug_router.get("/sessions")
async def list_debug_sessions(
    page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=50), query: str | None = Query(None, max_length=100), status: str | None = Query(None, max_length=32), archived: bool = Query(False),
    current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
):
    renamed_title = select(AgentConversationMessage.content).where(AgentConversationMessage.conversation_id == AgentConversation.id, AgentConversationMessage.message_type == _DEBUG_TITLE_MESSAGE_TYPE).order_by(AgentConversationMessage.id.desc()).limit(1).scalar_subquery()
    first_user = select(AgentConversationMessage.content).where(AgentConversationMessage.conversation_id == AgentConversation.id, AgentConversationMessage.role == "user", AgentConversationMessage.message_type != _DEBUG_TITLE_MESSAGE_TYPE).order_by(AgentConversationMessage.created_at.asc()).limit(1).scalar_subquery()
    last_message = select(AgentConversationMessage.content).where(AgentConversationMessage.conversation_id == AgentConversation.id, AgentConversationMessage.message_type != _DEBUG_TITLE_MESSAGE_TYPE).order_by(AgentConversationMessage.created_at.desc()).limit(1).scalar_subquery()
    message_count = select(func.count()).select_from(AgentConversationMessage).where(AgentConversationMessage.conversation_id == AgentConversation.id, AgentConversationMessage.message_type != _DEBUG_TITLE_MESSAGE_TYPE).scalar_subquery()
    run_count = select(func.count()).select_from(AgentRun).where(AgentRun.conversation_id == AgentConversation.id, AgentRun.run_source == "debug_console").scalar_subquery()
    last_run_status = select(AgentRun.status).where(AgentRun.conversation_id == AgentConversation.id, AgentRun.run_source == "debug_console").order_by(AgentRun.created_at.desc()).limit(1).scalar_subquery()
    last_active = select(func.max(AgentConversationMessage.created_at)).where(AgentConversationMessage.conversation_id == AgentConversation.id).scalar_subquery()
    conditions = _debug_conversation_conditions(current.id)
    conditions.append(AgentConversation.status == ("archived" if archived else "active"))
    if query and query.strip():
        pattern = f"%{query.strip()}%"
        matching_message = select(AgentConversationMessage.id).where(AgentConversationMessage.conversation_id == AgentConversation.id, AgentConversationMessage.content.like(pattern)).exists()
        conditions.append(or_(first_user.like(pattern), matching_message))
    if status:
        conditions.append(last_run_status == status)
    statement = select(AgentConversation, renamed_title.label("renamed_title"), first_user.label("first_user"), last_message.label("last_message"), message_count.label("message_count"), run_count.label("run_count"), last_run_status.label("last_run_status"), last_active.label("last_active_at")).where(*conditions)
    total = (await session.execute(select(func.count()).select_from(AgentConversation).where(*conditions))).scalar_one()
    rows = (await session.execute(statement.order_by(last_active.desc(), AgentConversation.created_at.desc(), AgentConversation.id.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    item_ids = {row.AgentConversation.item_id for row in rows if row.AgentConversation.item_id}
    catalog_rows = list((await session.execute(select(XYCatalogItem).where(
        XYCatalogItem.owner_id == current.id,
        XYCatalogItem.item_id.in_(item_ids),
    ).order_by(XYCatalogItem.updated_at.desc(), XYCatalogItem.id.desc()))).scalars()) if item_ids else []
    catalog_by_item = {}
    for catalog in catalog_rows:
        catalog_by_item.setdefault(catalog.item_id, catalog)
    return {"items": [{"session_id": row.AgentConversation.chat_id, "title": row.renamed_title or _debug_title(row.first_user), "archived": row.AgentConversation.status == "archived", "item_id": row.AgentConversation.item_id or None, "linked_item": _debug_linked_item(catalog_by_item.get(row.AgentConversation.item_id)), "message_count": row.message_count, "run_count": row.run_count, "last_run_status": row.last_run_status, "last_message_preview": _debug_title(row.last_message), "last_active_at": row.last_active_at or row.AgentConversation.created_at, "created_at": row.AgentConversation.created_at} for row in rows], "page": page, "page_size": page_size, "total": total}


async def _build_debug_trace(session: AsyncSession, result) -> list[dict]:
    if not result.run_id:
        error = _safe_error(result.error_code)
        return [_trace_event(1, "run_failed", "failed", error["message"] if error else "Run 失败", error["safe_detail"] if error else "调试任务未执行", result.elapsed_ms, error_code=error["code"] if error else result.error_code, error=error)]
    run = await session.get(AgentRun, result.run_id)
    if run is None:
        return []
    calls = list((await session.execute(select(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id == result.run_id).order_by(AgentProviderCallLog.id.asc()))).scalars())
    tools = list((await session.execute(select(AgentToolCall).where(AgentToolCall.agent_run_id == result.run_id).order_by(AgentToolCall.sequence_no.asc()))).scalars())
    events = list((await session.execute(select(AgentExecutionEvent).where(AgentExecutionEvent.run_id == result.run_id).order_by(AgentExecutionEvent.sequence.asc()))).scalars())
    request_message = (await session.execute(select(AgentConversationMessage).where(
        AgentConversationMessage.conversation_id == run.conversation_id,
        AgentConversationMessage.source_message_id == run.source_message_id,
    ).limit(1))).scalar_one_or_none()
    if events:
        return build_persisted_execution_steps(events, _safe_error, run=run, request_message=request_message)
    return build_execution_steps(
        run, calls, tools, _safe_error,
        history_message_count=result.history_message_count,
        allowed_tool_count=result.allowed_tool_count,
        item_attached=result.item_attached,
    )


@debug_router.post("/run")
async def run_debug(payload: DebugRunPayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    server_received_at = datetime.now(timezone.utc)
    session_id = str(payload.session_id or uuid.uuid4())
    item = payload.item_id or ""
    await _owned_debug_item(session, current.id, item)
    existing = await _debug_conversation(session, current.id, session_id)
    if existing and existing.item_id != item:
        raise HTTPException(409, "同一调试会话不能混用不同商品")
    if existing and existing.status == "archived":
        raise HTTPException(409, "debug_session_archived")
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="debug")
    result = await AgentRuntime(session).generate(platform_user_id=current.id, resolved_config=config, cookie_id=f"debug:{current.id}", chat_id=session_id, buyer_id=None, item_id=item, source_message_id=f"debug:{payload.request_id.hex}", content=payload.message.strip(), force=False, debug=True, client_submitted_at=_validated_client_timestamp(payload.client_submitted_at, server_received_at), server_received_at=server_received_at)
    trace = await _build_debug_trace(session, result)
    await session.commit()
    return {"session_id":session_id,"run_id":result.run_id,"status":"in_progress" if result.status == "pending" else result.status,"duplicate":result.run_id is not None and not trace,"reply_text":result.reply_text,"usage":{"provider_calls":result.provider_call_count,"tool_calls":result.tool_call_count,"prompt_tokens":result.prompt_tokens,"completion_tokens":result.completion_tokens,"cached_prompt_tokens":result.cached_prompt_tokens,"total_tokens":result.total_tokens,"elapsed_ms":result.elapsed_ms},"trace":trace}


@debug_router.get("/sessions/{session_id}")
async def get_debug_session(session_id: uuid.UUID, page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=50), current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    session_id = str(session_id)
    conversation = await _debug_conversation(session, current.id, session_id)
    if not conversation: raise HTTPException(404,"调试会话不存在")
    message_query = select(AgentConversationMessage).where(AgentConversationMessage.conversation_id == conversation.id, AgentConversationMessage.message_type != _DEBUG_TITLE_MESSAGE_TYPE)
    total_messages = (await session.execute(select(func.count()).select_from(AgentConversationMessage).where(AgentConversationMessage.conversation_id == conversation.id, AgentConversationMessage.message_type != _DEBUG_TITLE_MESSAGE_TYPE))).scalar_one()
    rows=list((await session.execute(message_query.order_by(AgentConversationMessage.created_at.desc(), AgentConversationMessage.id.desc()).offset((page - 1) * page_size).limit(page_size))).scalars())
    run_ids = [row.agent_run_id for row in rows if row.agent_run_id is not None]
    reply_groups = {
        row.source_run_id: row
        for row in (await session.execute(select(AgentReplyGroup).where(
            AgentReplyGroup.platform_user_id == current.id,
            AgentReplyGroup.source_run_id.in_(run_ids),
        ))).scalars()
    } if run_ids else {}
    recent_runs=list((await session.execute(select(AgentRun).where(AgentRun.conversation_id==conversation.id).order_by(AgentRun.created_at.desc()).limit(6))).scalars())
    catalog = (await session.execute(select(XYCatalogItem).where(
        XYCatalogItem.owner_id == current.id,
        XYCatalogItem.item_id == conversation.item_id,
    ).order_by(XYCatalogItem.updated_at.desc(), XYCatalogItem.id.desc()).limit(1))).scalar_one_or_none() if conversation.item_id else None
    return {"session_id":session_id,"archived":conversation.status == "archived","item_id":conversation.item_id or None,"linked_item":_debug_linked_item(catalog),"messages":[{"id":x.id,"role":x.role,"content":safe_historical_debug_message_content(x.role, x.content),"agent_run_id":x.agent_run_id,"reply_group":({"reply_group_id":reply_groups[x.agent_run_id].reply_group_id,"canonical_text":safe_historical_debug_message_content("assistant",reply_groups[x.agent_run_id].canonical_text),"segments":reply_groups[x.agent_run_id].segments_json,"segment_count":reply_groups[x.agent_run_id].segment_count,"delimiter_version":reply_groups[x.agent_run_id].delimiter_version,"source_run_id":reply_groups[x.agent_run_id].source_run_id,"created_at":reply_groups[x.agent_run_id].created_at} if x.role == "assistant" and x.agent_run_id in reply_groups else None),"created_at":x.created_at} for x in reversed(rows)],"page":page,"page_size":page_size,"total_messages":total_messages,"runs":[{"id":run.id,"status":run.status,"run_source":run.run_source,"provider_call_count":run.provider_call_count,"tool_call_count":run.tool_call_count,"total_tokens":run.total_tokens,"created_at":run.created_at} for run in recent_runs]}


@debug_router.get("/sessions/{session_id}/runs")
async def get_debug_session_runs(session_id: uuid.UUID, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=50), status: str | None = Query(None, max_length=32), current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if not conversation: raise HTTPException(404, "调试会话不存在")
    credential_name = select(AgentProviderCallLog.credential_name_snapshot).where(AgentProviderCallLog.agent_run_id == AgentRun.id).order_by(AgentProviderCallLog.id.asc()).limit(1).scalar_subquery()
    credential_id = select(AgentProviderCallLog.credential_id).where(AgentProviderCallLog.agent_run_id == AgentRun.id).order_by(AgentProviderCallLog.id.asc()).limit(1).scalar_subquery()
    retry_count = select(func.count()).select_from(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id == AgentRun.id, AgentProviderCallLog.attempt > 1).scalar_subquery()
    conditions = [AgentRun.conversation_id == conversation.id, AgentRun.run_source == "debug_console"]
    if status: conditions.append(AgentRun.status == status)
    total = (await session.execute(select(func.count()).select_from(AgentRun).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentRun, credential_id.label("credential_id"), credential_name.label("credential_name"), retry_count.label("retry_count")).where(*conditions).order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": [_debug_run_item(row.AgentRun, credential_id=row.credential_id, credential_name=row.credential_name, retry_count=row.retry_count) for row in rows],"page":page,"page_size":page_size,"total":total}


@debug_router.put("/sessions/{session_id}/name")
async def rename_debug_session(session_id: uuid.UUID, payload: DebugSessionRenamePayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if not conversation:
        raise HTTPException(404, "调试会话不存在")
    try:
        title = _normalize_debug_session_title(payload.title)
    except ValueError as exc:
        raise HTTPException(422, "debug_session_title_invalid") from exc
    title_message = (await session.execute(select(AgentConversationMessage).where(
        AgentConversationMessage.conversation_id == conversation.id,
        AgentConversationMessage.message_type == _DEBUG_TITLE_MESSAGE_TYPE,
    ).order_by(AgentConversationMessage.id.desc()).limit(1))).scalar_one_or_none()
    if title_message is None:
        session.add(AgentConversationMessage(
            conversation_id=conversation.id,
            source_message_id=_DEBUG_TITLE_SOURCE_MESSAGE_ID,
            role="system",
            content=title,
            message_type=_DEBUG_TITLE_MESSAGE_TYPE,
            agent_run_id=None,
        ))
    else:
        title_message.content = title
    await session.commit()
    return {"session_id": str(session_id), "title": title, "archived": conversation.status == "archived"}


@debug_router.put("/sessions/{session_id}/linked-item")
async def update_debug_session_linked_item(
    session_id: uuid.UUID,
    payload: DebugSessionLinkedItemPayload,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if conversation is None:
        raise HTTPException(404, "调试会话不存在")
    if conversation.status == "archived":
        raise HTTPException(409, "debug_session_archived")
    linked = await _owned_debug_item(session, current.id, payload.item_id)
    item_id = linked.item_id if linked else ""
    next_key = conversation_key(conversation.cookie_id, conversation.chat_id, item_id)
    conflict = (await session.execute(select(AgentConversation.id).where(
        AgentConversation.conversation_key == next_key,
        AgentConversation.id != conversation.id,
    ).limit(1))).scalar_one_or_none()
    if conflict is not None:
        raise HTTPException(409, "debug_linked_item_conflict")
    conversation.item_id = item_id
    conversation.conversation_key = next_key
    await session.commit()
    return {
        "session_id": conversation.chat_id,
        "item_id": item_id or None,
        "linked_item": _debug_linked_item(linked),
    }


@debug_router.post("/sessions/{session_id}/archive")
async def archive_debug_session(session_id: uuid.UUID, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if not conversation:
        raise HTTPException(404, "调试会话不存在")
    conversation.status = "archived"
    await session.commit()
    return {"session_id": str(session_id), "archived": True}


@debug_router.post("/runs/{run_id}/rerun")
async def rerun_debug_run(run_id: int, payload: DebugRerunPayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    server_received_at = datetime.now(timezone.utc)
    source_run = (await session.execute(select(AgentRun).join(AgentConversation, AgentConversation.id == AgentRun.conversation_id).where(
        AgentRun.id == run_id,
        AgentRun.run_source == "debug_console",
        *_debug_conversation_conditions(current.id),
    ))).scalar_one_or_none()
    if source_run is None:
        raise HTTPException(404, "调试 Run 不存在")
    error = _safe_error(source_run.error_code)
    if source_run.status in {"queued", "running"}:
        raise HTTPException(409, "debug_run_in_progress")
    if not error or not error.get("retryable"):
        raise HTTPException(409, "debug_run_not_retryable")
    conversation = await session.get(AgentConversation, source_run.conversation_id)
    source_message = (await session.execute(select(AgentConversationMessage).where(
        AgentConversationMessage.conversation_id == source_run.conversation_id,
        AgentConversationMessage.agent_run_id == source_run.id,
        AgentConversationMessage.role == "user",
    ).order_by(AgentConversationMessage.id.asc()).limit(1))).scalar_one_or_none()
    if conversation is None or source_message is None:
        raise HTTPException(409, "debug_rerun_source_missing")
    if conversation.status == "archived":
        raise HTTPException(409, "debug_session_archived")
    rerun_source_message_id = f"debug:rerun:{source_run.id}:{payload.request_id.hex}"
    duplicate_run = (await session.execute(select(AgentRun).where(
        AgentRun.conversation_id == conversation.id,
        AgentRun.source_message_id == rerun_source_message_id,
    ))).scalar_one_or_none()
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="debug")
    result = await AgentRuntime(session).generate(
        platform_user_id=current.id,
        resolved_config=config,
        cookie_id=f"debug:{current.id}",
        chat_id=conversation.chat_id,
        buyer_id=None,
        item_id=conversation.item_id,
        source_message_id=rerun_source_message_id,
        content=source_message.content,
        force=False,
        debug=True,
        client_submitted_at=_validated_client_timestamp(payload.client_submitted_at, server_received_at),
        server_received_at=server_received_at,
    )
    trace = await _build_debug_trace(session, result)
    await session.commit()
    return {
        "session_id": conversation.chat_id,
        "run_id": result.run_id,
        "source_run_id": source_run.id,
        "status": "in_progress" if result.status == "pending" else result.status,
        "duplicate": duplicate_run is not None,
        "reply_text": result.reply_text,
        "usage": {"provider_calls": result.provider_call_count, "tool_calls": result.tool_call_count, "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens, "cached_prompt_tokens": result.cached_prompt_tokens, "total_tokens": result.total_tokens, "elapsed_ms": result.elapsed_ms},
        "trace": trace,
    }


@debug_router.get("/runs/{run_id}/trace")
async def get_debug_run_trace(run_id: int, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    run = (await session.execute(select(AgentRun).join(AgentConversation, AgentConversation.id == AgentRun.conversation_id).where(AgentRun.id == run_id, AgentRun.run_source == "debug_console", *_debug_conversation_conditions(current.id)))).scalar_one_or_none()
    if not run: raise HTTPException(404, "调试 Run 不存在")
    providers = list((await session.execute(select(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id == run.id).order_by(AgentProviderCallLog.id.asc()))).scalars())
    tools = list((await session.execute(select(AgentToolCall).where(AgentToolCall.agent_run_id == run.id).order_by(AgentToolCall.sequence_no.asc()))).scalars())
    credential = providers[0] if providers else None
    events = list((await session.execute(select(AgentExecutionEvent).where(AgentExecutionEvent.run_id == run.id).order_by(AgentExecutionEvent.sequence.asc()))).scalars())
    request_message = (await session.execute(select(AgentConversationMessage).where(
        AgentConversationMessage.conversation_id == run.conversation_id,
        AgentConversationMessage.source_message_id == run.source_message_id,
    ).limit(1))).scalar_one_or_none()
    trace = build_persisted_execution_steps(events, _safe_error, run=run, request_message=request_message) if events else build_execution_steps(run, providers, tools, _safe_error)
    error = _safe_error(run.error_code)
    elapsed = run.total_duration_ms if run.total_duration_ms is not None else (round((run.finished_at - run.started_at).total_seconds() * 1000) if run.finished_at and run.started_at else None)
    correlation_id = next((event.safe_summary_json.get("correlation_id") for event in events if isinstance(event.safe_summary_json, dict) and event.safe_summary_json.get("correlation_id")), f"AR-{run.id:08X}")
    retry_count = sum(1 for event in events if event.event_type.endswith("_started") and isinstance(event.safe_summary_json, dict) and int(event.safe_summary_json.get("attempt") or 1) > 1)
    failed_step = (
        next((step for step in reversed(trace) if step.get("status") == "failed"), None)
        if _run_has_terminal_failure(run.status)
        else None
    )
    context_snapshot = run.context_snapshot_json if isinstance(run.context_snapshot_json, dict) else {}
    source_snapshot = context_snapshot.get("product_source") if isinstance(context_snapshot.get("product_source"), dict) else {}
    return {"run":{"id":run.id,"status":run.status,"source_run_id":_rerun_source_run_id(run.source_message_id),"model":run.model,"provider":credential.provider_preset if credential else None,"credential_name":credential.credential_name_snapshot if credential else None,"credential_version":run.credential_version,"provider_call_count":run.provider_call_count,"tool_call_count":run.tool_call_count,"prompt_tokens":run.prompt_tokens,"completion_tokens":run.completion_tokens,"cached_prompt_tokens":run.cached_prompt_tokens,"total_tokens":run.total_tokens,"retry_count":retry_count,"correlation_id":correlation_id,"product_source":f"Source #{source_snapshot.get('id')} · v{source_snapshot.get('version')}" if source_snapshot.get("id") is not None else None,"failure_step":failed_step.get("display_order") if failed_step else None,"failure_step_title":failed_step.get("title") if failed_step else None,"started_at":run.started_at,"finished_at":run.finished_at,"client_submitted_at":run.client_submitted_at,"server_received_at":run.server_received_at,"processing_started_at":run.processing_started_at,"completed_at":run.completed_at,"client_to_server_latency_ms":run.client_to_server_latency_ms,"queue_duration_ms":run.queue_duration_ms,"processing_duration_ms":run.processing_duration_ms,"total_duration_ms":run.total_duration_ms,"elapsed_ms":elapsed,"final_reply":safe_historical_debug_message_content("assistant", run.final_reply),"linked_item":context_snapshot.get("linked_item"),"error_code":(error or {}).get("code", run.error_code),"error":error,"error_message_summary":run.error_message_summary},"trace":trace}


@debug_router.delete("/sessions/{session_id}",status_code=204)
async def delete_debug_session(session_id: uuid.UUID, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if not conversation: raise HTTPException(404,"调试会话不存在")
    # SQLAlchemy relationships are intentionally not relied on here because
    # the historic tables have no database foreign keys.  Delete only the
    # owned session's dependent trace rows first, so fixture cleanup cannot
    # leave unowned execution-event/provider/tool orphans behind.
    run_ids = list((await session.execute(select(AgentRun.id).where(
        AgentRun.conversation_id == conversation.id,
        AgentRun.platform_user_id == current.id,
        AgentRun.run_source == "debug_console",
    ))).scalars())
    if run_ids:
        await session.execute(delete(AgentExecutionEvent).where(AgentExecutionEvent.run_id.in_(run_ids)))
        await session.execute(delete(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id.in_(run_ids)))
        await session.execute(delete(AgentToolCall).where(AgentToolCall.agent_run_id.in_(run_ids)))
        await session.execute(delete(AgentRun).where(AgentRun.id.in_(run_ids)))
    await session.execute(delete(AgentConversationMessage).where(AgentConversationMessage.conversation_id == conversation.id))
    await session.delete(conversation); await session.commit()


@debug_router.delete("/orphaned-traces")
async def cleanup_orphaned_debug_traces(current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)) -> dict:
    """Repair only owner-scoped Debug rows left by pre-cascade deletion.

    A Run with a surviving conversation or any draft is deliberately retained.
    This endpoint never touches message-triggered runs or another user's data.
    """
    missing_conversation = ~select(AgentConversation.id).where(AgentConversation.id == AgentRun.conversation_id).exists()
    has_draft = select(AgentReplyDraft.id).where(AgentReplyDraft.agent_run_id == AgentRun.id).exists()
    run_ids = list((await session.execute(select(AgentRun.id).where(
        AgentRun.platform_user_id == current.id,
        AgentRun.run_source == "debug_console",
        AgentRun.source_message_id.like("debug:%"),
        missing_conversation,
        ~has_draft,
    ))).scalars())
    if not run_ids:
        return {"runs": 0, "events": 0, "provider_calls": 0, "tool_calls": 0}
    event_count = (await session.execute(select(func.count()).select_from(AgentExecutionEvent).where(AgentExecutionEvent.run_id.in_(run_ids)))).scalar_one()
    provider_count = (await session.execute(select(func.count()).select_from(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id.in_(run_ids)))).scalar_one()
    tool_count = (await session.execute(select(func.count()).select_from(AgentToolCall).where(AgentToolCall.agent_run_id.in_(run_ids)))).scalar_one()
    await session.execute(delete(AgentExecutionEvent).where(AgentExecutionEvent.run_id.in_(run_ids)))
    await session.execute(delete(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id.in_(run_ids)))
    await session.execute(delete(AgentToolCall).where(AgentToolCall.agent_run_id.in_(run_ids)))
    await session.execute(delete(AgentRun).where(AgentRun.id.in_(run_ids)))
    await session.commit()
    return {"runs": len(run_ids), "events": event_count, "provider_calls": provider_count, "tool_calls": tool_count}

def _masked(key: str) -> str:
    return "****" if len(key) < 5 else f"{key[:3]}****{key[-4:]}"
async def _credential_item(session: AsyncSession, credential: AgentProviderCredential, detail: bool = False):
    setting = (await session.execute(select(AgentUserSettings).where(
        AgentUserSettings.platform_user_id == credential.platform_user_id
    ))).scalar_one_or_none()
    data = dict(id=credential.id,name=credential.name,masked_key=_masked(credential.api_key),enabled=credential.enabled,active=bool(setting and setting.active_credential_id == credential.id),credential_version=credential.credential_version,last_test_status=credential.last_test_status,last_test_at=credential.last_test_at,last_success_at=credential.last_success_at)
    return CredentialDetail(**data) if detail else CredentialListItem(**data)


async def _current_settings(session: AsyncSession, user: User) -> AgentUserSettings:
    return await AgentUserConfigResolver(session).get_or_create_settings(user.id)


def _settings_response(setting: AgentUserSettings) -> AgentSettingsAdminResponse:
    return AgentSettingsAdminResponse(
        id=setting.id, settings_version=setting.settings_version, prompt_version=setting.prompt_version, enabled=setting.enabled,
        provider_preset=setting.provider, base_url=setting.base_url,
        active_credential_id=setting.active_credential_id, active_product_source_id=setting.active_product_source_id, default_model=setting.model,
        temperature=setting.temperature, max_tokens=setting.max_tokens,
        thinking_enabled=False, reasoning_effort=None, system_prompt=setting.business_prompt,
        reply_mode="draft", trigger_mode=setting.trigger_mode,
        max_tool_rounds=setting.max_tool_rounds, request_timeout_seconds=setting.request_timeout_seconds,
        allowed_tools=list(setting.allowed_tools_json or []),
        product_intelligence_enabled=setting.product_intelligence_enabled,
        product_intelligence_base_url=setting.product_intelligence_base_url,
        product_timeout_seconds=setting.product_timeout_seconds,
        product_retry_policy=setting.product_retry_policy,
        max_grounded_products=setting.max_grounded_products,
        product_last_test_status=setting.product_last_test_status,
        product_last_test_at=setting.product_last_test_at,
        product_last_test_latency_ms=setting.product_last_test_latency_ms,
        product_last_test_error_code=setting.product_last_test_error_code,
        updated_by=setting.updated_by, created_at=setting.created_at, updated_at=setting.updated_at,
    )


async def _owned_credential(session: AsyncSession, credential_id: int, platform_user_id: int) -> AgentProviderCredential:
    credential = (await session.execute(select(AgentProviderCredential).where(
        AgentProviderCredential.id == credential_id,
        AgentProviderCredential.platform_user_id == platform_user_id,
    ))).scalar_one_or_none()
    if not credential:
        raise HTTPException(404, "凭据不存在")
    return credential


async def _test_user_credential(config, credential: AgentProviderCredential) -> tuple[bool, str, int | None, datetime, datetime]:
    """Run the same bounded client/config path used by Agent Runtime."""
    result = await AgentProviderClient().probe_models(
        base_url=config.base_url, api_key=credential.api_key,
        timeout_seconds=config.request_timeout_seconds,
    )
    return not result.error_code, "healthy" if not result.error_code else "unavailable", result.latency_ms, result.started_at, datetime.now().astimezone()


async def _record_credential_health_check(session: AsyncSession, config, credential: AgentProviderCredential, *, success: bool, started_at: datetime, finished_at: datetime, latency_ms: int | None) -> None:
    """Record a safe, non-business Provider health probe for the credential owner."""
    await AgentProviderCallRecorder(session).record(
        config,
        SimpleNamespace(
            credential_id=credential.id,
            credential_name=credential.name,
            credential_version=credential.credential_version,
        ),
        success=success,
        started_at=started_at,
        finished_at=finished_at,
        request_type="connection_test",
        http_status=200 if success else None,
        error_code=None if success else "provider_request_failed",
        latency_ms=latency_ms,
        phase="health_check",
    )


async def _legacy_claim_state(session: AsyncSession, platform_user_id: int, *, lock: bool = False) -> tuple[AgentGlobalSettings | None, AgentProviderCredential | None, AgentUserSettings | None, AgentLegacyConfigClaim | None]:
    global_stmt = select(AgentGlobalSettings).where(AgentGlobalSettings.id == 1)
    if lock:
        global_stmt = global_stmt.with_for_update()
    legacy = (await session.execute(global_stmt)).scalar_one_or_none()
    setting_stmt = select(AgentUserSettings).where(AgentUserSettings.platform_user_id == platform_user_id)
    if lock:
        setting_stmt = setting_stmt.with_for_update()
    existing_settings = (await session.execute(setting_stmt)).scalar_one_or_none()
    if legacy is None or legacy.active_credential_id is None:
        return legacy, None, existing_settings, None
    credential_stmt = select(AgentProviderCredential).where(AgentProviderCredential.id == legacy.active_credential_id)
    claim_stmt = select(AgentLegacyConfigClaim).where(AgentLegacyConfigClaim.legacy_global_settings_id == legacy.id)
    if lock:
        credential_stmt = credential_stmt.with_for_update()
        claim_stmt = claim_stmt.with_for_update()
    credential = (await session.execute(credential_stmt)).scalar_one_or_none()
    claim = (await session.execute(claim_stmt)).scalar_one_or_none()
    return legacy, credential, existing_settings, claim


@admin_settings_router.get("/legacy-config")
async def get_legacy_config_summary(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    """Safe claimability summary: deliberately contains neither key nor prompt."""
    legacy, credential, existing_settings, claim = await _legacy_claim_state(session, current.id)
    credential_is_unowned = bool(credential and credential.platform_user_id is None)
    return {
        "legacy_global_settings_exists": legacy is not None,
        "legacy_credential_exists": credential is not None,
        "legacy_credential_unowned": credential_is_unowned,
        "current_user_has_settings": existing_settings is not None,
        "already_claimed": claim is not None,
        "claimable": bool(legacy and credential and credential_is_unowned and not existing_settings and not claim),
        "enabled": bool(legacy and legacy.enabled),
        "trigger_mode": legacy.trigger_mode if legacy and legacy.trigger_mode in {"manual", "incoming_draft"} else "manual",
        "credential_version": credential.credential_version if credential else None,
    }


@admin_settings_router.post("/legacy-config/claim", status_code=201)
async def claim_legacy_config(payload: LegacyConfigClaimPayload, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    """Explicitly claim exactly one unowned legacy config in one locked transaction."""
    del payload  # Literal[True] is the required explicit confirmation marker.
    legacy, credential, existing_settings, claim = await _legacy_claim_state(session, current.id, lock=True)
    if legacy is None or credential is None:
        raise HTTPException(409, "没有可认领的旧 Agent 配置")
    if claim is not None:
        raise HTTPException(409, "旧 Agent 配置已被认领")
    if existing_settings is not None:
        raise HTTPException(409, "当前用户已有 Agent 配置，不能覆盖")
    if credential.platform_user_id is not None:
        raise HTTPException(409, "旧 Credential 已有归属，不能认领")
    if not credential.enabled or not credential.api_key.strip():
        raise HTTPException(409, "旧 Credential 不可用于认领")
    # The business fields are copied, but activation is deliberately reset to a
    # safe state. Claiming never turns on incoming automation by itself.
    setting = AgentUserSettings(
        platform_user_id=current.id,
        enabled=False,
        trigger_mode="manual",
        provider=legacy.provider_preset,
        base_url=legacy.base_url,
        model=legacy.default_model,
        business_prompt=legacy.system_prompt,
        allowed_tools_json=list(legacy.allowed_tools_json or []),
        max_tool_rounds=legacy.max_tool_rounds,
        request_timeout_seconds=legacy.request_timeout_seconds,
        active_credential_id=credential.id,
        settings_version=1,
        updated_by=current.id,
    )
    session.add(setting)
    credential.platform_user_id = current.id
    credential.updated_by = current.id
    await session.flush()
    session.add(AgentLegacyConfigClaim(
        legacy_global_settings_id=legacy.id,
        credential_id=credential.id,
        platform_user_id=current.id,
        settings_id=setting.id,
        settings_version=setting.settings_version,
    ))
    response = {
        "settings_id": setting.id,
        "settings_version": setting.settings_version,
        "credential_id": credential.id,
        "enabled": setting.enabled,
        "trigger_mode": setting.trigger_mode,
    }
    await session.commit()
    return response

@admin_settings_router.get("/credentials", response_model=list[CredentialListItem])
async def list_credentials(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    rows = list((await session.execute(select(AgentProviderCredential).where(
        AgentProviderCredential.platform_user_id == current.id
    ).order_by(AgentProviderCredential.id.asc()))).scalars())
    return [await _credential_item(session, row) for row in rows]

@admin_settings_router.post("/credentials", response_model=CredentialListItem)
async def create_credential(payload: CredentialCreate, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = AgentProviderCredential(platform_user_id=current.id, name=payload.name.strip(), api_key=payload.api_key.strip(), enabled=payload.enabled, created_by=current.id, updated_by=current.id)
    session.add(credential)
    try: await session.flush()
    except Exception: raise HTTPException(409, "凭据名称已存在")
    await session.commit(); await session.refresh(credential)
    return await _credential_item(session, credential)

@admin_settings_router.get("/credentials/{credential_id}", response_model=CredentialDetail)
async def credential_detail(credential_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await _owned_credential(session, credential_id, current.id)
    return await _credential_item(session, credential, True)

@admin_settings_router.put("/credentials/{credential_id}", response_model=CredentialListItem)
async def update_credential(credential_id: int, payload: CredentialUpdate, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await _owned_credential(session, credential_id, current.id)
    if payload.name is not None: credential.name = payload.name.strip()
    if payload.api_key is not None and payload.api_key.strip() and payload.api_key.strip() != credential.api_key:
        credential.api_key = payload.api_key.strip(); credential.credential_version += 1
    if payload.enabled is not None:
        setting = await _current_settings(session, current)
        if not payload.enabled and setting.active_credential_id == credential.id: raise HTTPException(409, "当前生效 Key 不能停用")
        credential.enabled = payload.enabled
    credential.updated_by=current.id
    try: await session.commit()
    except Exception: raise HTTPException(409, "凭据名称已存在")
    await session.refresh(credential); return await _credential_item(session, credential)

@admin_settings_router.delete("/credentials/{credential_id}", status_code=204)
async def delete_credential(credential_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await _owned_credential(session, credential_id, current.id); setting = await _current_settings(session, current)
    if setting.active_credential_id == credential.id: raise HTTPException(409, "当前生效 Key 不能删除")
    referenced = (await session.execute(select(AgentProviderCallLog.id).where(AgentProviderCallLog.credential_id == credential.id).limit(1))).scalar_one_or_none()
    if referenced is not None: raise HTTPException(409, "已有调用记录的 Key 不能删除")
    await session.delete(credential); await session.commit()

@admin_settings_router.post("/credentials/{credential_id}/activate", response_model=CredentialListItem)
async def activate_credential(credential_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await _owned_credential(session, credential_id, current.id)
    if not credential.enabled or not credential.api_key.strip(): raise HTTPException(409, "Key 不可设为生效")
    if credential.last_test_status != "healthy": raise HTTPException(409, "请先完成成功的连接测试")
    setting = await _current_settings(session, current); setting.active_credential_id = credential.id; setting.settings_version += 1; setting.updated_by=current.id
    await session.commit(); return await _credential_item(session, credential)

@admin_settings_router.post("/credentials/{credential_id}/enable", response_model=CredentialListItem)
async def enable_credential(credential_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await update_credential(credential_id, CredentialUpdate(enabled=True), current, session)

@admin_settings_router.post("/credentials/{credential_id}/disable", response_model=CredentialListItem)
async def disable_credential(credential_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await update_credential(credential_id, CredentialUpdate(enabled=False), current, session)

@admin_settings_router.post("/credentials/{credential_id}/test")
async def test_credential(credential_id: int, current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await _owned_credential(session, credential_id, current.id)
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="credential_test")
    success, status, latency_ms, started_at, finished_at = await _test_user_credential(config, credential)
    await _record_credential_health_check(session, config, credential, success=success, started_at=started_at, finished_at=finished_at, latency_ms=latency_ms)
    credential.last_test_status = status
    credential.last_test_at = datetime.now().astimezone()
    if success:
        credential.last_success_at = credential.last_test_at
        credential.last_error_summary = None
    else:
        credential.last_error_summary = "connection_test_failed"
    await session.commit()
    return {"success": success, "status": status, "latency_ms": latency_ms}


@admin_settings_router.get("", response_model=AgentSettingsAdminResponse)
async def get_agent_settings(
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentSettingsAdminResponse:
    setting = await _current_settings(session, current)
    await session.commit()
    await session.refresh(setting)
    return _settings_response(setting)

@admin_settings_router.get("/prompt-preview", response_model=PromptCompositionResponse)
async def prompt_preview(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)) -> PromptCompositionResponse:
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="prompt_preview")
    settings = await session.get(AgentUserSettings, config.settings_id)
    business_prompt = str(settings.business_prompt or "")
    return PromptCompositionResponse(
        platform_prompt_version=PLATFORM_PROMPT_VERSION,
        platform_prompt=PLATFORM_BASE_PROMPT,
        safety_registry_version=SAFETY_REGISTRY_VERSION,
        safety_policy_version=config.safety_policy_version,
        safety_policy_hash=config.safety_policy_hash,
        dynamic_safety_prompt=render_safety_policy_prompt(config.safety_rules),
        dynamic_rules=safety_rule_prompt_projection(config.safety_rules),
        business_prompt=business_prompt,
        business_prompt_version=int(settings.prompt_version),
        effective_prompt=config.effective_prompt,
        effective_prompt_hash=config.effective_prompt_hash,
        settings_version=config.settings_version,
        duplicate_markers=business_prompt_duplicate_markers(),
        duplicate_warnings=business_prompt_duplicate_warnings(business_prompt),
    )


@admin_settings_router.get("/business-prompt-template")
async def business_prompt_template(current: User = Depends(deps.get_current_active_user)):
    del current
    return {"template": RECOMMENDED_BUSINESS_PROMPT, "template_version": "customer-ready-v3"}


@admin_settings_router.put("", response_model=AgentSettingsAdminResponse)
async def update_agent_settings(
    payload: AgentSettingsUpdate,
    current_admin: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentSettingsAdminResponse:
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=422, detail="请至少提交一项 Agent 设置")
    setting = await _current_settings(session, current_admin)
    mapping = {"provider_preset": "provider", "default_model": "model", "system_prompt": "business_prompt"}
    ignored = {"thinking_enabled", "reasoning_effort", "reply_mode"}
    changed = False
    prompt_changed = False
    for key, value in update_data.items():
        if key in ignored:
            continue
        field = mapping.get(key, key)
        if key == "allowed_tools":
            field, value = "allowed_tools_json", value
        if getattr(setting, field) != value:
            setattr(setting, field, value)
            changed = True
            prompt_changed = prompt_changed or field == "business_prompt"
    if changed:
        setting.settings_version += 1
        if prompt_changed:
            setting.prompt_version += 1
        setting.updated_by = current_admin.id
    await session.flush()
    await session.commit()
    await session.refresh(setting)
    return _settings_response(setting)


@admin_settings_router.post("/test", response_model=ApiResponse)
async def test_agent_settings(
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> ApiResponse:
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="settings_test")
    if config.credential is None:
        return ApiResponse(success=False, message="尚未配置当前用户的 DeepSeek Key", data={"status": "unconfigured"})
    credential = await _owned_credential(session, config.credential_id, current.id)
    success, status, latency_ms, started_at, finished_at = await _test_user_credential(config, credential)
    await _record_credential_health_check(session, config, credential, success=success, started_at=started_at, finished_at=finished_at, latency_ms=latency_ms)
    await session.commit()
    return ApiResponse(
        success=success,
        message="DeepSeek 连接测试成功" if success else "DeepSeek 尚不可用",
        data={"status": status, "latency_ms": latency_ms},
    )


@admin_settings_router.post("/product-intelligence/test", response_model=ApiResponse)
async def test_product_intelligence_settings(
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> ApiResponse:
    """Probe only the authenticated user's configured product service.

    This deliberately never resolves or calls a Provider Credential.  The
    upstream body is consumed by ``ProductIntelligenceService`` but never
    persisted or returned to the operator.
    """
    setting = await _current_settings(session, current)
    started_at = datetime.now().astimezone()
    started = time.perf_counter()
    success = False
    error_code: str | None = None
    try:
        config = await AgentUserConfigResolver(session).resolve(
            current.id, request_source="product_intelligence_test",
        )
        if not config.product_intelligence_enabled:
            raise ProductIntelligenceError("product_not_configured")
        await ProductIntelligenceService(
            base_url=config.product_intelligence_base_url,
            # An explicit empty key prevents a process-level legacy key from
            # leaking into this user's test.
            api_key="",
            timeout_seconds=config.product_timeout_seconds,
            retry_policy=config.product_retry_policy,
            max_grounded_products=config.max_grounded_products,
        ).health()
        success = True
    except AgentConfigResolutionError as exc:
        error_code = normalize_product_intelligence_error_code(str(exc)) or "product_intelligence_invalid_configuration"
    except ProductIntelligenceError as exc:
        error_code = exc.code

    latency_ms = round((time.perf_counter() - started) * 1000)
    setting.product_last_test_status = "healthy" if success else (
        "unconfigured" if error_code == "product_not_configured" else "unavailable"
    )
    setting.product_last_test_at = started_at
    setting.product_last_test_latency_ms = latency_ms
    setting.product_last_test_error_code = error_code
    await session.commit()
    error = product_intelligence_error_contract(error_code)
    return ApiResponse(
        success=success,
        message="商品服务连接测试成功" if success else (error["message"] if error else "商品服务连接测试失败"),
        data={
            "status": setting.product_last_test_status,
            "latency_ms": latency_ms,
            "error": error,
        },
    )


@admin_observability_router.get("/metrics", response_model=AgentObservabilityMetricsResponse)
async def get_agent_observability_metrics(
    range: Literal["24h", "7d", "30d"] = Query("24h"),
    credential_id: int | None = Query(None, ge=1),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentObservabilityMetricsResponse:
    return await AgentObservabilityService(session).metrics(range, current.id, credential_id)


@admin_observability_router.get("/failures", response_model=list[AgentProviderFailureResponse])
async def get_agent_observability_failures(
    limit: int = Query(50, ge=1, le=100),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> list[AgentProviderFailureResponse]:
    return await AgentObservabilityService(session).failures(current.id, limit)


def _page_offset(page: int, page_size: int) -> int:
    return (page - 1) * page_size


@admin_observability_router.get("/runs", response_model=AgentRunLogPageResponse)
async def get_agent_runs(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), status: str | None = Query(None, max_length=32), model: str | None = Query(None, max_length=120), source: Literal["message", "debug_console"] | None = None, start_time: datetime | None = None, end_time: datetime | None = None, q: str | None = Query(None, max_length=160),
    current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRunLogPageResponse:
    conditions = [AgentRun.platform_user_id == current.id]
    if status: conditions.append(AgentRun.status == status)
    if model: conditions.append(AgentRun.model == model)
    if source: conditions.append(AgentRun.run_source == source)
    if start_time: conditions.append(AgentRun.created_at >= start_time)
    if end_time: conditions.append(AgentRun.created_at <= end_time)
    if q and q.strip():
        term = q.strip()
        if term.startswith("#") and term[1:].isdigit():
            conditions.append(AgentRun.id == int(term[1:]))
        else:
            pattern = f"%{term}%"
            conversation_ids = select(AgentConversation.id).where(AgentConversation.chat_id.ilike(pattern))
            matches = [AgentRun.source_message_id.ilike(pattern), AgentRun.error_code.ilike(pattern), AgentRun.model.ilike(pattern), AgentRun.conversation_id.in_(conversation_ids)]
            if term.isdigit():
                matches.append(AgentRun.id == int(term))
            conditions.append(or_(*matches))
    total = (await session.execute(select(func.count()).select_from(AgentRun).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentRun).where(*conditions).order_by(AgentRun.created_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    conversation_ids = {row.conversation_id for row in rows if row.run_source == "debug_console"}
    conversations = {row.id: row for row in (await session.execute(select(AgentConversation).where(AgentConversation.id.in_(conversation_ids)))).scalars()} if conversation_ids else {}
    items = []
    for row in rows:
        item = AgentRunLogResponse.model_validate(row, from_attributes=True)
        conversation = conversations.get(row.conversation_id)
        items.append(item.model_copy(update={"debug_session_id": conversation.chat_id if conversation and conversation.cookie_id.startswith("debug:") else None}))
    return AgentRunLogPageResponse(page=page, page_size=page_size, total=total, items=items)


@admin_observability_router.get("/provider-calls", response_model=AgentProviderCallLogPageResponse)
async def get_agent_provider_calls(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), model: str | None = Query(None, max_length=120), credential_id: int | None = Query(None, ge=1), source: Literal["agent_completion", "debug_agent"] | None = None, run_source: Literal["message", "debug_console"] | None = None, status: Literal["success", "failed"] | None = None, start_time: datetime | None = None, end_time: datetime | None = None, q: str | None = Query(None, max_length=160),
    current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentProviderCallLogPageResponse:
    conditions = [AgentProviderCallLog.platform_user_id == current.id]
    if model: conditions.append(AgentProviderCallLog.model == model)
    if credential_id: conditions.append(AgentProviderCallLog.credential_id == credential_id)
    if source: conditions.append(AgentProviderCallLog.request_type == source)
    if run_source:
        conditions.append(AgentProviderCallLog.agent_run_id.in_(select(AgentRun.id).where(AgentRun.platform_user_id == current.id, AgentRun.run_source == run_source)))
    if status: conditions.append(AgentProviderCallLog.success.is_(status == "success"))
    if start_time: conditions.append(AgentProviderCallLog.started_at >= start_time)
    if end_time: conditions.append(AgentProviderCallLog.started_at <= end_time)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        matches = [AgentProviderCallLog.phase.ilike(pattern), AgentProviderCallLog.model.ilike(pattern), AgentProviderCallLog.error_code.ilike(pattern)]
        if q.strip().isdigit():
            matches.append(AgentProviderCallLog.agent_run_id == int(q.strip()))
        conditions.append(or_(*matches))
    total = (await session.execute(select(func.count()).select_from(AgentProviderCallLog).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentProviderCallLog).where(*conditions).order_by(AgentProviderCallLog.started_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    run_ids = {row.agent_run_id for row in rows if row.agent_run_id is not None}
    runs = {row.id: row for row in (await session.execute(select(AgentRun).where(AgentRun.id.in_(run_ids), AgentRun.platform_user_id == current.id))).scalars()} if run_ids else {}
    conversation_ids = {row.conversation_id for row in runs.values()}
    conversations = {row.id: row for row in (await session.execute(select(AgentConversation).where(AgentConversation.id.in_(conversation_ids)))).scalars()} if conversation_ids else {}
    items = []
    for row in rows:
        run = runs.get(row.agent_run_id)
        conversation = conversations.get(run.conversation_id) if run else None
        items.append(AgentProviderCallLogResponse.model_validate(row, from_attributes=True).model_copy(update={
            "conversation_id": run.conversation_id if run else None,
            "debug_session_id": conversation.chat_id if conversation and conversation.cookie_id.startswith("debug:") else None,
        }))
    return AgentProviderCallLogPageResponse(page=page, page_size=page_size, total=total, items=items)


@admin_observability_router.get("/tool-calls", response_model=AgentToolCallLogPageResponse)
async def get_agent_tool_calls(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), tool_name: str | None = Query(None, max_length=80), source: Literal["message", "debug_console"] | None = None, status: Literal["success", "failed"] | None = None, start_time: datetime | None = None, end_time: datetime | None = None,
    current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentToolCallLogPageResponse:
    conditions = [AgentRun.platform_user_id == current.id]
    if tool_name: conditions.append(AgentToolCall.tool_name == tool_name)
    if status: conditions.append(AgentToolCall.success.is_(status == "success"))
    if start_time: conditions.append(AgentToolCall.created_at >= start_time)
    if end_time: conditions.append(AgentToolCall.created_at <= end_time)
    statement = select(AgentToolCall).join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id)
    if source: conditions.append(AgentRun.run_source == source)
    total = (await session.execute(select(func.count()).select_from(AgentToolCall).join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id).where(*conditions))).scalar_one()
    rows = (await session.execute(statement.where(*conditions).order_by(AgentToolCall.created_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    run_ids = {row.agent_run_id for row in rows}
    runs = {row.id: row for row in (await session.execute(select(AgentRun).where(AgentRun.id.in_(run_ids), AgentRun.platform_user_id == current.id))).scalars()}
    conversation_ids = {row.conversation_id for row in runs.values()}
    conversations = {row.id: row for row in (await session.execute(select(AgentConversation).where(AgentConversation.id.in_(conversation_ids)))).scalars()} if conversation_ids else {}
    definitions = (await session.execute(
        select(AgentToolDefinition.stable_tool_name, AgentToolGroup.name)
        .join(AgentToolGroup, AgentToolGroup.id == AgentToolDefinition.group_id)
        .where(AgentToolGroup.platform_user_id == current.id, AgentToolGroup.active.is_(True))
    )).all()
    tool_groups = {tool_name: group_name for tool_name, group_name in definitions}
    items = []
    for row in rows:
        run = runs.get(row.agent_run_id)
        conversation = conversations.get(run.conversation_id) if run else None
        summary = row.result_summary_json if isinstance(row.result_summary_json, dict) else {}
        result_count = summary.get("result_count")
        if not isinstance(result_count, int):
            products = summary.get("products")
            result_count = len(products) if isinstance(products, list) else None
        items.append(AgentToolCallLogResponse.model_validate(row, from_attributes=True).model_copy(update={
            "conversation_id": run.conversation_id if run else None,
            "debug_session_id": conversation.chat_id if conversation and conversation.cookie_id.startswith("debug:") else None,
            "tool_group": tool_groups.get(row.tool_name, "销售策略" if row.tool_name == "pricing.propose_quote" else None),
            "result_count": result_count,
        }))
    return AgentToolCallLogPageResponse(page=page, page_size=page_size, total=total, items=items)


@status_router.get("/status", response_model=AgentRuntimeStatusResponse)
async def get_agent_status(
    current: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRuntimeStatusResponse:
    """普通用户安全状态：没有 Key、提示词、内部错误或上游响应。"""
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="status")
    configured = bool(config.credential)
    return AgentRuntimeStatusResponse(
        enabled=config.enabled, configured=configured,
        available=config.enabled and configured,
        health_status="disabled" if not config.enabled else ("unknown" if configured else "unconfigured"),
        default_model=config.model,
        trigger_mode=config.trigger_mode,
    )

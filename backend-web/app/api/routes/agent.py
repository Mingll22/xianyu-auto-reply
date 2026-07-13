"""管理员全局 Agent 配置与可观测性 API。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
import time
from types import SimpleNamespace

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models import AgentGlobalSettings, AgentLegacyConfigClaim, AgentProviderCallLog, AgentProviderCredential, AgentRun, AgentToolCall, AgentUserSettings, User
from common.schemas.agent_credentials import CredentialCreate, CredentialDetail, CredentialListItem, CredentialUpdate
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
from common.agent.prompts import PLATFORM_SAFETY_PROMPT
from common.agent.product_tools import safe_historical_debug_message_content, safe_historical_product_projection
from common.agent.runtime import AgentRuntime
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService, product_intelligence_error_contract
from common.models import AgentConversation, AgentConversationMessage
from pydantic import BaseModel, Field
import uuid
from common.services.agent_global_service import AgentObservabilityService, AgentProviderCallRecorder
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver
from common.services.product_intelligence_service import normalize_product_intelligence_error_code
from app.services.agent_execution_steps import build_execution_steps

admin_settings_router = APIRouter(prefix="/agent-settings", tags=["Agent设置"])
admin_observability_router = APIRouter(prefix="/agent-observability", tags=["Agent可观测性"])
status_router = APIRouter(prefix="/agent", tags=["Agent状态"])
debug_router = APIRouter(prefix="/agent-debug", tags=["Agent调试台"])


class DebugRunPayload(BaseModel):
    # UUID 是调试会话的唯一公开标识，禁止把任意字符串当作会话 key 使用。
    session_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=1000)
    item_id: str | None = Field(default=None, max_length=80)


class LegacyConfigClaimPayload(BaseModel):
    confirm: Literal[True]


_TRACE_EXTRA_FIELDS = frozenset({
    "history_message_count", "item_attached", "allowed_tool_count",
    "provider_call_index", "model", "finish_reason", "prompt_tokens",
    "completion_tokens", "total_tokens", "success", "http_status",
    "tool_name", "arguments_summary", "result_count", "error_code",
    "error",
    "sequence_no", "credential_name", "credential_version",
    "query", "products",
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
        "provider_request_failed": ("Provider 请求失败", True, "请稍后重试；如持续发生，请检查 Provider 服务状态。", "Provider 请求未能完成。"),
        "provider_http_error": ("Provider 服务返回异常", True, "请稍后重试；如持续发生，请检查 Provider 服务状态。", "Provider 返回了非成功状态。"),
        "agent_timeout": ("Agent 运行超时", True, "请稍后重试；如持续发生，请检查运行超时设置。", "运行在限定时间内未完成。"),
        "agent_no_active_credential": ("未配置可用凭据", False, "请在 Agent 设置中配置并启用当前用户的凭据。", "当前用户没有可用于调用 Provider 的凭据。"),
    }
    message, retryable, action, safe_detail = provider_errors.get(normalized, ("Agent 运行失败", False, "请查看本次运行的安全诊断信息。", "系统未能识别具体失败类型。"))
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


@debug_router.get("/sessions")
async def list_debug_sessions(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=50), query: str | None = Query(None, max_length=100), status: str | None = Query(None, max_length=32),
    current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
):
    first_user = select(AgentConversationMessage.content).where(AgentConversationMessage.conversation_id == AgentConversation.id, AgentConversationMessage.role == "user").order_by(AgentConversationMessage.created_at.asc()).limit(1).scalar_subquery()
    last_message = select(AgentConversationMessage.content).where(AgentConversationMessage.conversation_id == AgentConversation.id).order_by(AgentConversationMessage.created_at.desc()).limit(1).scalar_subquery()
    message_count = select(func.count()).select_from(AgentConversationMessage).where(AgentConversationMessage.conversation_id == AgentConversation.id).scalar_subquery()
    run_count = select(func.count()).select_from(AgentRun).where(AgentRun.conversation_id == AgentConversation.id, AgentRun.run_source == "debug_console").scalar_subquery()
    last_run_status = select(AgentRun.status).where(AgentRun.conversation_id == AgentConversation.id, AgentRun.run_source == "debug_console").order_by(AgentRun.created_at.desc()).limit(1).scalar_subquery()
    last_active = select(func.max(AgentConversationMessage.created_at)).where(AgentConversationMessage.conversation_id == AgentConversation.id).scalar_subquery()
    conditions = _debug_conversation_conditions(current.id)
    if query and query.strip():
        pattern = f"%{query.strip()}%"
        matching_message = select(AgentConversationMessage.id).where(AgentConversationMessage.conversation_id == AgentConversation.id, AgentConversationMessage.content.like(pattern)).exists()
        conditions.append(or_(first_user.like(pattern), matching_message))
    if status:
        conditions.append(last_run_status == status)
    statement = select(AgentConversation, first_user.label("first_user"), last_message.label("last_message"), message_count.label("message_count"), run_count.label("run_count"), last_run_status.label("last_run_status"), last_active.label("last_active_at")).where(*conditions)
    total = (await session.execute(select(func.count()).select_from(AgentConversation).where(*conditions))).scalar_one()
    rows = (await session.execute(statement.order_by(last_active.desc(), AgentConversation.created_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": [{"session_id": row.AgentConversation.chat_id, "title": _debug_title(row.first_user), "item_id": row.AgentConversation.item_id or None, "message_count": row.message_count, "run_count": row.run_count, "last_run_status": row.last_run_status, "last_message_preview": _debug_title(row.last_message), "last_active_at": row.last_active_at or row.AgentConversation.created_at, "created_at": row.AgentConversation.created_at} for row in rows], "page": page, "page_size": page_size, "total": total}


async def _build_debug_trace(session: AsyncSession, result) -> list[dict]:
    if not result.run_id:
        error = _safe_error(result.error_code)
        return [_trace_event(1, "run_failed", "failed", error["message"] if error else "Run 失败", error["safe_detail"] if error else "调试任务未执行", result.elapsed_ms, error_code=error["code"] if error else result.error_code, error=error)]
    run = await session.get(AgentRun, result.run_id)
    if run is None:
        return []
    calls = list((await session.execute(select(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id == result.run_id).order_by(AgentProviderCallLog.id.asc()))).scalars())
    tools = list((await session.execute(select(AgentToolCall).where(AgentToolCall.agent_run_id == result.run_id).order_by(AgentToolCall.sequence_no.asc()))).scalars())
    return build_execution_steps(
        run, calls, tools, _safe_error,
        history_message_count=result.history_message_count,
        allowed_tool_count=result.allowed_tool_count,
        item_attached=result.item_attached,
    )


@debug_router.post("/run")
async def run_debug(payload: DebugRunPayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    session_id = str(payload.session_id or uuid.uuid4())
    item = payload.item_id or ""
    existing = await _debug_conversation(session, current.id, session_id)
    if existing and existing.item_id != item:
        raise HTTPException(409, "同一调试会话不能混用不同商品")
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="debug")
    result = await AgentRuntime(session).generate(platform_user_id=current.id, resolved_config=config, cookie_id=f"debug:{current.id}", chat_id=session_id, buyer_id=None, item_id=item, source_message_id=f"debug:{uuid.uuid4().hex}", content=payload.message.strip(), force=True, debug=True)
    trace = await _build_debug_trace(session, result)
    await session.commit()
    return {"session_id":session_id,"run_id":result.run_id,"status":result.status,"reply_text":result.reply_text,"usage":{"provider_calls":result.provider_call_count,"tool_calls":result.tool_call_count,"prompt_tokens":result.prompt_tokens,"completion_tokens":result.completion_tokens,"total_tokens":result.total_tokens,"elapsed_ms":result.elapsed_ms},"trace":trace}


@debug_router.get("/sessions/{session_id}")
async def get_debug_session(session_id: uuid.UUID, page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=50), current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    session_id = str(session_id)
    conversation = await _debug_conversation(session, current.id, session_id)
    if not conversation: raise HTTPException(404,"调试会话不存在")
    message_query = select(AgentConversationMessage).where(AgentConversationMessage.conversation_id == conversation.id)
    total_messages = (await session.execute(select(func.count()).select_from(AgentConversationMessage).where(AgentConversationMessage.conversation_id == conversation.id))).scalar_one()
    rows=list((await session.execute(message_query.order_by(AgentConversationMessage.created_at.desc()).offset((page - 1) * page_size).limit(page_size))).scalars())
    recent_runs=list((await session.execute(select(AgentRun).where(AgentRun.conversation_id==conversation.id).order_by(AgentRun.created_at.desc()).limit(6))).scalars())
    return {"session_id":session_id,"item_id":conversation.item_id or None,"messages":[{"id":x.id,"role":x.role,"content":safe_historical_debug_message_content(x.role, x.content),"agent_run_id":x.agent_run_id,"created_at":x.created_at} for x in reversed(rows)],"page":page,"page_size":page_size,"total_messages":total_messages,"runs":[{"id":run.id,"status":run.status,"run_source":run.run_source,"provider_call_count":run.provider_call_count,"tool_call_count":run.tool_call_count,"total_tokens":run.total_tokens,"created_at":run.created_at} for run in recent_runs]}


@debug_router.get("/sessions/{session_id}/runs")
async def get_debug_session_runs(session_id: uuid.UUID, page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=50), status: str | None = Query(None, max_length=32), current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if not conversation: raise HTTPException(404, "调试会话不存在")
    credential_name = select(AgentProviderCallLog.credential_name_snapshot).where(AgentProviderCallLog.agent_run_id == AgentRun.id).order_by(AgentProviderCallLog.id.asc()).limit(1).scalar_subquery()
    credential_id = select(AgentProviderCallLog.credential_id).where(AgentProviderCallLog.agent_run_id == AgentRun.id).order_by(AgentProviderCallLog.id.asc()).limit(1).scalar_subquery()
    conditions = [AgentRun.conversation_id == conversation.id, AgentRun.run_source == "debug_console"]
    if status: conditions.append(AgentRun.status == status)
    total = (await session.execute(select(func.count()).select_from(AgentRun).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentRun, credential_id.label("credential_id"), credential_name.label("credential_name")).where(*conditions).order_by(AgentRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": [{"run_id":row.AgentRun.id,"status":row.AgentRun.status,"source_message_id":row.AgentRun.source_message_id,"model":row.AgentRun.model,"credential_id":row.credential_id,"credential_name":row.credential_name,"credential_version":row.AgentRun.credential_version,"provider_call_count":row.AgentRun.provider_call_count,"tool_call_count":row.AgentRun.tool_call_count,"prompt_tokens":row.AgentRun.prompt_tokens,"completion_tokens":row.AgentRun.completion_tokens,"total_tokens":row.AgentRun.total_tokens,"final_reply":row.AgentRun.final_reply,"error_code":(_safe_error(row.AgentRun.error_code) or {}).get("code", row.AgentRun.error_code),"error":_safe_error(row.AgentRun.error_code),"error_message_summary":row.AgentRun.error_message_summary,"started_at":row.AgentRun.started_at,"finished_at":row.AgentRun.finished_at,"created_at":row.AgentRun.created_at} for row in rows],"page":page,"page_size":page_size,"total":total}


@debug_router.get("/runs/{run_id}/trace")
async def get_debug_run_trace(run_id: int, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    run = (await session.execute(select(AgentRun).join(AgentConversation, AgentConversation.id == AgentRun.conversation_id).where(AgentRun.id == run_id, AgentRun.run_source == "debug_console", *_debug_conversation_conditions(current.id)))).scalar_one_or_none()
    if not run: raise HTTPException(404, "调试 Run 不存在")
    providers = list((await session.execute(select(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id == run.id).order_by(AgentProviderCallLog.id.asc()))).scalars())
    tools = list((await session.execute(select(AgentToolCall).where(AgentToolCall.agent_run_id == run.id).order_by(AgentToolCall.sequence_no.asc()))).scalars())
    credential = providers[0] if providers else None
    trace = build_execution_steps(run, providers, tools, _safe_error)
    error = _safe_error(run.error_code)
    elapsed = round((run.finished_at - run.started_at).total_seconds() * 1000) if run.finished_at and run.started_at else None
    return {"run":{"id":run.id,"status":run.status,"model":run.model,"credential_name":credential.credential_name_snapshot if credential else None,"credential_version":run.credential_version,"provider_call_count":run.provider_call_count,"tool_call_count":run.tool_call_count,"prompt_tokens":run.prompt_tokens,"completion_tokens":run.completion_tokens,"total_tokens":run.total_tokens,"elapsed_ms":elapsed,"final_reply":run.final_reply,"error_code":(error or {}).get("code", run.error_code),"error":error,"error_message_summary":run.error_message_summary},"trace":trace}


@debug_router.delete("/sessions/{session_id}",status_code=204)
async def delete_debug_session(session_id: uuid.UUID, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if not conversation: raise HTTPException(404,"调试会话不存在")
    await session.delete(conversation); await session.commit()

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
        id=setting.id, settings_version=setting.settings_version, enabled=setting.enabled,
        provider_preset=setting.provider, base_url=setting.base_url,
        active_credential_id=setting.active_credential_id, default_model=setting.model,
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
    """Run a bounded /models probe without changing any active credential."""
    started_at = datetime.now().astimezone()
    started = time.perf_counter()
    try:
        timeout = aiohttp.ClientTimeout(total=config.request_timeout_seconds)
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with client.get(
                config.base_url.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {credential.api_key}"},
            ) as response:
                await response.read()
                success = 200 <= response.status < 300
    except (aiohttp.ClientError, TimeoutError):
        success = False
    latency_ms = round((time.perf_counter() - started) * 1000)
    return success, "healthy" if success else "unavailable", latency_ms, started_at, datetime.now().astimezone()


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

@admin_settings_router.get("/prompt-preview")
async def prompt_preview(current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    config = await AgentUserConfigResolver(session).resolve(current.id, request_source="prompt_preview")
    return {"platform_prompt": PLATFORM_SAFETY_PROMPT, "effective_prompt": config.effective_prompt}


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
    for key, value in update_data.items():
        if key in ignored:
            continue
        field = mapping.get(key, key)
        if key == "allowed_tools":
            field, value = "allowed_tools_json", value
        if getattr(setting, field) != value:
            setattr(setting, field, value)
            changed = True
    if changed:
        setting.settings_version += 1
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
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentObservabilityMetricsResponse:
    return await AgentObservabilityService(session).metrics(range, credential_id)


@admin_observability_router.get("/failures", response_model=list[AgentProviderFailureResponse])
async def get_agent_observability_failures(
    limit: int = Query(50, ge=1, le=100),
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> list[AgentProviderFailureResponse]:
    return await AgentObservabilityService(session).failures(limit)


def _page_offset(page: int, page_size: int) -> int:
    return (page - 1) * page_size


@admin_observability_router.get("/runs", response_model=AgentRunLogPageResponse)
async def get_agent_runs(
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), status: str | None = Query(None, max_length=32), model: str | None = Query(None, max_length=120), source: Literal["message", "debug_console"] | None = None, start_time: datetime | None = None, end_time: datetime | None = None,
    current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRunLogPageResponse:
    conditions = [AgentRun.platform_user_id == current.id]
    if status: conditions.append(AgentRun.status == status)
    if model: conditions.append(AgentRun.model == model)
    if source: conditions.append(AgentRun.run_source == source)
    if start_time: conditions.append(AgentRun.created_at >= start_time)
    if end_time: conditions.append(AgentRun.created_at <= end_time)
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
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), model: str | None = Query(None, max_length=120), credential_id: int | None = Query(None, ge=1), source: Literal["agent_completion", "debug_agent"] | None = None, start_time: datetime | None = None, end_time: datetime | None = None,
    current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentProviderCallLogPageResponse:
    conditions = [AgentProviderCallLog.platform_user_id == current.id]
    if model: conditions.append(AgentProviderCallLog.model == model)
    if credential_id: conditions.append(AgentProviderCallLog.credential_id == credential_id)
    if source: conditions.append(AgentProviderCallLog.request_type == source)
    if start_time: conditions.append(AgentProviderCallLog.started_at >= start_time)
    if end_time: conditions.append(AgentProviderCallLog.started_at <= end_time)
    total = (await session.execute(select(func.count()).select_from(AgentProviderCallLog).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentProviderCallLog).where(*conditions).order_by(AgentProviderCallLog.started_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    return AgentProviderCallLogPageResponse(page=page, page_size=page_size, total=total, items=[AgentProviderCallLogResponse.model_validate(row, from_attributes=True) for row in rows])


@admin_observability_router.get("/tool-calls", response_model=AgentToolCallLogPageResponse)
async def get_agent_tool_calls(
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), tool_name: str | None = Query(None, max_length=80), source: Literal["message", "debug_console"] | None = None, start_time: datetime | None = None, end_time: datetime | None = None,
    current: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentToolCallLogPageResponse:
    conditions = [AgentRun.platform_user_id == current.id]
    if tool_name: conditions.append(AgentToolCall.tool_name == tool_name)
    if start_time: conditions.append(AgentToolCall.created_at >= start_time)
    if end_time: conditions.append(AgentToolCall.created_at <= end_time)
    statement = select(AgentToolCall).join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id)
    if source: conditions.append(AgentRun.run_source == source)
    total = (await session.execute(select(func.count()).select_from(AgentToolCall).join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id).where(*conditions))).scalar_one()
    rows = (await session.execute(statement.where(*conditions).order_by(AgentToolCall.created_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    return AgentToolCallLogPageResponse(page=page, page_size=page_size, total=total, items=[AgentToolCallLogResponse.model_validate(row, from_attributes=True) for row in rows])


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

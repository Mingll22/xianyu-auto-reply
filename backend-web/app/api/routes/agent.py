"""管理员全局 Agent 配置与可观测性 API。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models import AgentGlobalSettings, AgentProviderCallLog, AgentProviderCredential, AgentRun, AgentToolCall, User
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
from common.agent.prompts import PLATFORM_SAFETY_PROMPT, build_effective_system_prompt
from common.agent.runtime import AgentRuntime
from pydantic import BaseModel, Field
import uuid
from common.services.agent_global_service import (
    AgentGlobalSettingsService,
    AgentHealthService,
    AgentObservabilityService,
    resolve_active_agent_credential,
    get_agent_public_status,
)

admin_settings_router = APIRouter(prefix="/agent-settings", tags=["Agent设置"])
admin_observability_router = APIRouter(prefix="/agent-observability", tags=["Agent可观测性"])
status_router = APIRouter(prefix="/agent", tags=["Agent状态"])
debug_router = APIRouter(prefix="/agent-debug", tags=["Agent调试台"])
class DebugRunPayload(BaseModel):
    session_id: str | None = None
    message: str = Field(min_length=1, max_length=1000)
    item_id: str | None = Field(default=None, max_length=80)
@debug_router.post("/run")
async def run_debug(payload: DebugRunPayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    session_id = payload.session_id or str(uuid.uuid4())
    item = payload.item_id or ""
    result = await AgentRuntime(session).generate(cookie_id=f"debug:{current.id}", chat_id=session_id, buyer_id=None, item_id=item, source_message_id=f"debug:{uuid.uuid4().hex}", content=payload.message.strip(), force=True, debug=True)
    await session.commit()
    return {"session_id":session_id,"run_id":result.run_id,"status":result.status,"reply_text":result.reply_text,"usage":{"provider_calls":result.provider_call_count,"tool_calls":result.tool_call_count,"prompt_tokens":result.prompt_tokens,"completion_tokens":result.completion_tokens,"total_tokens":result.total_tokens}}

def _masked(key: str) -> str:
    return "****" if len(key) < 5 else f"{key[:3]}****{key[-4:]}"
async def _credential_item(session: AsyncSession, credential: AgentProviderCredential, detail: bool = False):
    setting = await AgentGlobalSettingsService(session).get_or_create()
    data = dict(id=credential.id,name=credential.name,masked_key=_masked(credential.api_key),enabled=credential.enabled,active=setting.active_credential_id == credential.id,credential_version=credential.credential_version,last_test_status=credential.last_test_status,last_test_at=credential.last_test_at,last_success_at=credential.last_success_at)
    return CredentialDetail(**data, api_key=credential.api_key) if detail else CredentialListItem(**data)

@admin_settings_router.get("/credentials", response_model=list[CredentialListItem])
async def list_credentials(_: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    rows = list((await session.execute(select(AgentProviderCredential).order_by(AgentProviderCredential.id.asc()))).scalars())
    return [await _credential_item(session, row) for row in rows]

@admin_settings_router.post("/credentials", response_model=CredentialListItem)
async def create_credential(payload: CredentialCreate, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = AgentProviderCredential(name=payload.name.strip(), api_key=payload.api_key.strip(), enabled=payload.enabled, created_by=current.id, updated_by=current.id)
    session.add(credential)
    try: await session.flush()
    except Exception: raise HTTPException(409, "凭据名称已存在")
    await session.commit(); await session.refresh(credential)
    return await _credential_item(session, credential)

@admin_settings_router.get("/credentials/{credential_id}", response_model=CredentialDetail)
async def credential_detail(credential_id: int, _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await session.get(AgentProviderCredential, credential_id)
    if not credential: raise HTTPException(404, "凭据不存在")
    return await _credential_item(session, credential, True)

@admin_settings_router.put("/credentials/{credential_id}", response_model=CredentialListItem)
async def update_credential(credential_id: int, payload: CredentialUpdate, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await session.get(AgentProviderCredential, credential_id)
    if not credential: raise HTTPException(404, "凭据不存在")
    if payload.name is not None: credential.name = payload.name.strip()
    if payload.api_key is not None and payload.api_key.strip() and payload.api_key.strip() != credential.api_key:
        credential.api_key = payload.api_key.strip(); credential.credential_version += 1
    if payload.enabled is not None:
        setting = await AgentGlobalSettingsService(session).get_or_create()
        if not payload.enabled and setting.active_credential_id == credential.id: raise HTTPException(409, "当前生效 Key 不能停用")
        credential.enabled = payload.enabled
    credential.updated_by=current.id
    try: await session.commit()
    except Exception: raise HTTPException(409, "凭据名称已存在")
    await session.refresh(credential); return await _credential_item(session, credential)

@admin_settings_router.delete("/credentials/{credential_id}", status_code=204)
async def delete_credential(credential_id: int, _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await session.get(AgentProviderCredential, credential_id); setting = await AgentGlobalSettingsService(session).get_or_create()
    if not credential: raise HTTPException(404, "凭据不存在")
    if setting.active_credential_id == credential.id: raise HTTPException(409, "当前生效 Key 不能删除")
    referenced = (await session.execute(select(AgentProviderCallLog.id).where(AgentProviderCallLog.credential_id == credential.id).limit(1))).scalar_one_or_none()
    if referenced is not None: raise HTTPException(409, "已有调用记录的 Key 不能删除")
    await session.delete(credential); await session.commit()

@admin_settings_router.post("/credentials/{credential_id}/activate", response_model=CredentialListItem)
async def activate_credential(credential_id: int, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await session.get(AgentProviderCredential, credential_id)
    if not credential or not credential.enabled or not credential.api_key.strip(): raise HTTPException(409, "Key 不可设为生效")
    setting = await AgentGlobalSettingsService(session).get_or_create(); setting.active_credential_id = credential.id; setting.updated_by=current.id
    await session.commit(); return await _credential_item(session, credential)

@admin_settings_router.post("/credentials/{credential_id}/enable", response_model=CredentialListItem)
async def enable_credential(credential_id: int, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await update_credential(credential_id, CredentialUpdate(enabled=True), current, session)

@admin_settings_router.post("/credentials/{credential_id}/disable", response_model=CredentialListItem)
async def disable_credential(credential_id: int, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await update_credential(credential_id, CredentialUpdate(enabled=False), current, session)

@admin_settings_router.post("/credentials/{credential_id}/test")
async def test_credential(credential_id: int, _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    credential = await session.get(AgentProviderCredential, credential_id)
    if not credential: raise HTTPException(404, "凭据不存在")
    setting = await AgentGlobalSettingsService(session).get_or_create()
    previous = setting.active_credential_id
    # 手动测试非生效 Key：只更新凭据自身，不改变全局 active 指针。
    setting.active_credential_id = credential.id
    check = await AgentHealthService(session).test_deepseek(setting, check_type="manual_test")
    setting.active_credential_id = previous
    credential.last_test_status = check.status; credential.last_test_at = check.checked_at
    if check.success: credential.last_success_at = check.checked_at; credential.last_error_summary = None
    else: credential.last_error_summary = check.error_message_summary
    await session.commit()
    return {"success": check.success, "status": check.status, "latency_ms": check.latency_ms}


@admin_settings_router.get("", response_model=AgentSettingsAdminResponse)
async def get_agent_settings(
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentSettingsAdminResponse:
    """仅管理员可读取完整 Key；此路由不能复用普通系统设置接口。"""
    service = AgentGlobalSettingsService(session)
    setting = await service.get_or_create()
    return service.to_admin_response(setting)

@admin_settings_router.get("/prompt-preview")
async def prompt_preview(_: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    setting = await AgentGlobalSettingsService(session).get_or_create()
    return {"platform_prompt": PLATFORM_SAFETY_PROMPT, "effective_prompt": build_effective_system_prompt(setting.system_prompt)}


@admin_settings_router.put("", response_model=AgentSettingsAdminResponse)
async def update_agent_settings(
    payload: AgentSettingsUpdate,
    current_admin: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentSettingsAdminResponse:
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=422, detail="请至少提交一项 Agent 设置")
    service = AgentGlobalSettingsService(session)
    setting, key_changed = await service.update(update_data, current_admin.id)
    await session.commit()
    await session.refresh(setting)

    # 凭据变更后立即进行一次轻量 /models 检查；无 Key 时只记录 unconfigured，绝不发 HTTP。
    if key_changed:
        await AgentHealthService(session).test_deepseek(setting, check_type="manual_test")
        await session.commit()
        await session.refresh(setting)
    return service.to_admin_response(setting)


@admin_settings_router.post("/test", response_model=ApiResponse)
async def test_agent_settings(
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> ApiResponse:
    setting = await AgentGlobalSettingsService(session).get_or_create()
    check = await AgentHealthService(session).test_deepseek(setting, check_type="manual_test")
    await session.commit()
    if check.success:
        return ApiResponse(success=True, message="DeepSeek 连接测试成功", data={"status": check.status, "latency_ms": check.latency_ms})
    return ApiResponse(
        success=False,
        message="DeepSeek 尚不可用" if check.status != "unconfigured" else "尚未配置 DeepSeek Key",
        data={"status": check.status, "http_status": check.http_status},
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
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), status: str | None = Query(None, max_length=32), model: str | None = Query(None, max_length=120), start_time: datetime | None = None, end_time: datetime | None = None,
    _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRunLogPageResponse:
    conditions = [AgentRun.status == status] if status else []
    if model: conditions.append(AgentRun.model == model)
    if start_time: conditions.append(AgentRun.created_at >= start_time)
    if end_time: conditions.append(AgentRun.created_at <= end_time)
    total = (await session.execute(select(func.count()).select_from(AgentRun).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentRun).where(*conditions).order_by(AgentRun.created_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    return AgentRunLogPageResponse(page=page, page_size=page_size, total=total, items=[AgentRunLogResponse.model_validate(row, from_attributes=True) for row in rows])


@admin_observability_router.get("/provider-calls", response_model=AgentProviderCallLogPageResponse)
async def get_agent_provider_calls(
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), model: str | None = Query(None, max_length=120), credential_id: int | None = Query(None, ge=1), start_time: datetime | None = None, end_time: datetime | None = None,
    _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentProviderCallLogPageResponse:
    conditions = [AgentProviderCallLog.model == model] if model else []
    if credential_id: conditions.append(AgentProviderCallLog.credential_id == credential_id)
    if start_time: conditions.append(AgentProviderCallLog.started_at >= start_time)
    if end_time: conditions.append(AgentProviderCallLog.started_at <= end_time)
    total = (await session.execute(select(func.count()).select_from(AgentProviderCallLog).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentProviderCallLog).where(*conditions).order_by(AgentProviderCallLog.started_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    return AgentProviderCallLogPageResponse(page=page, page_size=page_size, total=total, items=[AgentProviderCallLogResponse.model_validate(row, from_attributes=True) for row in rows])


@admin_observability_router.get("/tool-calls", response_model=AgentToolCallLogPageResponse)
async def get_agent_tool_calls(
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), tool_name: str | None = Query(None, max_length=80), start_time: datetime | None = None, end_time: datetime | None = None,
    _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentToolCallLogPageResponse:
    conditions = [AgentToolCall.tool_name == tool_name] if tool_name else []
    if start_time: conditions.append(AgentToolCall.created_at >= start_time)
    if end_time: conditions.append(AgentToolCall.created_at <= end_time)
    total = (await session.execute(select(func.count()).select_from(AgentToolCall).where(*conditions))).scalar_one()
    rows = (await session.execute(select(AgentToolCall).where(*conditions).order_by(AgentToolCall.created_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    return AgentToolCallLogPageResponse(page=page, page_size=page_size, total=total, items=[AgentToolCallLogResponse.model_validate(row, from_attributes=True) for row in rows])


@status_router.get("/status", response_model=AgentRuntimeStatusResponse)
async def get_agent_status(
    _: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRuntimeStatusResponse:
    """普通用户安全状态：没有 Key、提示词、内部错误或上游响应。"""
    return await get_agent_public_status(session)

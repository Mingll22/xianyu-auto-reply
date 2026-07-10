"""管理员全局 Agent 配置与可观测性 API。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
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
from common.models import AgentConversation, AgentConversationMessage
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
    # UUID 是调试会话的唯一公开标识，禁止把任意字符串当作会话 key 使用。
    session_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=1000)
    item_id: str | None = Field(default=None, max_length=80)


_TRACE_EXTRA_FIELDS = frozenset({
    "history_message_count", "item_attached", "allowed_tool_count",
    "provider_call_index", "model", "finish_reason", "prompt_tokens",
    "completion_tokens", "total_tokens", "success", "http_status",
    "tool_name", "arguments_summary", "result_count", "error_code",
    "sequence_no", "credential_name", "credential_version",
    "query", "top_matches",
})


def _trace_event(sequence: int, type: str, status: str, title: str, summary: str, latency_ms: int | None = None, **extra: object) -> dict:
    """调试台只返回字段白名单；永不透传异常、请求、响应或工具原始结果。"""
    event = {"sequence": sequence, "type": type, "status": status, "title": title, "summary": summary, "latency_ms": latency_ms, "created_at": datetime.now().astimezone().isoformat()}
    event.update({key: value for key, value in extra.items() if key in _TRACE_EXTRA_FIELDS and value is not None})
    return event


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
    matches = data.get("top_matches")
    safe = []
    if isinstance(matches, list):
        for row in matches[:5]:
            if not isinstance(row, dict):
                continue
            safe.append({key: row.get(key) for key in (
                "product_id", "title", "brand", "category_path", "reference_price", "reported_quantity",
            )})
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
    trace = [_trace_event(1, "preflight", "success" if result.run_id else "failed", "Agent 预检", "已完成本地安全预检；调试模式没有发送权限。", result.elapsed_ms)]
    if not result.run_id:
        trace.append(_trace_event(2, "run_failed", "failed", "Run 失败", result.error_code or "调试任务未执行", result.elapsed_ms))
        return trace
    trace.append(_trace_event(2, "context_built", "success", "上下文构建", "已加载当前调试会话的有限历史。", None, history_message_count=result.history_message_count, item_attached=result.item_attached, allowed_tool_count=result.allowed_tool_count))
    calls = list((await session.execute(select(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id == result.run_id).order_by(AgentProviderCallLog.id.asc()))).scalars())
    sequence = 3
    for index, call in enumerate(calls, 1):
        trace.append(_trace_event(sequence, "provider_call", "success" if call.success else "failed", "Provider 调用", "模型调用完成" if call.success else "模型调用失败", call.latency_ms, provider_call_index=index, model=call.model, finish_reason=call.finish_reason, prompt_tokens=call.prompt_tokens or 0, completion_tokens=call.completion_tokens or 0, total_tokens=call.total_tokens or 0))
        sequence += 1
    tools = list((await session.execute(select(AgentToolCall).where(AgentToolCall.agent_run_id == result.run_id).order_by(AgentToolCall.sequence_no.asc()))).scalars())
    for call in tools:
        summary = call.result_summary_json if isinstance(call.result_summary_json, dict) else {}
        query, top_matches = _safe_product_grounding(summary)
        trace.append(_trace_event(sequence, "tool_call", "success" if call.success else "failed", "商品工具调用", "已校验的只读商品工具调用。", call.latency_ms, tool_name=call.tool_name, arguments_summary="参数已校验（不展示原始参数）", result_count=summary.get("result_count", 0), query=query, top_matches=top_matches, success=call.success, error_code=call.error_code))
        sequence += 1
    valid = result.status == "generated"
    trace.append(_trace_event(sequence, "output_validation", "success" if valid else "failed", "输出校验", "回复文本已通过安全输出校验。" if valid else "回复未通过安全输出校验。", None)); sequence += 1
    trace.append(_trace_event(sequence, "run_completed" if valid else "run_failed", "success" if valid else "failed", "Run 完成" if valid else "Run 失败", "调试结果已生成，未创建待发送草稿。" if valid else (result.error_code or "调试执行失败"), result.elapsed_ms))
    return trace


@debug_router.post("/run")
async def run_debug(payload: DebugRunPayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    session_id = str(payload.session_id or uuid.uuid4())
    item = payload.item_id or ""
    existing = await _debug_conversation(session, current.id, session_id)
    if existing and existing.item_id != item:
        raise HTTPException(409, "同一调试会话不能混用不同商品")
    result = await AgentRuntime(session).generate(cookie_id=f"debug:{current.id}", chat_id=session_id, buyer_id=None, item_id=item, source_message_id=f"debug:{uuid.uuid4().hex}", content=payload.message.strip(), force=True, debug=True)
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
    return {"session_id":session_id,"item_id":conversation.item_id or None,"messages":[{"id":x.id,"role":x.role,"content":x.content,"agent_run_id":x.agent_run_id,"created_at":x.created_at} for x in reversed(rows)],"page":page,"page_size":page_size,"total_messages":total_messages,"runs":[{"id":run.id,"status":run.status,"run_source":run.run_source,"provider_call_count":run.provider_call_count,"tool_call_count":run.tool_call_count,"total_tokens":run.total_tokens,"created_at":run.created_at} for run in recent_runs]}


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
    return {"items": [{"run_id":row.AgentRun.id,"status":row.AgentRun.status,"source_message_id":row.AgentRun.source_message_id,"model":row.AgentRun.model,"credential_id":row.credential_id,"credential_name":row.credential_name,"credential_version":row.AgentRun.credential_version,"provider_call_count":row.AgentRun.provider_call_count,"tool_call_count":row.AgentRun.tool_call_count,"prompt_tokens":row.AgentRun.prompt_tokens,"completion_tokens":row.AgentRun.completion_tokens,"total_tokens":row.AgentRun.total_tokens,"final_reply":row.AgentRun.final_reply,"error_code":row.AgentRun.error_code,"error_message_summary":row.AgentRun.error_message_summary,"started_at":row.AgentRun.started_at,"finished_at":row.AgentRun.finished_at,"created_at":row.AgentRun.created_at} for row in rows],"page":page,"page_size":page_size,"total":total}


@debug_router.get("/runs/{run_id}/trace")
async def get_debug_run_trace(run_id: int, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    run = (await session.execute(select(AgentRun).join(AgentConversation, AgentConversation.id == AgentRun.conversation_id).where(AgentRun.id == run_id, AgentRun.run_source == "debug_console", *_debug_conversation_conditions(current.id)))).scalar_one_or_none()
    if not run: raise HTTPException(404, "调试 Run 不存在")
    providers = list((await session.execute(select(AgentProviderCallLog).where(AgentProviderCallLog.agent_run_id == run.id).order_by(AgentProviderCallLog.id.asc()))).scalars())
    tools = list((await session.execute(select(AgentToolCall).where(AgentToolCall.agent_run_id == run.id).order_by(AgentToolCall.sequence_no.asc()))).scalars())
    credential = providers[0] if providers else None
    trace = [_historical_trace_event(1, "preflight", "success", "Agent 预检", "历史记录未保存完整预检字段。", run.started_at or run.created_at)]
    trace.append(_historical_trace_event(2, "context_built", "success", "上下文构建", "历史记录未保存上下文计数。", run.started_at or run.created_at))
    sequence = 3
    for index, call in enumerate(providers, 1):
        trace.append(_historical_trace_event(sequence, "provider_call", "success" if call.success else "failed", "Provider 调用", "模型调用完成" if call.success else "模型调用失败", call.started_at, call.latency_ms, provider_call_index=index, model=call.model, success=call.success, http_status=call.http_status, finish_reason=call.finish_reason, prompt_tokens=call.prompt_tokens or 0, completion_tokens=call.completion_tokens or 0, total_tokens=call.total_tokens or 0, error_code=call.error_code, credential_name=call.credential_name_snapshot, credential_version=call.credential_version)); sequence += 1
    for call in tools:
        summary = call.result_summary_json if isinstance(call.result_summary_json, dict) else {}
        query, top_matches = _safe_product_grounding(summary)
        trace.append(_historical_trace_event(sequence, "tool_call", "success" if call.success else "failed", "商品工具调用", "历史工具调用（原始参数和结果未保存到响应）。", call.created_at, call.latency_ms, sequence_no=call.sequence_no, tool_name=call.tool_name, arguments_summary="历史记录未展示原始参数", result_count=summary.get("result_count", 0), query=query, top_matches=top_matches, success=call.success, error_code=call.error_code)); sequence += 1
    generated = run.status == "generated"
    trace.append(_historical_trace_event(sequence, "output_validation", "success" if generated else "failed", "输出校验", "回复已通过安全输出校验。" if generated else "回复未生成或未通过安全输出校验。", run.finished_at or run.created_at)); sequence += 1
    trace.append(_historical_trace_event(sequence, "run_completed" if generated else "run_failed", "success" if generated else "failed", "Run 完成" if generated else "Run 失败", "历史调试结果已生成。" if generated else (run.error_code or "历史调试失败"), run.finished_at or run.created_at, None, error_code=run.error_code))
    elapsed = round((run.finished_at - run.started_at).total_seconds() * 1000) if run.finished_at and run.started_at else None
    return {"run":{"id":run.id,"status":run.status,"model":run.model,"credential_name":credential.credential_name_snapshot if credential else None,"credential_version":run.credential_version,"provider_call_count":run.provider_call_count,"tool_call_count":run.tool_call_count,"prompt_tokens":run.prompt_tokens,"completion_tokens":run.completion_tokens,"total_tokens":run.total_tokens,"elapsed_ms":elapsed,"final_reply":run.final_reply,"error_code":run.error_code,"error_message_summary":run.error_message_summary},"trace":trace}


@debug_router.delete("/sessions/{session_id}",status_code=204)
async def delete_debug_session(session_id: uuid.UUID, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    conversation = await _debug_conversation(session, current.id, str(session_id))
    if not conversation: raise HTTPException(404,"调试会话不存在")
    await session.delete(conversation); await session.commit()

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
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), status: str | None = Query(None, max_length=32), model: str | None = Query(None, max_length=120), source: Literal["message", "debug_console"] | None = None, start_time: datetime | None = None, end_time: datetime | None = None,
    _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRunLogPageResponse:
    conditions = [AgentRun.status == status] if status else []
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
    _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentProviderCallLogPageResponse:
    conditions = [AgentProviderCallLog.model == model] if model else []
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
    _: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session),
) -> AgentToolCallLogPageResponse:
    conditions = [AgentToolCall.tool_name == tool_name] if tool_name else []
    if start_time: conditions.append(AgentToolCall.created_at >= start_time)
    if end_time: conditions.append(AgentToolCall.created_at <= end_time)
    statement = select(AgentToolCall).join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id)
    if source: conditions.append(AgentRun.run_source == source)
    total = (await session.execute(select(func.count()).select_from(AgentToolCall).join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id).where(*conditions))).scalar_one()
    rows = (await session.execute(statement.where(*conditions).order_by(AgentToolCall.created_at.desc()).offset(_page_offset(page, page_size)).limit(page_size))).scalars().all()
    return AgentToolCallLogPageResponse(page=page, page_size=page_size, total=total, items=[AgentToolCallLogResponse.model_validate(row, from_attributes=True) for row in rows])


@status_router.get("/status", response_model=AgentRuntimeStatusResponse)
async def get_agent_status(
    _: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRuntimeStatusResponse:
    """普通用户安全状态：没有 Key、提示词、内部错误或上游响应。"""
    return await get_agent_public_status(session)

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.services.agent_draft_send_service import AgentDraftSendService, DraftSendError, SendCertainty
from common.agent.runtime import AgentRuntime, stable_source_message_id
from common.services.agent_user_config_resolver import AgentUserConfigResolver
from common.agent.pricing import draft_price_validation
from app.core.config import get_settings
from common.models import AgentApprovalAction, AgentConversation, AgentConversationMessage, AgentReplyDraft, AgentRun, AgentUserSettings, User, XYAccount
from common.utils.auth_scope import is_admin_user

router = APIRouter(prefix="/agent", tags=["Agent草稿"])
ACTIVE_DRAFT_STATUSES = {"pending", "edited"}


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=500)
    version: int = Field(ge=1)


class Reconcile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sent: bool
    reason: str = Field(min_length=1, max_length=500)


class InternalAutoSend(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: int = Field(gt=0)
    platform_user_id: int = Field(gt=0)
    account_id: str = Field(min_length=1, max_length=80)


class ObservedBuyerMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_message_id: str | None = Field(default=None, max_length=160)
    content: str = Field(min_length=1, max_length=2000)
    sent_at: datetime


class CurrentConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cookie_id: str = Field(min_length=1, max_length=80)
    chat_id: str = Field(min_length=1, max_length=128)
    buyer_id: str | None = Field(default=None, max_length=80)
    item_id: str | None = Field(default=None, max_length=80)
    regenerate: bool = False
    observed_buyer_messages: list[ObservedBuyerMessage] = Field(default_factory=list, max_length=20)


def _is_debug(c: AgentConversation) -> bool:
    return c.cookie_id.startswith("debug:") or c.status == "debug"


def _observed_source_ids(payload: CurrentConversation) -> set[str]:
    result: set[str] = set()
    for row in payload.observed_buyer_messages:
        sent_at = row.sent_at.replace(tzinfo=timezone.utc) if row.sent_at.tzinfo is None else row.sent_at.astimezone(timezone.utc)
        result.add((row.source_message_id or stable_source_message_id(
            cookie_id=payload.cookie_id,
            chat_id=payload.chat_id,
            item_id=payload.item_id,
            sender_id=payload.buyer_id or "buyer",
            message_time=sent_at.isoformat(),
            content=row.content,
        )).strip())
    return result


async def conversation_for_user(session: AsyncSession, conversation_id: int, user: User) -> AgentConversation:
    c = await session.get(AgentConversation, conversation_id)
    if not c or _is_debug(c):
        raise HTTPException(404, "真实会话不存在")
    account = (await session.execute(select(XYAccount).where(XYAccount.account_id == c.cookie_id))).scalar_one_or_none()
    if not account or (not is_admin_user(user) and account.owner_id != user.id):
        raise HTTPException(403, "无权操作该会话")
    return c


async def account_for_user(session: AsyncSession, account_id: str, user: User) -> XYAccount:
    account = (await session.execute(select(XYAccount).where(XYAccount.account_id == account_id))).scalar_one_or_none()
    if not account or (not is_admin_user(user) and account.owner_id != user.id):
        raise HTTPException(403, "无权访问该账号")
    return account


def view(d: AgentReplyDraft, c: AgentConversation | None = None) -> dict:
    return {
        "id": d.id, "conversation_id": d.conversation_id, "agent_run_id": d.agent_run_id,
        "content": d.content, "edited_content": d.edited_content,
        "effective_content": d.edited_content or d.content, "status": d.status, "version": d.version,
        "quote_id": d.quote_id, "pricing_policy_version": d.pricing_policy_version,
        "pricing_snapshot_hash": d.pricing_snapshot_hash, "price_validation_status": d.price_validation_status,
        "chat_id": c.chat_id if c else None, "account_id": c.cookie_id if c else None,
        "created_at": d.created_at, "updated_at": d.updated_at,
    }


async def _latest_draft(session: AsyncSession, conversation_id: int, active_only: bool = False) -> AgentReplyDraft | None:
    stmt = select(AgentReplyDraft).where(AgentReplyDraft.conversation_id == conversation_id)
    if active_only:
        stmt = stmt.where(AgentReplyDraft.status.in_(ACTIVE_DRAFT_STATUSES))
    return (await session.execute(stmt.order_by(AgentReplyDraft.updated_at.desc(), AgentReplyDraft.id.desc()))).scalars().first()


async def _conversation_from_payload(session: AsyncSession, payload: CurrentConversation, user: User) -> AgentConversation | None:
    await account_for_user(session, payload.cookie_id, user)
    if payload.observed_buyer_messages:
        rows = sorted(payload.observed_buyer_messages, key=lambda row: row.sent_at)
        now = datetime.now(timezone.utc)
        newest = rows[-1].sent_at
        newest = newest.replace(tzinfo=timezone.utc) if newest.tzinfo is None else newest.astimezone(timezone.utc)
        if newest < now - timedelta(days=1) or newest > now + timedelta(minutes=5):
            raise HTTPException(409, detail={"code": "AGENT_BUYER_MESSAGE_NOT_RECENT", "message": "只处理一天内最新买家消息"})
        runtime = AgentRuntime(session)
        conversation = None
        for row in rows:
            sent_at = row.sent_at.replace(tzinfo=timezone.utc) if row.sent_at.tzinfo is None else row.sent_at.astimezone(timezone.utc)
            if sent_at < now - timedelta(days=1) or sent_at > newest:
                continue
            source_id = (row.source_message_id or stable_source_message_id(
                cookie_id=payload.cookie_id,
                chat_id=payload.chat_id,
                item_id=payload.item_id,
                sender_id=payload.buyer_id or "buyer",
                message_time=sent_at.isoformat(),
                content=row.content,
            )).strip()
            conversation = await runtime.record_incoming_message(
                platform_user_id=user.id,
                cookie_id=payload.cookie_id,
                chat_id=payload.chat_id,
                buyer_id=payload.buyer_id,
                item_id=payload.item_id,
                source_message_id=source_id,
                content=row.content.strip(),
                sent_at=sent_at,
            )
        if conversation is not None:
            await session.flush()
            return conversation
    return (await session.execute(select(AgentConversation).where(
        AgentConversation.cookie_id == payload.cookie_id,
        AgentConversation.chat_id == payload.chat_id,
        ~AgentConversation.cookie_id.startswith("debug:"),
    ).order_by(AgentConversation.updated_at.desc()))).scalars().first()


@router.get("/drafts/pending")
async def pending(current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    stmt = select(AgentReplyDraft, AgentConversation).join(AgentConversation, AgentConversation.id == AgentReplyDraft.conversation_id).where(
        AgentReplyDraft.status.in_(ACTIVE_DRAFT_STATUSES), ~AgentConversation.cookie_id.startswith("debug:"), AgentConversation.fixture_namespace.is_(None),
    )
    if not is_admin_user(current_user):
        stmt = stmt.join(XYAccount, XYAccount.account_id == AgentConversation.cookie_id).where(XYAccount.owner_id == current_user.id)
    return [view(d, c) for d, c in (await session.execute(stmt.order_by(AgentReplyDraft.updated_at.desc()))).all()]


@router.post("/drafts/current")
async def current_draft(payload: CurrentConversation, current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    c = await _conversation_from_payload(session, payload, current_user)
    if not c:
        return None
    d = await _latest_draft(session, c.id)
    return view(d, c) if d else None


async def _generate(
    session: AsyncSession,
    c: AgentConversation,
    user: User,
    regenerate: bool,
    observed_source_ids: set[str] | None = None,
) -> dict:
    existing = await _latest_draft(session, c.id, active_only=True)
    if existing and not regenerate:
        return view(existing, c)
    if existing:
        await AgentDraftSendService(session).supersede(draft=existing, actor_user_id=user.id, reason="regenerate")
    source_query = select(AgentConversationMessage).where(
        AgentConversationMessage.conversation_id == c.id,
        AgentConversationMessage.role == "user",
        AgentConversationMessage.agent_run_id.is_(None),
    )
    if observed_source_ids:
        source_query = source_query.where(AgentConversationMessage.source_message_id.in_(observed_source_ids))
    source = (await session.execute(source_query.order_by(
        AgentConversationMessage.sent_at.asc(),
        AgentConversationMessage.created_at.asc(),
        AgentConversationMessage.id.asc(),
    ).limit(1))).scalars().first()
    if source is None:
        source = (await session.execute(select(AgentConversationMessage).where(
            AgentConversationMessage.conversation_id == c.id, AgentConversationMessage.role == "user",
        ).order_by(AgentConversationMessage.created_at.desc()).limit(1))).scalars().first()
    if not source:
        raise HTTPException(409, detail={"code": "AGENT_NO_BUYER_MESSAGE", "message": "当前会话没有可用于生成草稿的买家消息"})
    config = await AgentUserConfigResolver(session).resolve(user.id, request_source="manual_draft", xy_account_id=c.cookie_id)
    result = await AgentRuntime(session).generate(
        platform_user_id=user.id, resolved_config=config,
        cookie_id=c.cookie_id, chat_id=c.chat_id, buyer_id=c.buyer_id, item_id=c.item_id,
        source_message_id=source.source_message_id, content=source.content, force=regenerate,
        pending_source_message_ids=observed_source_ids,
    )
    await session.commit()
    if result.status == "draft_pending":
        d = (await session.execute(select(AgentReplyDraft).where(AgentReplyDraft.agent_run_id == result.run_id))).scalar_one_or_none()
        if d:
            if config.auto_send_enabled:
                account = await account_for_user(session, c.cookie_id, user)
                if account.status == "active":
                    try:
                        d, _, _ = await AgentDraftSendService(session).send(
                            platform_user_id=user.id,
                            draft=d,
                            conversation=c,
                            actor_user_id=user.id,
                        )
                    except DraftSendError:
                        pass
            return view(d, c)
    if result.error_code == "AGENT_CONVERSATION_BUSY":
        raise HTTPException(409, detail={"code": result.error_code, "message": "草稿正在生成"})
    raise HTTPException(409, detail={"code": result.error_code or result.status, "message": "草稿生成失败，可重试"})


@router.post("/drafts/generate-current")
async def generate_current(payload: CurrentConversation, current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    c = await _conversation_from_payload(session, payload, current_user)
    if not c:
        raise HTTPException(409, detail={"code": "AGENT_NO_BUYER_MESSAGE", "message": "当前会话没有可用于生成草稿的买家消息"})
    return await _generate(session, c, current_user, payload.regenerate, _observed_source_ids(payload) or None)


@router.post("/drafts/internal/auto-send")
async def internal_auto_send(
    payload: InternalAutoSend,
    x_agent_autosend_token: str = Header(default=""),
    session: AsyncSession = Depends(deps.get_db_session),
):
    expected = get_settings().agent_autosend_service_token
    if not expected or not x_agent_autosend_token or not secrets.compare_digest(expected, x_agent_autosend_token):
        raise HTTPException(status_code=403, detail={"code": "AGENT_AUTOSEND_INTERNAL_FORBIDDEN"})
    run = await session.get(AgentRun, payload.run_id)
    if run is None or run.platform_user_id != payload.platform_user_id or run.status != "draft_pending":
        raise HTTPException(status_code=409, detail={"code": "AGENT_AUTOSEND_RUN_NOT_READY"})
    conversation = await session.get(AgentConversation, run.conversation_id)
    if conversation is None or conversation.cookie_id != payload.account_id or _is_debug(conversation):
        raise HTTPException(status_code=409, detail={"code": "AGENT_AUTOSEND_SCOPE_MISMATCH"})
    setting = (await session.execute(select(AgentUserSettings).where(
        AgentUserSettings.platform_user_id == payload.platform_user_id,
    ))).scalar_one_or_none()
    if not setting or not setting.enabled or setting.trigger_mode != "incoming_draft" or not getattr(setting, "auto_send_enabled", False):
        raise HTTPException(status_code=409, detail={"code": "AGENT_AUTOSEND_DISABLED"})
    account = (await session.execute(select(XYAccount).where(
        XYAccount.account_id == payload.account_id,
        XYAccount.owner_id == payload.platform_user_id,
    ))).scalar_one_or_none()
    if account is None or account.status != "active":
        raise HTTPException(status_code=409, detail={"code": "AGENT_ACCOUNT_UNAVAILABLE"})
    draft_row = (await session.execute(select(AgentReplyDraft).where(
        AgentReplyDraft.agent_run_id == run.id,
    ))).scalar_one_or_none()
    if draft_row is None:
        raise HTTPException(status_code=409, detail={"code": "AGENT_AUTOSEND_DRAFT_MISSING"})
    try:
        sent, result, duplicate = await AgentDraftSendService(session).send(
            platform_user_id=payload.platform_user_id,
            draft=draft_row,
            conversation=conversation,
            actor_user_id=payload.platform_user_id,
        )
    except DraftSendError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
    return {
        "success": result.certainty == SendCertainty.CONFIRMED_SUCCESS,
        "draft_id": sent.id,
        "status": sent.status,
        "duplicate": duplicate,
        "certainty": result.certainty.value,
        "error_code": result.safe_error_code,
    }


@router.get("/conversations/{conversation_id}/draft")
async def draft(conversation_id: int, current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    c = await conversation_for_user(session, conversation_id, current_user)
    d = await _latest_draft(session, c.id)
    return view(d, c) if d else None


@router.post("/conversations/{conversation_id}/generate-draft")
async def generate(conversation_id: int, payload: CurrentConversation | None = None, current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    c = await conversation_for_user(session, conversation_id, current_user)
    return await _generate(
        session,
        c,
        current_user,
        bool(payload and payload.regenerate),
        _observed_source_ids(payload) or None if payload else None,
    )


@router.put("/drafts/{draft_id}")
async def edit(draft_id: int, payload: Edit, current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    content = payload.content.strip()
    if not content:
        raise HTTPException(422, "草稿内容不能为空")
    d = await session.get(AgentReplyDraft, draft_id)
    if not d:
        raise HTTPException(404, "草稿不存在")
    c = await conversation_for_user(session, d.conversation_id, current_user)
    validation_status = await draft_price_validation(session, content=content, quote_id=d.quote_id, owner_id=current_user.id, conversation_id=d.conversation_id)
    try:
        result = await AgentDraftSendService(session).edit(draft=d, content=content, version=payload.version, actor_user_id=current_user.id, validation_status=validation_status)
    except DraftSendError as exc:
        raise HTTPException(409, detail={"code": exc.code, "message": "草稿已被更新或不可编辑"}) from exc
    return view(result, c)


@router.post("/drafts/{draft_id}/dismiss")
async def dismiss(draft_id: int, current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    d = await session.get(AgentReplyDraft, draft_id)
    if not d:
        raise HTTPException(404, "草稿不存在")
    c = await conversation_for_user(session, d.conversation_id, current_user)
    try:
        result = await AgentDraftSendService(session).dismiss(draft=d, actor_user_id=current_user.id)
    except DraftSendError as exc:
        raise HTTPException(409, detail={"code": exc.code, "message": "草稿不可忽略"}) from exc
    return view(result, c)


@router.post("/drafts/{draft_id}/approve")
async def approve(draft_id: int, current_user: User = Depends(deps.get_current_active_user), session: AsyncSession = Depends(deps.get_db_session)):
    d = await session.get(AgentReplyDraft, draft_id)
    if not d:
        raise HTTPException(404, "草稿不存在")
    c = await conversation_for_user(session, d.conversation_id, current_user)
    account = await account_for_user(session, c.cookie_id, current_user)
    if account.status != "active":
        raise HTTPException(409, detail={"code": "AGENT_ACCOUNT_UNAVAILABLE", "message": "账号已停用，无法发送"})
    try:
        draft_row, result, duplicate = await AgentDraftSendService(session).send(platform_user_id=current_user.id, draft=d, conversation=c, actor_user_id=current_user.id)
    except DraftSendError as exc:
        raise HTTPException(409, detail={"code": exc.code, "message": "草稿当前不可发送"}) from exc
    if duplicate:
        return {**view(draft_row, c), "send_result": "duplicate_suppressed"}
    if result.certainty == SendCertainty.CONFIRMED_FAILURE:
        raise HTTPException(502, detail={"code": result.safe_error_code or "AGENT_SEND_FAILED", "message": "发送失败，可重试"})
    if result.certainty == SendCertainty.UNKNOWN:
        raise HTTPException(502, detail={"code": result.safe_error_code or "AGENT_SEND_UNKNOWN", "message": "发送状态未知，需要管理员确认"})
    return view(draft_row, c)


@router.post("/drafts/{draft_id}/reconcile")
async def reconcile(draft_id: int, payload: Reconcile, current_user: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    d = await session.get(AgentReplyDraft, draft_id)
    if not d:
        raise HTTPException(404, "草稿不存在")
    c = await conversation_for_user(session, d.conversation_id, current_user)
    try:
        result = await AgentDraftSendService(session).reconcile(draft=d, actor_user_id=current_user.id, sent=payload.sent, reason=payload.reason)
    except DraftSendError as exc:
        raise HTTPException(409, detail={"code": exc.code, "message": "草稿当前不可人工确认"}) from exc
    return view(result, c)

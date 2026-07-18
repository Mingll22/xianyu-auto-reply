"""Owner-scoped administration API for canonical conversation synchronization."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.services.conversation_sync_provider import GoofishConversationSyncProvider
from common.agent.context_builder import refresh_conversation_summary
from common.models import (
    CanonicalConversation,
    CanonicalConversationMessage,
    ConversationMessageProvenance,
    ConversationSyncCursor,
    ConversationSyncRun,
    User,
    XYAccount,
)
from common.services.conversation_sync import (
    ConversationSyncError,
    ConversationSyncService,
    can_manually_correct_message_origin,
)
from common.core.config import get_settings


router = APIRouter(prefix="/agent/conversation-sync", tags=["Agent Conversation Sync"])


class AccountSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = Field(min_length=1, max_length=80)


class ConversationSyncRequest(AccountSyncRequest):
    platform_conversation_id: str = Field(min_length=1, max_length=160)


class OriginCorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content_origin: Literal["human", "agent_ai", "rule_template", "agent_ai_edited", "imported_unknown", "system"]
    dispatch_origin: Literal["human_action", "automatic", "external_unknown", "system"]
    reply_type: Literal["human", "probable_human", "ai_automatic", "rule_automatic", "ai_assisted_human", "unknown"]
    note: str = Field(min_length=1, max_length=500)


async def _owned_account(session: AsyncSession, owner_id: int, account_id: str) -> XYAccount:
    row = (
        await session.execute(
            select(XYAccount).where(
                XYAccount.owner_id == owner_id,
                XYAccount.account_id == account_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "CONVERSATION_SYNC_ACCOUNT_NOT_FOUND"})
    return row


def _run_view(row: ConversationSyncRun) -> dict:
    return {
        "sync_run_id": row.sync_run_id,
        "account_id": row.account_id,
        "scope": row.scope,
        "platform_conversation_id": row.platform_conversation_id,
        "trigger_source": row.trigger_source,
        "status": "completed" if row.status == "success" else row.status,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
        "fetched_count": row.fetched_count,
        "inserted_count": row.inserted_count,
        "updated_count": row.updated_count,
        "deduplicated_count": row.deduplicated_count,
        "ambiguous_count": row.ambiguous_count,
        "error_code": row.error_code,
        "event_counts": row.safe_event_counts_json,
    }


def _message_view(row: CanonicalConversationMessage) -> dict:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "platform_message_id": row.platform_message_id,
        "sender_role": row.sender_role,
        "direction": row.direction,
        "message_type": row.message_type,
        "content": row.content,
        "content_origin": row.content_origin,
        "dispatch_origin": row.dispatch_origin,
        "reply_type": row.reply_type,
        "origin_confidence": row.origin_confidence,
        "reconciliation_status": row.reconciliation_status,
        "remote_created_at": row.remote_created_at,
        "delivery_status": row.delivery_status,
        "is_recalled": row.is_recalled,
        "is_edited": row.is_edited,
        "agent_run_id": row.agent_run_id,
        "agent_draft_id": row.agent_draft_id,
        "send_attempt_id": row.send_attempt_id,
        "revision": row.revision,
    }


async def _sync_call(coro):
    try:
        return _run_view(await coro)
    except ConversationSyncError as exc:
        status = 409 if exc.code == "CONVERSATION_SYNC_LOCKED" else 503
        raise HTTPException(status_code=status, detail={"code": exc.code}) from exc


@router.get("/status")
async def status(
    account_id: str | None = Query(default=None, max_length=80),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    if account_id:
        await _owned_account(session, current.id, account_id)
    conditions = [ConversationSyncCursor.platform_user_id == current.id]
    if account_id:
        conditions.append(ConversationSyncCursor.account_id == account_id)
    rows = (
        await session.execute(
            select(ConversationSyncCursor).where(*conditions).order_by(desc(ConversationSyncCursor.updated_at))
        )
    ).scalars().all()
    return {
        "items": [
            {
                "account_id": row.account_id,
                "scope": row.scope,
                "platform_conversation_id": row.platform_conversation_id or None,
                "watermark_at": row.watermark_at,
                "last_success_at": row.last_success_at,
                "last_attempt_at": row.last_attempt_at,
                "consecutive_failures": row.consecutive_failures,
                "last_error_code": row.last_error_code,
                "cursor_version": row.cursor_version,
            }
            for row in rows
        ]
    }


@router.post("/conversations/sync")
async def sync_conversations(
    payload: AccountSyncRequest,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    await _owned_account(session, current.id, payload.account_id)
    service = ConversationSyncService(
        session,
        platform_user_id=current.id,
        account_id=payload.account_id,
        provider=GoofishConversationSyncProvider(payload.account_id),
    )
    return await _sync_call(service.sync_conversations())


@router.post("/internal/scheduled")
async def scheduled_sync(
    x_conversation_sync_token: str = Header(default=""),
    session: AsyncSession = Depends(deps.get_db_session),
):
    expected = get_settings().conversation_sync_service_token
    if not expected or not x_conversation_sync_token or not secrets.compare_digest(
        expected, x_conversation_sync_token
    ):
        raise HTTPException(status_code=403, detail={"code": "CONVERSATION_SYNC_INTERNAL_FORBIDDEN"})
    accounts = list(
        (
            await session.execute(
                select(XYAccount).where(XYAccount.status == "active").order_by(XYAccount.id).limit(500)
            )
        ).scalars().all()
    )
    synced_conversations = 0
    failures = 0
    for account in accounts:
        try:
            service = ConversationSyncService(
                session,
                platform_user_id=account.owner_id,
                account_id=account.account_id,
                provider=GoofishConversationSyncProvider(account.account_id),
            )
            await service.sync_conversations(trigger_source="scheduled")
            due = list(
                (
                    await session.execute(
                        select(CanonicalConversation).where(
                            CanonicalConversation.platform_user_id == account.owner_id,
                            CanonicalConversation.account_id == account.account_id,
                            CanonicalConversation.needs_message_sync.is_(True),
                        ).order_by(desc(CanonicalConversation.remote_updated_at)).limit(50)
                    )
                ).scalars().all()
            )
            for conversation in due:
                await service.sync_messages(
                    platform_conversation_id=conversation.platform_conversation_id,
                    trigger_source="scheduled",
                )
                synced_conversations += 1
        except ConversationSyncError:
            failures += 1
    return {
        "success": True,
        "code": "CONVERSATION_SYNC_SCHEDULED_COMPLETE",
        "data": {
            "accounts": len(accounts),
            "conversations": synced_conversations,
            "failures": failures,
        },
    }


@router.post("/messages/sync")
async def sync_messages(
    payload: ConversationSyncRequest,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    await _owned_account(session, current.id, payload.account_id)
    service = ConversationSyncService(
        session,
        platform_user_id=current.id,
        account_id=payload.account_id,
        provider=GoofishConversationSyncProvider(payload.account_id),
    )
    return await _sync_call(
        service.sync_messages(platform_conversation_id=payload.platform_conversation_id)
    )


@router.get("/runs")
async def runs(
    account_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=100),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    if account_id:
        await _owned_account(session, current.id, account_id)
    conditions = [ConversationSyncRun.platform_user_id == current.id]
    if account_id:
        conditions.append(ConversationSyncRun.account_id == account_id)
    rows = (
        await session.execute(
            select(ConversationSyncRun).where(*conditions).order_by(desc(ConversationSyncRun.started_at)).limit(limit)
        )
    ).scalars().all()
    return {"items": [_run_view(row) for row in rows]}


@router.get("/conversations")
async def conversations(
    account_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    if account_id:
        await _owned_account(session, current.id, account_id)
    conditions = [CanonicalConversation.platform_user_id == current.id]
    if account_id:
        conditions.append(CanonicalConversation.account_id == account_id)
    rows = (
        await session.execute(
            select(CanonicalConversation)
            .where(*conditions)
            .order_by(desc(CanonicalConversation.last_message_at), desc(CanonicalConversation.id))
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    total = (
        await session.execute(select(func.count()).select_from(CanonicalConversation).where(*conditions))
    ).scalar_one()
    return {
        "total": total,
        "items": [
            {
                "id": row.id,
                "account_id": row.account_id,
                "platform_conversation_id": row.platform_conversation_id,
                "counterparty_name": row.counterparty_name,
                "item_id": row.item_id,
                "item_title": row.item_title,
                "last_message_preview": row.last_message_preview,
                "status": row.status,
                "needs_message_sync": row.needs_message_sync,
                "remote_updated_at": row.remote_updated_at,
                "last_message_at": row.last_message_at,
            }
            for row in rows
        ],
    }


@router.get("/conversations/{conversation_id}/messages")
async def messages(
    conversation_id: int,
    limit: int = Query(default=100, ge=1, le=200),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    conversation = (
        await session.execute(
            select(CanonicalConversation).where(
                CanonicalConversation.id == conversation_id,
                CanonicalConversation.platform_user_id == current.id,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail={"code": "CANONICAL_CONVERSATION_NOT_FOUND"})
    rows = (
        await session.execute(
            select(CanonicalConversationMessage)
            .where(
                CanonicalConversationMessage.conversation_id == conversation.id,
                CanonicalConversationMessage.platform_user_id == current.id,
            )
            .order_by(CanonicalConversationMessage.remote_created_at, CanonicalConversationMessage.id)
            .limit(limit)
        )
    ).scalars().all()
    return {"conversation_id": conversation.id, "items": [_message_view(row) for row in rows]}


@router.post("/conversations/{conversation_id}/summary-refresh")
async def summary_refresh(
    conversation_id: int,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    try:
        row = await refresh_conversation_summary(
            session, platform_user_id=current.id, conversation_id=conversation_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail={"code": "CANONICAL_CONVERSATION_NOT_FOUND"}) from exc
    await session.commit()
    if row is None:
        return {"status": "not_needed", "summary_until_message_id": None}
    return {
        "status": "refreshed",
        "summary_until_message_id": row.summary_until_message_id,
        "summary_until_remote_created_at": row.summary_until_remote_created_at,
        "summary_version": row.summary_version,
        "source_hash": row.source_hash,
    }


@router.get("/messages/{message_id}/provenance")
async def provenance(
    message_id: int,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    message = (
        await session.execute(
            select(CanonicalConversationMessage).where(
                CanonicalConversationMessage.id == message_id,
                CanonicalConversationMessage.platform_user_id == current.id,
            )
        )
    ).scalar_one_or_none()
    if message is None:
        raise HTTPException(status_code=404, detail={"code": "CANONICAL_MESSAGE_NOT_FOUND"})
    rows = (
        await session.execute(
            select(ConversationMessageProvenance)
            .where(
                ConversationMessageProvenance.canonical_message_id == message.id,
                ConversationMessageProvenance.platform_user_id == current.id,
            )
            .order_by(ConversationMessageProvenance.created_at)
        )
    ).scalars().all()
    return {
        "message": _message_view(message),
        "events": [
            {
                "event_id": row.event_id,
                "event_type": row.event_type,
                "source_type": row.source_type,
                "match_method": row.match_method,
                "match_confidence": row.match_confidence,
                "candidate_count": row.candidate_count,
                "safe_evidence": row.safe_evidence_json,
                "created_at": row.created_at,
            }
            for row in rows
        ],
    }


@router.get("/messages-ambiguous")
async def ambiguous_messages(
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    rows = (
        await session.execute(
            select(CanonicalConversationMessage)
            .where(
                CanonicalConversationMessage.platform_user_id == current.id,
                CanonicalConversationMessage.reconciliation_status.in_(("ambiguous", "unmatched")),
                CanonicalConversationMessage.sender_role == "seller",
            )
            .order_by(desc(CanonicalConversationMessage.remote_created_at))
            .limit(100)
        )
    ).scalars().all()
    return {"items": [_message_view(row) for row in rows]}


@router.patch("/messages/{message_id}/origin")
async def correct_origin(
    message_id: int,
    payload: OriginCorrectionRequest,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    row = (
        await session.execute(
            select(CanonicalConversationMessage).where(
                CanonicalConversationMessage.id == message_id,
                CanonicalConversationMessage.platform_user_id == current.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "CANONICAL_MESSAGE_NOT_FOUND"})
    if not can_manually_correct_message_origin(row):
        raise HTTPException(
            status_code=409,
            detail={"code": "CANONICAL_MESSAGE_ORIGIN_NOT_REVIEWABLE"},
        )
    previous_origin = {
        "content_origin": row.content_origin,
        "dispatch_origin": row.dispatch_origin,
        "reply_type": row.reply_type,
        "origin_confidence": row.origin_confidence,
        "reconciliation_status": row.reconciliation_status,
    }
    row.content_origin = payload.content_origin
    row.dispatch_origin = payload.dispatch_origin
    row.reply_type = payload.reply_type
    row.origin_confidence = "high"
    row.reconciliation_status = "manually_corrected"
    event = ConversationMessageProvenance(
        event_id=__import__("uuid").uuid4().hex,
        platform_user_id=current.id,
        account_id=row.account_id,
        platform_conversation_id=row.platform_conversation_id,
        canonical_message_id=row.id,
        event_type="origin_manually_corrected",
        source_type="manual_correction",
        match_method="manual",
        match_confidence="high",
        platform_message_id=row.platform_message_id,
        content_normalized_hash=row.content_normalized_hash,
        safe_evidence_json={
            "note": payload.note,
            "previous_origin": previous_origin,
            "corrected_origin": {
                "content_origin": payload.content_origin,
                "dispatch_origin": payload.dispatch_origin,
                "reply_type": payload.reply_type,
                "origin_confidence": "high",
                "reconciliation_status": "manually_corrected",
            },
        },
        corrected_by=current.id,
    )
    session.add(event)
    await session.commit()
    return _message_view(row)

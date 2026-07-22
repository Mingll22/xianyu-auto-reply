"""Owner-scoped administration API for canonical conversation synchronization."""
from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, desc, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.services.chat_new.im_session_manager import get_im_session_manager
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
from common.db.redis_client import distributed_lock
from common.db.session import async_session_maker


router = APIRouter(prefix="/agent/conversation-sync", tags=["Agent Conversation Sync"])

SYNC_ERROR_CATALOG = {
    "CONVERSATION_SYNC_REMOTE_UNAVAILABLE": {
        "title": "在线聊天连接不可用",
        "message": "账号未连接，或平台要求人工完成安全验证。",
        "action": "前往在线聊天连接该账号；如出现验证提示，先完成人工验证再重试。",
        "retryable": True,
        "severity": "warning",
    },
    "CONVERSATION_SYNC_REMOTE_ERROR": {
        "title": "远端读取失败",
        "message": "闲鱼只读会话接口返回了异常结果。",
        "action": "稍后重试；持续失败时检查账号登录状态和平台服务状态。",
        "retryable": True,
        "severity": "error",
    },
    "CONVERSATION_SYNC_LOCKED": {
        "title": "同步范围仍被占用",
        "message": "同一账号或会话已有同步操作持有锁。",
        "action": "等待当前任务完成；若任务已失活，系统会按心跳超时自动恢复。",
        "retryable": True,
        "severity": "info",
    },
    "CONVERSATION_SYNC_INVALID_REMOTE_CURSOR": {
        "title": "分页游标不完整",
        "message": "远端声明仍有下一页，但没有返回可续传游标。",
        "action": "保留当前数据并重试；持续出现时需要检查远端协议变化。",
        "retryable": True,
        "severity": "error",
    },
    "CONVERSATION_SYNC_BATCH_STALE": {
        "title": "任务心跳超时",
        "message": "同步进程长时间没有更新进度，已安全失败收口。",
        "action": "确认后端服务稳定后重试；旧任务不会继续推进游标。",
        "retryable": True,
        "severity": "error",
    },
    "CONVERSATION_SYNC_ACCOUNT_NOT_FOUND": {
        "title": "账号已不存在",
        "message": "任务对应账号已从当前用户账号列表中移除。",
        "action": "无需重试；系统会清理该账号的遗留同步数据。",
        "retryable": False,
        "severity": "error",
    },
    "CONVERSATION_SYNC_BATCH_FAILED": {
        "title": "批次执行失败",
        "message": "同步批次在安全边界内失败，未推进未完成范围的游标。",
        "action": "可重试；若重复失败，请结合子任务错误码定位具体阶段。",
        "retryable": True,
        "severity": "error",
    },
}


class AccountSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = Field(min_length=1, max_length=80)


class ConversationSyncRequest(AccountSyncRequest):
    platform_conversation_id: str = Field(min_length=1, max_length=160)


class AccountsSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_ids: list[str] | None = Field(default=None, max_length=500)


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
        "batch_id": row.batch_id,
        "retry_of_sync_run_id": row.retry_of_sync_run_id,
        "attempt": row.attempt,
        "account_id": row.account_id,
        "scope": row.scope,
        "platform_conversation_id": row.platform_conversation_id,
        "trigger_source": row.trigger_source,
        "sync_mode": row.sync_mode,
        "window_start_at": row.window_start_at,
        "window_end_at": row.window_end_at,
        "status": "completed" if row.status == "success" else row.status,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
        "heartbeat_at": row.heartbeat_at,
        "current_scope": row.current_scope,
        "current_conversation_id": row.current_conversation_id,
        "processed_count": row.processed_count,
        "total_count": row.total_count,
        "fetched_count": row.fetched_count,
        "inserted_count": row.inserted_count,
        "updated_count": row.updated_count,
        "deduplicated_count": row.deduplicated_count,
        "ambiguous_count": row.ambiguous_count,
        "page_count": row.page_count,
        "truncated": row.truncated,
        "error_code": row.error_code,
        "event_counts": row.safe_event_counts_json,
        "diagnostic": _diagnostic(row.error_code),
    }


def _diagnostic(error_code: str | None) -> dict | None:
    if not error_code:
        return None
    return {
        "code": error_code,
        **SYNC_ERROR_CATALOG.get(
            error_code,
            {
                "title": "同步执行异常",
                "message": "任务返回了未分类的安全错误码。",
                "action": "重试任务；如重复出现，请保留错误码并检查后端日志。",
                "retryable": True,
                "severity": "error",
            },
        ),
    }


def _queue_view(row: ConversationSyncRun, *, queue_position: int | None = None) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    settings = get_settings()
    heartbeat = row.heartbeat_at or row.started_at
    terminal_at = row.finished_at or now
    total = max(0, row.total_count or 0)
    processed = min(max(0, row.processed_count or 0), total) if total else 0
    return {
        **_run_view(row),
        "queue_position": queue_position,
        "progress_percent": round(processed * 100 / total, 1) if total else 0,
        "duration_seconds": max(0, int((terminal_at - row.started_at).total_seconds())),
        "stalled": bool(
            row.status == "running"
            and heartbeat
            and heartbeat < now - timedelta(seconds=settings.conversation_sync_batch_stale_seconds)
        ),
    }


def _message_view(row: CanonicalConversationMessage) -> dict:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "platform_message_id": row.platform_message_id,
        "sender_platform_id": row.sender_platform_id,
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
        "remote_updated_at": row.remote_updated_at,
        "ingested_at": row.ingested_at,
        "delivery_status": row.delivery_status,
        "attachment_summary": row.attachment_summary_json,
        "origin_evidence": row.origin_evidence_json,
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


async def _available_accounts(
    session: AsyncSession,
    owner_id: int,
    account_ids: list[str] | None = None,
) -> list[XYAccount]:
    conditions = [
        XYAccount.owner_id == owner_id,
        XYAccount.cookie.isnot(None),
        XYAccount.cookie != "",
    ]
    normalized = list(dict.fromkeys(value.strip() for value in (account_ids or []) if value.strip()))
    if normalized:
        conditions.append(XYAccount.account_id.in_(normalized))
    rows = list(
        (
            await session.execute(
                select(XYAccount).where(*conditions).order_by(XYAccount.id)
            )
        ).scalars().all()
    )
    if normalized and {row.account_id for row in rows} != set(normalized):
        raise HTTPException(
            status_code=404,
            detail={"code": "CONVERSATION_SYNC_ACCOUNT_NOT_FOUND"},
        )
    return rows


async def _sync_account_history(
    session: AsyncSession,
    *,
    account: XYAccount,
    trigger_source: str,
    batch_id: str,
    window_end_at: datetime,
    root_id: int,
) -> dict:
    owner_id = account.owner_id
    account_id = account.account_id
    service = ConversationSyncService(
        session,
        platform_user_id=owner_id,
        account_id=account_id,
        provider=GoofishConversationSyncProvider(account_id),
    )
    runs: list[dict] = []
    failures: list[dict] = []
    try:
        list_run = await service.sync_conversations(
            trigger_source=trigger_source,
            batch_id=batch_id,
            window_end_at=window_end_at,
        )
        runs.append(_run_view(list_run))
    except ConversationSyncError as exc:
        return {
            "account_id": account_id,
            "status": "failed",
            "conversation_total": 0,
            "conversation_completed": 0,
            "conversation_partial": 0,
            "conversation_failed": 0,
            "runs": [],
            "failures": [{"scope": "conversations", "error_code": exc.code}],
        }

    conversation_ids = list(
        (
            await session.execute(
                select(CanonicalConversation.platform_conversation_id)
                .where(
                    CanonicalConversation.platform_user_id == owner_id,
                    CanonicalConversation.account_id == account_id,
                )
                .order_by(desc(CanonicalConversation.last_message_at), CanonicalConversation.id)
            )
        ).scalars().all()
    )
    completed = 0
    partial = 0
    fetched = runs[0]["fetched_count"]
    inserted = runs[0]["inserted_count"]
    updated = runs[0]["updated_count"]
    deduplicated = runs[0]["deduplicated_count"]
    page_count = runs[0]["page_count"]
    await _persist_batch_progress(
        session,
        root_id=root_id,
        current_scope="messages",
        current_conversation_id=None,
        processed_count=0,
        total_count=len(conversation_ids),
        fetched_count=fetched,
        inserted_count=inserted,
        updated_count=updated,
        deduplicated_count=deduplicated,
        page_count=page_count,
        conversation_completed=0,
        conversation_partial=0,
        conversation_failed=0,
    )
    for platform_conversation_id in conversation_ids:
        failed_this_conversation = False
        try:
            message_run = await service.sync_messages(
                platform_conversation_id=platform_conversation_id,
                trigger_source=trigger_source,
                batch_id=batch_id,
                window_end_at=window_end_at,
            )
            runs.append(_run_view(message_run))
            fetched += message_run.fetched_count
            inserted += message_run.inserted_count
            updated += message_run.updated_count
            deduplicated += message_run.deduplicated_count
            page_count += message_run.page_count
            if message_run.status == "partial":
                partial += 1
            else:
                completed += 1
        except ConversationSyncError as exc:
            failed_this_conversation = True
            failures.append(
                {
                    "scope": "messages",
                    "platform_conversation_id": platform_conversation_id,
                    "error_code": exc.code,
                }
            )
        processed = completed + partial + len(failures)
        if (
            processed % 10 == 0
            or processed == len(conversation_ids)
            or failed_this_conversation
        ):
            await _persist_batch_progress(
                session,
                root_id=root_id,
                current_scope="messages",
                current_conversation_id=platform_conversation_id,
                processed_count=processed,
                total_count=len(conversation_ids),
                fetched_count=fetched,
                inserted_count=inserted,
                updated_count=updated,
                deduplicated_count=deduplicated,
                page_count=page_count,
                conversation_completed=completed,
                conversation_partial=partial,
                conversation_failed=len(failures),
            )

    list_partial = bool(runs and runs[0]["status"] == "partial")
    status = "failed" if conversation_ids and len(failures) == len(conversation_ids) else (
        "partial" if failures or partial or list_partial else "completed"
    )
    return {
        "account_id": account_id,
        "status": status,
        "conversation_total": len(conversation_ids),
        "conversation_completed": completed,
        "conversation_partial": partial,
        "conversation_failed": len(failures),
        "runs": runs,
        "failures": failures,
    }


async def _persist_batch_progress(
    session: AsyncSession,
    *,
    root_id: int,
    current_scope: str,
    current_conversation_id: str | None,
    processed_count: int,
    total_count: int,
    fetched_count: int,
    inserted_count: int,
    updated_count: int,
    deduplicated_count: int,
    page_count: int,
    conversation_completed: int,
    conversation_partial: int,
    conversation_failed: int,
) -> None:
    heartbeat = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.execute(
        update(ConversationSyncRun)
        .where(ConversationSyncRun.id == root_id)
        .values(
            heartbeat_at=heartbeat,
            current_scope=current_scope,
            current_conversation_id=current_conversation_id,
            processed_count=processed_count,
            total_count=total_count,
            fetched_count=fetched_count,
            inserted_count=inserted_count,
            updated_count=updated_count,
            deduplicated_count=deduplicated_count,
            page_count=page_count,
            safe_event_counts_json={
                "conversation_total": total_count,
                "conversation_completed": conversation_completed,
                "conversation_partial": conversation_partial,
                "conversation_failed": conversation_failed,
            },
        )
    )
    await session.commit()


async def _prune_account_sync_runs(
    session: AsyncSession,
    *,
    owner_id: int,
    account_id: str,
) -> None:
    retention = get_settings().conversation_sync_run_retention_batches
    retained_batches = list(
        (
            await session.execute(
                select(ConversationSyncRun.batch_id)
                .where(
                    ConversationSyncRun.platform_user_id == owner_id,
                    ConversationSyncRun.account_id == account_id,
                    ConversationSyncRun.scope == "account_batch",
                    ConversationSyncRun.batch_id.isnot(None),
                )
                .order_by(desc(ConversationSyncRun.started_at), desc(ConversationSyncRun.id))
                .limit(retention)
            )
        ).scalars().all()
    )
    active_batches = list(
        (
            await session.execute(
                select(ConversationSyncRun.batch_id).where(
                    ConversationSyncRun.platform_user_id == owner_id,
                    ConversationSyncRun.account_id == account_id,
                    ConversationSyncRun.scope == "account_batch",
                    ConversationSyncRun.batch_id.isnot(None),
                    ConversationSyncRun.status.in_(("queued", "running")),
                )
            )
        ).scalars().all()
    )
    retained_batch_ids = list(dict.fromkeys([*retained_batches, *active_batches]))
    if not retained_batch_ids:
        return
    await session.execute(
        delete(ConversationSyncRun).where(
            ConversationSyncRun.platform_user_id == owner_id,
            ConversationSyncRun.account_id == account_id,
            ~ConversationSyncRun.status.in_(("queued", "running")),
            or_(
                ConversationSyncRun.batch_id.is_(None),
                ~ConversationSyncRun.batch_id.in_(retained_batch_ids),
            ),
        )
    )
    await session.commit()


async def _queue_sync_batch(
    session: AsyncSession,
    *,
    accounts: list[XYAccount],
    trigger_source: str,
    batch_id: str,
    started_at: datetime,
    requested_by: int | None = None,
    retry_of_by_account: dict[str, ConversationSyncRun] | None = None,
) -> dict:
    settings = get_settings()
    stale_before = started_at - timedelta(seconds=settings.conversation_sync_batch_stale_seconds)
    cooldown_before = started_at - timedelta(
        seconds=settings.conversation_sync_schedule_min_interval_seconds
    )
    queued: list[tuple[int, str]] = []
    already_running = 0
    deferred = 0
    for account in accounts:
        owner_id = account.owner_id
        account_id = account.account_id
        key = (owner_id, account_id)
        lock_name = f"conversation_sync_batch_queue:{owner_id}:{account_id}"
        async with distributed_lock(
            lock_name,
            expire=30,
            blocking=True,
            timeout=5,
        ) as lock:
            if not lock.is_locked:
                already_running += 1
                continue
            active = (
                await session.execute(
                    select(ConversationSyncRun)
                    .where(
                        ConversationSyncRun.platform_user_id == owner_id,
                        ConversationSyncRun.account_id == account_id,
                        ConversationSyncRun.scope == "account_batch",
                        ConversationSyncRun.status.in_(("queued", "running")),
                    )
                    .order_by(desc(ConversationSyncRun.started_at))
                    .limit(1)
                )
            ).scalar_one_or_none()
            heartbeat = (active.heartbeat_at or active.started_at) if active else None
            if active and heartbeat and heartbeat >= stale_before:
                already_running += 1
                continue
            if active:
                active.status = "failed"
                active.finished_at = started_at
                active.error_code = "CONVERSATION_SYNC_BATCH_STALE"
                active.safe_event_counts_json = {"batch_stale_recovered": 1}
                await session.commit()
            if trigger_source == "scheduled" and active is None:
                latest_terminal = (
                    await session.execute(
                        select(ConversationSyncRun)
                        .where(
                            ConversationSyncRun.platform_user_id == owner_id,
                            ConversationSyncRun.account_id == account_id,
                            ConversationSyncRun.scope == "account_batch",
                            ~ConversationSyncRun.status.in_(("queued", "running")),
                        )
                        .order_by(desc(ConversationSyncRun.finished_at), desc(ConversationSyncRun.id))
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if latest_terminal and (latest_terminal.finished_at or latest_terminal.started_at) >= cooldown_before:
                    deferred += 1
                    continue
            retry_of = (retry_of_by_account or {}).get(account_id)
            session.add(
                ConversationSyncRun(
                    sync_run_id=uuid.uuid4().hex,
                    batch_id=batch_id,
                    platform_user_id=owner_id,
                    account_id=account_id,
                    scope="account_batch",
                    retry_of_sync_run_id=retry_of.sync_run_id if retry_of else None,
                    requested_by=requested_by,
                    attempt=(retry_of.attempt + 1) if retry_of else 1,
                    trigger_source=trigger_source,
                    sync_mode="batch",
                    window_end_at=started_at,
                    started_at=started_at,
                    status="queued",
                    heartbeat_at=started_at,
                    current_scope="queue",
                    safe_event_counts_json={"batch_queued": 1},
                )
            )
            await session.commit()
            queued.append(key)
    return {
        "targets": queued,
        "already_running": already_running,
        "deferred": deferred,
    }


async def _execute_sync_batch(
    *,
    targets: list[tuple[int, str]],
    trigger_source: str,
    batch_id: str,
    started_at: datetime,
) -> None:
    async with async_session_maker() as session:
        for owner_id, account_id in targets:
            root = (
                await session.execute(
                    select(ConversationSyncRun).where(
                        ConversationSyncRun.platform_user_id == owner_id,
                        ConversationSyncRun.account_id == account_id,
                        ConversationSyncRun.batch_id == batch_id,
                        ConversationSyncRun.scope == "account_batch",
                    )
                )
            ).scalar_one()
            root_id = root.id
            if root.status != "queued":
                continue
            account = (
                await session.execute(
                    select(XYAccount).where(
                        XYAccount.owner_id == owner_id,
                        XYAccount.account_id == account_id,
                    )
                )
            ).scalar_one_or_none()
            if account is None:
                root.status = "failed"
                root.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                root.error_code = "CONVERSATION_SYNC_ACCOUNT_NOT_FOUND"
                root.heartbeat_at = root.finished_at
                root.current_scope = "failed"
                root.safe_event_counts_json = {"batch_failed": 1}
                await session.commit()
                await _prune_account_sync_runs(
                    session, owner_id=owner_id, account_id=account_id
                )
                continue
            root.status = "running"
            root.heartbeat_at = datetime.now(timezone.utc).replace(tzinfo=None)
            root.current_scope = "conversations"
            root.safe_event_counts_json = {"batch_started": 1}
            await session.commit()
            try:
                result = await _sync_account_history(
                    session,
                    account=account,
                    trigger_source=trigger_source,
                    batch_id=batch_id,
                    window_end_at=started_at,
                    root_id=root_id,
                )
                root = (
                    await session.execute(
                        select(ConversationSyncRun).where(ConversationSyncRun.id == root_id)
                    )
                ).scalar_one()
                child_runs = result["runs"]
                root.status = "success" if result["status"] == "completed" else result["status"]
                root.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                root.heartbeat_at = root.finished_at
                root.current_scope = "completed" if root.status == "success" else root.status
                root.current_conversation_id = None
                root.processed_count = result["conversation_total"]
                root.total_count = result["conversation_total"]
                root.fetched_count = sum(row["fetched_count"] for row in child_runs)
                root.inserted_count = sum(row["inserted_count"] for row in child_runs)
                root.updated_count = sum(row["updated_count"] for row in child_runs)
                root.deduplicated_count = sum(row["deduplicated_count"] for row in child_runs)
                root.ambiguous_count = sum(row["ambiguous_count"] for row in child_runs)
                root.page_count = sum(row["page_count"] for row in child_runs)
                root.truncated = bool(
                    result["conversation_partial"]
                    or any(row["truncated"] for row in child_runs)
                )
                root.error_code = (
                    result["failures"][0]["error_code"] if result["failures"] else None
                )
                root.safe_event_counts_json = {
                    "account_completed": int(result["status"] == "completed"),
                    "conversation_total": result["conversation_total"],
                    "conversation_completed": result["conversation_completed"],
                    "conversation_partial": result["conversation_partial"],
                    "conversation_failed": result["conversation_failed"],
                }
                await session.commit()
            except Exception as exc:
                logger.error(
                    "conversation sync batch failed owner_id={} account_id={} "
                    "batch_id={} exception_type={}",
                    owner_id,
                    account_id,
                    batch_id,
                    type(exc).__name__,
                )
                await session.rollback()
                root = (
                    await session.execute(
                        select(ConversationSyncRun).where(
                            ConversationSyncRun.platform_user_id == owner_id,
                            ConversationSyncRun.account_id == account_id,
                            ConversationSyncRun.batch_id == batch_id,
                            ConversationSyncRun.scope == "account_batch",
                        )
                    )
                ).scalar_one()
                root.status = "failed"
                root.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
                root.heartbeat_at = root.finished_at
                root.current_scope = "failed"
                root.error_code = "CONVERSATION_SYNC_BATCH_FAILED"
                root.safe_event_counts_json = {"batch_failed": 1}
                await session.commit()
            await _prune_account_sync_runs(
                session, owner_id=owner_id, account_id=account_id
            )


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
                "remote_cursor": row.remote_cursor,
                "backfill_completed": row.backfill_completed,
                "active_window_start_at": row.active_window_start_at,
                "active_window_end_at": row.active_window_end_at,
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
    background_tasks: BackgroundTasks,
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
                select(XYAccount)
                .where(
                    XYAccount.status == "active",
                    XYAccount.cookie.isnot(None),
                    XYAccount.cookie != "",
                )
                .order_by(XYAccount.id)
            )
        ).scalars().all()
    )
    batch_id = uuid.uuid4().hex
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    queue_result = await _queue_sync_batch(
        session,
        accounts=accounts,
        trigger_source="scheduled",
        batch_id=batch_id,
        started_at=started_at,
    )
    targets = queue_result["targets"]
    if targets:
        background_tasks.add_task(
            _execute_sync_batch,
            targets=targets,
            trigger_source="scheduled",
            batch_id=batch_id,
            started_at=started_at,
        )
    return {
        "success": True,
        "code": "CONVERSATION_SYNC_SCHEDULED_COMPLETE",
        "data": {
            "batch_id": batch_id,
            "accounts": len(accounts),
            "queued": len(targets),
            "already_running": queue_result["already_running"],
            "deferred": queue_result["deferred"],
            "conversations": 0,
            "failures": 0,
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


@router.get("/queue")
async def queue(
    status_filter: Literal["all", "active", "failed", "completed"] = Query(
        default="all", alias="status"
    ),
    limit: int = Query(default=50, ge=1, le=100),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    conditions = [
        ConversationSyncRun.platform_user_id == current.id,
        ConversationSyncRun.scope == "account_batch",
    ]
    if status_filter == "active":
        conditions.append(ConversationSyncRun.status.in_(("queued", "running")))
    elif status_filter == "failed":
        conditions.append(ConversationSyncRun.status.in_(("failed", "partial")))
    elif status_filter == "completed":
        conditions.append(ConversationSyncRun.status == "success")
    rows = list(
        (
            await session.execute(
                select(ConversationSyncRun)
                .where(*conditions)
                .order_by(desc(ConversationSyncRun.started_at), desc(ConversationSyncRun.id))
                .limit(limit)
            )
        ).scalars().all()
    )
    accounts = list(
        (
            await session.execute(
                select(XYAccount).where(XYAccount.owner_id == current.id)
            )
        ).scalars().all()
    )
    account_map = {row.account_id: row for row in accounts}
    connected_ids = get_im_session_manager().get_connected_account_ids()
    queued_rows = sorted(
        (row for row in rows if row.status == "queued"), key=lambda row: (row.started_at, row.id)
    )
    positions = {row.id: index + 1 for index, row in enumerate(queued_rows)}
    status_counts = dict(
        (
            await session.execute(
                select(ConversationSyncRun.status, func.count(ConversationSyncRun.id))
                .where(
                    ConversationSyncRun.platform_user_id == current.id,
                    ConversationSyncRun.scope == "account_batch",
                )
                .group_by(ConversationSyncRun.status)
            )
        ).all()
    )
    items = []
    for row in rows:
        account = account_map.get(row.account_id)
        items.append(
            {
                **_queue_view(row, queue_position=positions.get(row.id)),
                "account_display_name": (
                    account.display_name or account.remark or account.account_id
                    if account
                    else row.account_id
                ),
                "account_connected": row.account_id in connected_ids,
            }
        )
    return {
        "summary": {
            "queued": int(status_counts.get("queued", 0)),
            "running": int(status_counts.get("running", 0)),
            "failed": int(status_counts.get("failed", 0) + status_counts.get("partial", 0)),
            "completed": int(status_counts.get("success", 0)),
        },
        "items": items,
    }


@router.get("/queue/{sync_run_id}")
async def queue_detail(
    sync_run_id: str,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    root = (
        await session.execute(
            select(ConversationSyncRun).where(
                ConversationSyncRun.sync_run_id == sync_run_id,
                ConversationSyncRun.platform_user_id == current.id,
                ConversationSyncRun.scope == "account_batch",
            )
        )
    ).scalar_one_or_none()
    if root is None:
        raise HTTPException(status_code=404, detail={"code": "CONVERSATION_SYNC_RUN_NOT_FOUND"})
    child_conditions = [
        ConversationSyncRun.platform_user_id == current.id,
        ConversationSyncRun.batch_id == root.batch_id,
        ConversationSyncRun.scope != "account_batch",
    ]
    child_counts = dict(
        (
            await session.execute(
                select(ConversationSyncRun.status, func.count(ConversationSyncRun.id))
                .where(*child_conditions)
                .group_by(ConversationSyncRun.status)
            )
        ).all()
    )
    failures = list(
        (
            await session.execute(
                select(ConversationSyncRun)
                .where(
                    *child_conditions,
                    ConversationSyncRun.status.in_(("failed", "partial")),
                )
                .order_by(desc(ConversationSyncRun.started_at), desc(ConversationSyncRun.id))
                .limit(30)
            )
        ).scalars().all()
    )
    recent_children = list(
        (
            await session.execute(
                select(ConversationSyncRun)
                .where(*child_conditions)
                .order_by(desc(ConversationSyncRun.started_at), desc(ConversationSyncRun.id))
                .limit(30)
            )
        ).scalars().all()
    )
    account = (
        await session.execute(
            select(XYAccount).where(
                XYAccount.owner_id == current.id,
                XYAccount.account_id == root.account_id,
            )
        )
    ).scalar_one_or_none()
    return {
        "job": {
            **_queue_view(root),
            "account_display_name": (
                account.display_name or account.remark or account.account_id
                if account
                else root.account_id
            ),
            "account_connected": root.account_id
            in get_im_session_manager().get_connected_account_ids(),
        },
        "children": {
            "total": sum(int(value) for value in child_counts.values()),
            "completed": int(child_counts.get("success", 0)),
            "partial": int(child_counts.get("partial", 0)),
            "failed": int(child_counts.get("failed", 0)),
        },
        "failures": [_run_view(row) for row in failures],
        "recent_children": [_run_view(row) for row in recent_children],
    }


@router.post("/queue/{sync_run_id}/retry")
async def retry_queue_job(
    sync_run_id: str,
    background_tasks: BackgroundTasks,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    source = (
        await session.execute(
            select(ConversationSyncRun).where(
                ConversationSyncRun.sync_run_id == sync_run_id,
                ConversationSyncRun.platform_user_id == current.id,
                ConversationSyncRun.scope == "account_batch",
            )
        )
    ).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=404, detail={"code": "CONVERSATION_SYNC_RUN_NOT_FOUND"})
    if source.status not in {"failed", "partial"}:
        raise HTTPException(status_code=409, detail={"code": "CONVERSATION_SYNC_RETRY_NOT_ALLOWED"})
    diagnostic = _diagnostic(source.error_code)
    if diagnostic and not diagnostic["retryable"]:
        raise HTTPException(status_code=409, detail={"code": "CONVERSATION_SYNC_RETRY_NOT_ALLOWED"})
    account = await _owned_account(session, current.id, source.account_id)
    batch_id = uuid.uuid4().hex
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    queue_result = await _queue_sync_batch(
        session,
        accounts=[account],
        trigger_source="manual_retry",
        batch_id=batch_id,
        started_at=started_at,
        requested_by=current.id,
        retry_of_by_account={account.account_id: source},
    )
    targets = queue_result["targets"]
    if not targets:
        raise HTTPException(status_code=409, detail={"code": "CONVERSATION_SYNC_ALREADY_RUNNING"})
    background_tasks.add_task(
        _execute_sync_batch,
        targets=targets,
        trigger_source="manual_retry",
        batch_id=batch_id,
        started_at=started_at,
    )
    queued_run = (
        await session.execute(
            select(ConversationSyncRun).where(
                ConversationSyncRun.batch_id == batch_id,
                ConversationSyncRun.account_id == account.account_id,
                ConversationSyncRun.scope == "account_batch",
            )
        )
    ).scalar_one()
    return _queue_view(queued_run, queue_position=1)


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
    message_counts: dict[int, int] = {}
    cursor_by_key: dict[tuple[str, str], ConversationSyncCursor] = {}
    if rows:
        message_counts = {
            int(conversation_id): int(count)
            for conversation_id, count in (
                await session.execute(
                    select(
                        CanonicalConversationMessage.conversation_id,
                        func.count(CanonicalConversationMessage.id),
                    )
                    .where(
                        CanonicalConversationMessage.platform_user_id == current.id,
                        CanonicalConversationMessage.conversation_id.in_([row.id for row in rows]),
                    )
                    .group_by(CanonicalConversationMessage.conversation_id)
                )
            ).all()
        }
        cursor_rows = (
            await session.execute(
                select(ConversationSyncCursor).where(
                    ConversationSyncCursor.platform_user_id == current.id,
                    ConversationSyncCursor.scope == "messages",
                    ConversationSyncCursor.account_id.in_({row.account_id for row in rows}),
                    ConversationSyncCursor.platform_conversation_id.in_(
                        {row.platform_conversation_id for row in rows}
                    ),
                )
            )
        ).scalars().all()
        cursor_by_key = {
            (row.account_id, row.platform_conversation_id): row for row in cursor_rows
        }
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
                "message_count": message_counts.get(row.id, 0),
                "remote_updated_at": row.remote_updated_at,
                "last_message_at": row.last_message_at,
                "message_sync": (
                    {
                        "backfill_completed": cursor_by_key[
                            (row.account_id, row.platform_conversation_id)
                        ].backfill_completed,
                        "resumable": bool(
                            cursor_by_key[(row.account_id, row.platform_conversation_id)].remote_cursor
                        ),
                        "last_success_at": cursor_by_key[
                            (row.account_id, row.platform_conversation_id)
                        ].last_success_at,
                        "last_attempt_at": cursor_by_key[
                            (row.account_id, row.platform_conversation_id)
                        ].last_attempt_at,
                        "last_error_code": cursor_by_key[
                            (row.account_id, row.platform_conversation_id)
                        ].last_error_code,
                    }
                    if (row.account_id, row.platform_conversation_id) in cursor_by_key
                    else None
                ),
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
        event_id=uuid.uuid4().hex,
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


@router.get("/overview")
async def overview(
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    accounts = await _available_accounts(session, current.id)
    account_ids = [row.account_id for row in accounts]
    conversations_by_account: dict[str, list[CanonicalConversation]] = {
        account_id: [] for account_id in account_ids
    }
    cursors_by_account: dict[str, list[ConversationSyncCursor]] = {
        account_id: [] for account_id in account_ids
    }
    message_counts: dict[str, int] = {account_id: 0 for account_id in account_ids}
    if account_ids:
        conversation_rows = list(
            (
                await session.execute(
                    select(CanonicalConversation).where(
                        CanonicalConversation.platform_user_id == current.id,
                        CanonicalConversation.account_id.in_(account_ids),
                    )
                )
            ).scalars().all()
        )
        for row in conversation_rows:
            conversations_by_account[row.account_id].append(row)
        cursor_rows = list(
            (
                await session.execute(
                    select(ConversationSyncCursor).where(
                        ConversationSyncCursor.platform_user_id == current.id,
                        ConversationSyncCursor.account_id.in_(account_ids),
                    )
                )
            ).scalars().all()
        )
        for row in cursor_rows:
            cursors_by_account[row.account_id].append(row)
        counts = (
            await session.execute(
                select(
                    CanonicalConversationMessage.account_id,
                    func.count(CanonicalConversationMessage.id),
                )
                .where(
                    CanonicalConversationMessage.platform_user_id == current.id,
                    CanonicalConversationMessage.account_id.in_(account_ids),
                )
                .group_by(CanonicalConversationMessage.account_id)
            )
        ).all()
        message_counts.update({account_id: int(count) for account_id, count in counts})

    connected_ids = get_im_session_manager().get_connected_account_ids()
    items = []
    for account in accounts:
        account_conversations = conversations_by_account[account.account_id]
        account_cursors = cursors_by_account[account.account_id]
        list_cursor = next((row for row in account_cursors if row.scope == "conversations"), None)
        message_cursors = [row for row in account_cursors if row.scope == "messages"]
        active_root = (
            await session.execute(
                select(ConversationSyncRun)
                .where(
                    ConversationSyncRun.platform_user_id == current.id,
                    ConversationSyncRun.account_id == account.account_id,
                    ConversationSyncRun.scope == "account_batch",
                    ConversationSyncRun.status.in_(("queued", "running")),
                )
                .order_by(desc(ConversationSyncRun.started_at))
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_run = active_root or (
            await session.execute(
                select(ConversationSyncRun)
                .where(
                    ConversationSyncRun.platform_user_id == current.id,
                    ConversationSyncRun.account_id == account.account_id,
                    ConversationSyncRun.scope == "account_batch",
                )
                .order_by(
                    desc(
                        func.coalesce(
                            ConversationSyncRun.finished_at,
                            ConversationSyncRun.started_at,
                        )
                    ),
                    desc(ConversationSyncRun.id),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        pending = sum(bool(row.needs_message_sync) for row in account_conversations)
        failed_cursors = sum(bool(row.last_error_code) for row in account_cursors)
        resumable = sum(bool(row.remote_cursor) for row in account_cursors)
        completed_cursors = sum(bool(row.backfill_completed and not row.remote_cursor) for row in message_cursors)
        if active_root:
            sync_state = "running"
        elif failed_cursors:
            sync_state = "failed"
        elif resumable or pending or (list_cursor and not list_cursor.backfill_completed):
            sync_state = "partial"
        elif list_cursor and list_cursor.backfill_completed:
            sync_state = "completed"
        else:
            sync_state = "never"
        items.append(
            {
                "account_id": account.account_id,
                "display_name": account.display_name or account.remark or account.account_id,
                "account_status": account.status or "unknown",
                "account_connected": account.account_id in connected_ids,
                "sync_state": sync_state,
                "conversation_total": len(account_conversations),
                "conversation_pending": pending,
                "message_total": message_counts[account.account_id],
                "message_cursor_total": len(message_cursors),
                "message_backfill_completed": completed_cursors,
                "resumable_scope_count": resumable,
                "failed_scope_count": failed_cursors,
                "last_success_at": max(
                    (row.last_success_at for row in account_cursors if row.last_success_at),
                    default=None,
                ),
                "last_attempt_at": max(
                    (row.last_attempt_at for row in account_cursors if row.last_attempt_at),
                    default=None,
                ),
                "latest_run": _run_view(latest_run) if latest_run else None,
            }
        )
    return {
        "summary": {
            "account_total": len(items),
            "account_completed": sum(row["sync_state"] == "completed" for row in items),
            "account_attention": sum(row["sync_state"] in {"failed", "partial"} for row in items),
            "conversation_total": sum(row["conversation_total"] for row in items),
            "message_total": sum(row["message_total"] for row in items),
        },
        "items": items,
    }


@router.post("/accounts/sync")
async def sync_accounts(
    payload: AccountsSyncRequest,
    background_tasks: BackgroundTasks,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    accounts = await _available_accounts(session, current.id, payload.account_ids)
    batch_id = uuid.uuid4().hex
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    queue_result = await _queue_sync_batch(
        session,
        accounts=accounts,
        trigger_source="manual_all",
        batch_id=batch_id,
        started_at=started_at,
        requested_by=current.id,
    )
    targets = queue_result["targets"]
    if targets:
        background_tasks.add_task(
            _execute_sync_batch,
            targets=targets,
            trigger_source="manual_all",
            batch_id=batch_id,
            started_at=started_at,
        )
    return {
        "batch_id": batch_id,
        "started_at": started_at,
        "status": (
            "queued"
            if targets
            else "deferred"
            if queue_result["deferred"]
            else "already_running"
        ),
        "account_total": len(accounts),
        "account_queued": len(targets),
        "account_already_running": queue_result["already_running"],
        "account_deferred": queue_result["deferred"],
    }

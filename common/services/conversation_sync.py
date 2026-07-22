"""Incremental canonical conversation synchronization and provenance reconciliation."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.core.config import get_settings
from common.db.redis_client import distributed_lock
from common.models import (
    AgentApprovalAction,
    AgentConversation,
    AgentDraftSendAttempt,
    AgentReplyDraft,
    AgentRun,
    CanonicalConversation,
    CanonicalConversationMessage,
    ConversationMessageProvenance,
    ConversationSyncCursor,
    ConversationSyncRun,
    XYAutoReplyMessageLog,
)


AUTO_REPLY_MATCH_WINDOW_SECONDS = 10


class ConversationSyncError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def utc_now() -> datetime:
    # MySQL DATETIME does not preserve timezone offsets. Store UTC-naive values
    # consistently so a persisted cursor remains comparable after reload.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_message_content(content: str) -> str:
    """Stable, conservative normalization used only for identity/reconciliation."""
    return re.sub(r"\s+", " ", (content or "").strip()).casefold()


def normalized_content_hash(content: str) -> str:
    return hashlib.sha256(normalize_message_content(content).encode("utf-8")).hexdigest()


def remote_identity_key(message: "RemoteMessage") -> tuple[str, str]:
    if message.platform_message_id:
        return f"id:{message.platform_message_id}", "high"
    material = "|".join(
        (
            message.sender_platform_id or "",
            message.message_type,
            message.created_at.isoformat(timespec="milliseconds"),
            normalized_content_hash(message.content),
        )
    )
    return f"fallback:{hashlib.sha256(material.encode('utf-8')).hexdigest()}", "low"


@dataclass(frozen=True)
class RemoteConversation:
    platform_conversation_id: str
    counterparty_id: str | None
    remote_updated_at: datetime | None
    last_message_at: datetime | None
    counterparty_name: str | None = None
    item_id: str | None = None
    item_title: str | None = None
    last_message_preview: str | None = None


@dataclass(frozen=True)
class RemoteMessage:
    platform_conversation_id: str
    platform_message_id: str | None
    client_message_id: str | None
    sender_platform_id: str | None
    sender_role: str
    direction: str
    message_type: str
    content: str
    created_at: datetime
    sender_name: str | None = None
    updated_at: datetime | None = None
    delivery_status: str = "observed"
    is_recalled: bool = False
    is_edited: bool = False
    attachment_count: int = 0
    attachment_fingerprints: tuple[str, ...] = ()


@dataclass(frozen=True)
class RemotePage:
    items: tuple[RemoteConversation | RemoteMessage, ...]
    next_cursor: str | None
    has_more: bool


class ConversationSyncProvider(Protocol):
    async def list_conversations(self, *, cursor: str | None, limit: int) -> RemotePage: ...

    async def list_messages(
        self, *, platform_conversation_id: str, cursor: str | None, limit: int
    ) -> RemotePage: ...


def prefer_display_name(current: str | None, incoming: str | None) -> str | None:
    """Keep the most useful non-secret display name without downgrading it."""
    existing = (current or "").strip()
    candidate = (incoming or "").strip()
    if not candidate:
        return existing or None
    if existing and "***" not in existing and "***" in candidate:
        return existing
    return candidate[:160]


def can_manually_correct_message_origin(message: Any) -> bool:
    """Allow review only for unresolved, low-confidence seller observations."""
    return bool(
        getattr(message, "sender_role", None) == "seller"
        and not bool(getattr(message, "is_recalled", False))
        and getattr(message, "origin_confidence", None) != "high"
        and getattr(message, "reconciliation_status", None) in {"ambiguous", "unmatched"}
    )


@dataclass(frozen=True)
class ConversationSyncSettings:
    page_size: int = 50
    max_pages: int = 20
    overlap_seconds: int = 300
    lookback_days: int = 1
    reconciliation_window_seconds: int = 120
    automatic_reply_match_window_seconds: int = AUTO_REPLY_MATCH_WINDOW_SECONDS
    lock_seconds: int = 180

    @classmethod
    def configured(cls) -> "ConversationSyncSettings":
        settings = get_settings()
        return cls(
            page_size=settings.conversation_sync_page_size,
            max_pages=settings.conversation_sync_max_pages,
            overlap_seconds=settings.conversation_sync_overlap_seconds,
            lookback_days=max(1, settings.conversation_sync_lookback_days),
            reconciliation_window_seconds=settings.conversation_reconciliation_window_seconds,
            lock_seconds=settings.conversation_sync_lock_seconds,
        )


@dataclass
class SyncCounters:
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    deduplicated: int = 0
    ambiguous: int = 0
    page_count: int = 0
    truncated: bool = False
    events: dict[str, int] = field(default_factory=dict)

    def event(self, name: str, amount: int = 1) -> None:
        self.events[name] = self.events.get(name, 0) + amount


@dataclass(frozen=True)
class SyncWindow:
    mode: str
    start_at: datetime | None
    end_at: datetime
    resume_cursor: str | None


def plan_sync_window(
    cursor: ConversationSyncCursor,
    *,
    started_at: datetime,
    lookback_days: int,
) -> SyncWindow:
    """Choose a durable full-backfill, resume, or day-overlap window."""
    if cursor.remote_cursor:
        return SyncWindow(
            mode="resume_window" if cursor.backfill_completed else "resume_backfill",
            start_at=cursor.active_window_start_at,
            end_at=cursor.active_window_end_at or started_at,
            resume_cursor=cursor.remote_cursor,
        )
    if not cursor.backfill_completed:
        return SyncWindow(
            mode="initial_backfill",
            start_at=None,
            end_at=started_at,
            resume_cursor=None,
        )
    return SyncWindow(
        mode="incremental_day",
        start_at=started_at - timedelta(days=lookback_days),
        end_at=started_at,
        resume_cursor=None,
    )


def default_remote_origin(message: RemoteMessage, identity_confidence: str) -> dict[str, object]:
    if message.sender_role == "buyer":
        return {
            "content_origin": "human",
            "dispatch_origin": "external_unknown",
            "reply_type": "human",
            "origin_confidence": identity_confidence,
        }
    if message.sender_role == "system":
        return {
            "content_origin": "system",
            "dispatch_origin": "system",
            "reply_type": "unknown",
            "origin_confidence": "high",
        }
    if message.sender_role == "seller":
        return {
            "content_origin": "imported_unknown",
            "dispatch_origin": "external_unknown",
            "reply_type": "probable_human" if identity_confidence == "high" else "unknown",
            "origin_confidence": "low",
        }
    return {
        "content_origin": "imported_unknown",
        "dispatch_origin": "external_unknown",
        "reply_type": "unknown",
        "origin_confidence": "low",
    }


class ConversationSyncService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        platform_user_id: int,
        account_id: str,
        provider: ConversationSyncProvider,
        settings: ConversationSyncSettings | None = None,
    ):
        self.session = session
        self.platform_user_id = platform_user_id
        self.account_id = account_id
        self.provider = provider
        self.settings = settings or ConversationSyncSettings.configured()

    async def sync_conversations(
        self,
        *,
        trigger_source: str = "manual",
        batch_id: str | None = None,
        window_end_at: datetime | None = None,
    ) -> ConversationSyncRun:
        return await self._with_run_and_lock(
            scope="conversations",
            platform_conversation_id=None,
            trigger_source=trigger_source,
            batch_id=batch_id,
            window_end_at=window_end_at,
            operation=self._sync_conversations_locked,
        )

    async def sync_messages(
        self,
        *,
        platform_conversation_id: str,
        trigger_source: str = "manual",
        batch_id: str | None = None,
        window_end_at: datetime | None = None,
    ) -> ConversationSyncRun:
        if not platform_conversation_id or len(platform_conversation_id) > 160:
            raise ConversationSyncError("CONVERSATION_SYNC_INVALID_ID", "会话 ID 无效")

        async def operation(run: ConversationSyncRun, counters: SyncCounters) -> None:
            await self._sync_messages_locked(platform_conversation_id, run, counters)

        return await self._with_run_and_lock(
            scope="messages",
            platform_conversation_id=platform_conversation_id,
            trigger_source=trigger_source,
            batch_id=batch_id,
            window_end_at=window_end_at,
            operation=operation,
        )

    async def _with_run_and_lock(
        self,
        *,
        scope: str,
        platform_conversation_id: str | None,
        trigger_source: str,
        batch_id: str | None,
        window_end_at: datetime | None,
        operation,
    ) -> ConversationSyncRun:
        started = utc_now()
        effective_window_end = window_end_at or started
        run = ConversationSyncRun(
            sync_run_id=uuid.uuid4().hex,
            platform_user_id=self.platform_user_id,
            account_id=self.account_id,
            scope=scope,
            platform_conversation_id=platform_conversation_id,
            batch_id=batch_id,
            trigger_source=trigger_source,
            window_end_at=effective_window_end,
            started_at=started,
            status="running",
            safe_event_counts_json={"sync_started": 1},
        )
        self.session.add(run)
        await self.session.commit()
        run_db_id = run.id
        counters = SyncCounters(events={"sync_started": 1})
        lock_name = ":".join(
            (
                "conversation_sync",
                str(self.platform_user_id),
                self.account_id,
                scope,
                platform_conversation_id or "account",
            )
        )
        try:
            async with distributed_lock(
                lock_name,
                expire=self.settings.lock_seconds,
                blocking=False,
                timeout=0,
            ) as lock:
                if not lock.is_locked:
                    raise ConversationSyncError("CONVERSATION_SYNC_LOCKED", "同一同步范围已有任务运行")
                await operation(run, counters)
                run.status = "partial" if counters.truncated else "success"
                run.finished_at = utc_now()
                self._apply_counters(run, counters)
                await self.session.commit()
                return run
        except Exception as exc:
            failed_sync_mode = run.sync_mode
            failed_window_start_at = run.window_start_at
            failed_window_end_at = run.window_end_at
            await self.session.rollback()
            persisted = (
                await self.session.execute(
                    select(ConversationSyncRun).where(ConversationSyncRun.id == run_db_id)
                )
            ).scalar_one()
            persisted.status = "failed"
            persisted.sync_mode = failed_sync_mode
            persisted.window_start_at = failed_window_start_at
            persisted.window_end_at = failed_window_end_at
            persisted.finished_at = utc_now()
            persisted.error_code = getattr(exc, "code", "CONVERSATION_SYNC_FAILED")
            counters.event("sync_failed")
            self._apply_counters(persisted, counters)
            await self._mark_cursor_failure(scope, platform_conversation_id, persisted.error_code)
            await self.session.commit()
            if isinstance(exc, ConversationSyncError):
                raise
            raise ConversationSyncError("CONVERSATION_SYNC_FAILED", "会话同步失败") from exc

    @staticmethod
    def _apply_counters(run: ConversationSyncRun, counters: SyncCounters) -> None:
        run.fetched_count = counters.fetched
        run.inserted_count = counters.inserted
        run.updated_count = counters.updated
        run.deduplicated_count = counters.deduplicated
        run.ambiguous_count = counters.ambiguous
        run.page_count = counters.page_count
        run.truncated = counters.truncated
        run.safe_event_counts_json = dict(counters.events)

    async def _cursor(self, scope: str, platform_conversation_id: str | None) -> ConversationSyncCursor:
        key = platform_conversation_id or ""
        row = (
            await self.session.execute(
                select(ConversationSyncCursor)
                .where(
                    ConversationSyncCursor.platform_user_id == self.platform_user_id,
                    ConversationSyncCursor.account_id == self.account_id,
                    ConversationSyncCursor.scope == scope,
                    ConversationSyncCursor.platform_conversation_id == key,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            row = ConversationSyncCursor(
                platform_user_id=self.platform_user_id,
                account_id=self.account_id,
                scope=scope,
                platform_conversation_id=key,
            )
            self.session.add(row)
            await self.session.flush()
        row.last_attempt_at = utc_now()
        return row

    async def _mark_cursor_failure(
        self, scope: str, platform_conversation_id: str | None, error_code: str
    ) -> None:
        cursor = await self._cursor(scope, platform_conversation_id)
        cursor.consecutive_failures += 1
        cursor.last_error_code = error_code

    async def _sync_conversations_locked(
        self, run: ConversationSyncRun, counters: SyncCounters
    ) -> None:
        cursor_row = await self._cursor("conversations", None)
        window = plan_sync_window(
            cursor_row,
            started_at=run.window_end_at or run.started_at,
            lookback_days=self.settings.lookback_days,
        )
        run.sync_mode = window.mode
        run.window_start_at = window.start_at
        run.window_end_at = window.end_at
        remote_cursor = window.resume_cursor
        newest_seen = cursor_row.watermark_at
        completed = False
        for _ in range(self.settings.max_pages):
            page = await self.provider.list_conversations(
                cursor=remote_cursor, limit=self.settings.page_size
            )
            counters.page_count += 1
            conversations = [row for row in page.items if isinstance(row, RemoteConversation)]
            counters.fetched += len(conversations)
            counters.event("conversations_fetched", len(conversations))
            stop = False
            for remote in conversations:
                if remote.remote_updated_at and remote.remote_updated_at > window.end_at:
                    continue
                if window.start_at and remote.remote_updated_at and remote.remote_updated_at < window.start_at:
                    stop = True
                    continue
                row = (
                    await self.session.execute(
                        select(CanonicalConversation).where(
                            CanonicalConversation.platform_user_id == self.platform_user_id,
                            CanonicalConversation.account_id == self.account_id,
                            CanonicalConversation.platform_conversation_id
                            == remote.platform_conversation_id,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = CanonicalConversation(
                        platform_user_id=self.platform_user_id,
                        account_id=self.account_id,
                        platform_conversation_id=remote.platform_conversation_id,
                        counterparty_id=remote.counterparty_id,
                        counterparty_name=remote.counterparty_name,
                        item_id=remote.item_id,
                        item_title=remote.item_title,
                        last_message_preview=remote.last_message_preview,
                        remote_updated_at=remote.remote_updated_at,
                        last_message_at=remote.last_message_at,
                        needs_message_sync=True,
                    )
                    self.session.add(row)
                    counters.inserted += 1
                    counters.event("conversation_inserted")
                else:
                    merged_name = prefer_display_name(
                        row.counterparty_name, remote.counterparty_name
                    )
                    changed = (
                        row.remote_updated_at != remote.remote_updated_at
                        or row.counterparty_id != remote.counterparty_id
                        or row.counterparty_name != merged_name
                        or row.item_id != remote.item_id
                        or row.item_title != remote.item_title
                        or row.last_message_preview != remote.last_message_preview
                        or row.last_message_at != remote.last_message_at
                    )
                    row.counterparty_id = remote.counterparty_id
                    row.counterparty_name = merged_name
                    row.item_id = remote.item_id
                    row.item_title = remote.item_title
                    row.last_message_preview = remote.last_message_preview
                    row.remote_updated_at = remote.remote_updated_at
                    row.last_message_at = remote.last_message_at
                    row.needs_message_sync = row.needs_message_sync or changed
                    counters.updated += int(changed)
                if remote.remote_updated_at and (
                    newest_seen is None or remote.remote_updated_at > newest_seen
                ):
                    newest_seen = remote.remote_updated_at
            remote_cursor = page.next_cursor
            if page.has_more and not remote_cursor:
                raise ConversationSyncError(
                    "CONVERSATION_SYNC_INVALID_REMOTE_CURSOR",
                    "会话列表分页游标缺失",
                )
            if stop or not page.has_more:
                completed = True
                break
        if completed:
            cursor_row.remote_cursor = None
            cursor_row.active_window_start_at = None
            cursor_row.active_window_end_at = None
            cursor_row.backfill_completed = True
        else:
            cursor_row.remote_cursor = remote_cursor
            cursor_row.active_window_start_at = window.start_at
            cursor_row.active_window_end_at = window.end_at
            counters.truncated = True
            counters.event("page_limit_reached")
        cursor_row.watermark_at = newest_seen or utc_now()
        if completed:
            cursor_row.last_success_at = utc_now()
        cursor_row.consecutive_failures = 0
        cursor_row.last_error_code = None
        cursor_row.cursor_version += 1
        counters.event("cursor_advanced")

    async def _sync_messages_locked(
        self,
        platform_conversation_id: str,
        run: ConversationSyncRun,
        counters: SyncCounters,
    ) -> None:
        conversation = (
            await self.session.execute(
                select(CanonicalConversation).where(
                    CanonicalConversation.platform_user_id == self.platform_user_id,
                    CanonicalConversation.account_id == self.account_id,
                    CanonicalConversation.platform_conversation_id == platform_conversation_id,
                )
            )
        ).scalar_one_or_none()
        if conversation is None:
            conversation = CanonicalConversation(
                platform_user_id=self.platform_user_id,
                account_id=self.account_id,
                platform_conversation_id=platform_conversation_id,
                needs_message_sync=True,
            )
            self.session.add(conversation)
            await self.session.flush()

        cursor_row = await self._cursor("messages", platform_conversation_id)
        window = plan_sync_window(
            cursor_row,
            started_at=run.window_end_at or run.started_at,
            lookback_days=self.settings.lookback_days,
        )
        run.sync_mode = window.mode
        run.window_start_at = window.start_at
        run.window_end_at = window.end_at
        remote_cursor = window.resume_cursor
        newest_seen = cursor_row.watermark_at
        completed = False
        for _ in range(self.settings.max_pages):
            page = await self.provider.list_messages(
                platform_conversation_id=platform_conversation_id,
                cursor=remote_cursor,
                limit=self.settings.page_size,
            )
            counters.page_count += 1
            messages = [row for row in page.items if isinstance(row, RemoteMessage)]
            counters.fetched += len(messages)
            counters.event("messages_fetched", len(messages))
            stop = False
            for remote in messages:
                if remote.created_at > window.end_at:
                    continue
                if window.start_at and remote.created_at < window.start_at:
                    stop = True
                    continue
                if remote.sender_role == "buyer":
                    conversation.counterparty_name = prefer_display_name(
                        conversation.counterparty_name, remote.sender_name
                    )
                await self._upsert_message(conversation, remote, counters)
                if newest_seen is None or remote.created_at > newest_seen:
                    newest_seen = remote.created_at
            remote_cursor = page.next_cursor
            if page.has_more and not remote_cursor:
                raise ConversationSyncError(
                    "CONVERSATION_SYNC_INVALID_REMOTE_CURSOR",
                    "聊天记录分页游标缺失",
                )
            if stop or not page.has_more:
                completed = True
                break
        conversation.needs_message_sync = not completed
        conversation.last_message_at = newest_seen or conversation.last_message_at
        if completed:
            cursor_row.remote_cursor = None
            cursor_row.active_window_start_at = None
            cursor_row.active_window_end_at = None
            cursor_row.backfill_completed = True
        else:
            cursor_row.remote_cursor = remote_cursor
            cursor_row.active_window_start_at = window.start_at
            cursor_row.active_window_end_at = window.end_at
            counters.truncated = True
            counters.event("page_limit_reached")
        cursor_row.watermark_at = newest_seen or utc_now()
        if completed:
            cursor_row.last_success_at = utc_now()
        cursor_row.consecutive_failures = 0
        cursor_row.last_error_code = None
        cursor_row.cursor_version += 1
        counters.event("cursor_advanced")

    async def _upsert_message(
        self,
        conversation: CanonicalConversation,
        remote: RemoteMessage,
        counters: SyncCounters,
    ) -> CanonicalConversationMessage:
        identity_key, identity_confidence = remote_identity_key(remote)
        row = (
            await self.session.execute(
                select(CanonicalConversationMessage).where(
                    CanonicalConversationMessage.platform_user_id == self.platform_user_id,
                    CanonicalConversationMessage.account_id == self.account_id,
                    CanonicalConversationMessage.platform_conversation_id
                    == remote.platform_conversation_id,
                    CanonicalConversationMessage.remote_identity_key == identity_key,
                )
            )
        ).scalar_one_or_none()
        content_hash = normalized_content_hash(remote.content)
        origin = default_remote_origin(remote, identity_confidence)
        if row is None:
            row = CanonicalConversationMessage(
                platform_user_id=self.platform_user_id,
                account_id=self.account_id,
                conversation_id=conversation.id,
                platform_conversation_id=remote.platform_conversation_id,
                platform_message_id=remote.platform_message_id,
                remote_identity_key=identity_key,
                sender_role=remote.sender_role,
                direction=remote.direction,
                sender_platform_id=remote.sender_platform_id,
                message_type=remote.message_type,
                content=remote.content,
                content_normalized_hash=content_hash,
                attachment_summary_json={
                    "count": remote.attachment_count,
                    "fingerprints": list(remote.attachment_fingerprints),
                },
                origin_evidence_json={"identity": "platform_message_id" if remote.platform_message_id else "fallback_hash"},
                remote_created_at=remote.created_at,
                remote_updated_at=remote.updated_at,
                delivery_status=remote.delivery_status,
                is_recalled=remote.is_recalled,
                is_edited=remote.is_edited,
                **origin,
            )
            self.session.add(row)
            await self.session.flush()
            counters.inserted += 1
            counters.event("message_inserted")
        else:
            changed = any(
                (
                    row.content != remote.content,
                    row.remote_updated_at != remote.updated_at,
                    row.delivery_status != remote.delivery_status,
                    row.is_recalled != remote.is_recalled,
                    row.is_edited != remote.is_edited,
                )
            )
            if changed:
                row.content = remote.content
                row.content_normalized_hash = content_hash
                row.remote_updated_at = remote.updated_at
                row.delivery_status = remote.delivery_status
                row.is_recalled = remote.is_recalled
                row.is_edited = remote.is_edited
                row.revision += 1
                counters.updated += 1
                counters.event("message_updated")
            else:
                counters.deduplicated += 1
                counters.event("message_deduplicated")
        await self._reconcile(row, remote, counters)
        return row

    async def _reconcile(
        self,
        message: CanonicalConversationMessage,
        remote: RemoteMessage,
        counters: SyncCounters,
    ) -> None:
        if remote.sender_role != "seller":
            message.reconciliation_status = "not_applicable"
            return
        evidence = await self._deterministic_evidence(remote)
        method = None
        candidates: list[object] = []
        if evidence is not None:
            method = "provenance_id"
            candidates = [evidence]
        else:
            attempts = await self._send_attempt_candidates(remote)
            provenance = await self._automatic_dispatch_candidates(remote)
            composite_candidates = [*attempts, *provenance]
            if len(composite_candidates) == 1:
                method = "composite"
                candidates = composite_candidates
            elif len(composite_candidates) > 1:
                message.reconciliation_status = "ambiguous"
                message.origin_evidence_json = {"match_method": "composite", "candidate_count": len(composite_candidates)}
                counters.ambiguous += 1
                counters.event("message_ambiguous")
                self.session.add(
                    ConversationMessageProvenance(
                        event_id=uuid.uuid4().hex,
                        platform_user_id=self.platform_user_id,
                        account_id=self.account_id,
                        platform_conversation_id=remote.platform_conversation_id,
                        canonical_message_id=message.id,
                        event_type="message_ambiguous",
                        source_type="remote_sync",
                        match_method="composite",
                        match_confidence="low",
                        platform_message_id=remote.platform_message_id,
                        client_message_id=remote.client_message_id,
                        content_normalized_hash=message.content_normalized_hash,
                        candidate_count=len(composite_candidates),
                        safe_evidence_json={
                            "automatic_reply_window_seconds": self.settings.automatic_reply_match_window_seconds,
                            "draft_send_window_seconds": self.settings.reconciliation_window_seconds,
                        },
                    )
                )
                return
        if not candidates:
            return
        candidate = candidates[0]
        await self._apply_local_evidence(message, candidate, method or "unknown")
        counters.event("message_reconciled")

    async def _deterministic_evidence(self, remote: RemoteMessage):
        provenance_conditions = []
        if remote.platform_message_id:
            provenance_conditions.append(
                ConversationMessageProvenance.platform_message_id == remote.platform_message_id
            )
        if remote.client_message_id:
            provenance_conditions.append(
                ConversationMessageProvenance.client_message_id == remote.client_message_id
            )
        if not provenance_conditions and not remote.platform_message_id:
            return None
        provenance = None
        if provenance_conditions:
            provenance = (
                await self.session.execute(
                    select(ConversationMessageProvenance).where(
                        ConversationMessageProvenance.platform_user_id == self.platform_user_id,
                        ConversationMessageProvenance.account_id == self.account_id,
                        or_(*provenance_conditions),
                    )
                )
            ).scalars().first()
        if provenance:
            return provenance
        if remote.platform_message_id:
            return (
                await self.session.execute(
                    select(AgentDraftSendAttempt).where(
                        AgentDraftSendAttempt.platform_user_id == self.platform_user_id,
                        AgentDraftSendAttempt.external_message_id == remote.platform_message_id,
                    )
                )
            ).scalars().first()
        return None

    async def _send_attempt_candidates(self, remote: RemoteMessage) -> list[AgentDraftSendAttempt]:
        start = remote.created_at - timedelta(seconds=self.settings.reconciliation_window_seconds)
        end = remote.created_at + timedelta(seconds=self.settings.reconciliation_window_seconds)
        local_conversations = select(AgentConversation.id).where(
            AgentConversation.platform_user_id == self.platform_user_id,
            AgentConversation.cookie_id == self.account_id,
            AgentConversation.chat_id == remote.platform_conversation_id,
        )
        rows = (
            await self.session.execute(
                select(AgentDraftSendAttempt).where(
                    AgentDraftSendAttempt.platform_user_id == self.platform_user_id,
                    AgentDraftSendAttempt.conversation_id.in_(local_conversations),
                    AgentDraftSendAttempt.final_text_hash.in_((
                        normalized_content_hash(remote.content),
                        hashlib.sha256(remote.content.encode("utf-8")).hexdigest(),
                    )),
                    AgentDraftSendAttempt.created_at >= start,
                    AgentDraftSendAttempt.created_at <= end,
                    AgentDraftSendAttempt.status.in_(("confirmed_success", "unknown")),
                )
            )
        ).scalars().all()
        return list(rows)

    async def _automatic_dispatch_candidates(
        self, remote: RemoteMessage
    ) -> list[ConversationMessageProvenance]:
        window = self.settings.automatic_reply_match_window_seconds
        start = remote.created_at - timedelta(seconds=window)
        end = remote.created_at + timedelta(seconds=window)
        # Deployments that predate canonical provenance may still have a
        # successful automatic-reply log. Backfill only exact-content records
        # inside the same strict ten-second window; the operation is idempotent.
        logs = list(
            (
                await self.session.execute(
                    select(XYAutoReplyMessageLog).where(
                        XYAutoReplyMessageLog.owner_id == self.platform_user_id,
                        XYAutoReplyMessageLog.account_id == self.account_id,
                        XYAutoReplyMessageLog.chat_id == remote.platform_conversation_id,
                        XYAutoReplyMessageLog.send_status == "success",
                        XYAutoReplyMessageLog.created_at >= start,
                        XYAutoReplyMessageLog.created_at <= end,
                    )
                )
            ).scalars().all()
        )
        expected_hash = normalized_content_hash(remote.content)
        for log in logs:
            for content in automatic_reply_text_segments(log):
                if normalized_content_hash(content) == expected_hash:
                    await record_automatic_dispatch_evidence(self.session, log)
                    break
        await self.session.flush()
        rows = (
            await self.session.execute(
                select(ConversationMessageProvenance).where(
                    ConversationMessageProvenance.platform_user_id == self.platform_user_id,
                    ConversationMessageProvenance.account_id == self.account_id,
                    ConversationMessageProvenance.platform_conversation_id
                    == remote.platform_conversation_id,
                    ConversationMessageProvenance.source_type.in_(
                        ("rule_template_dispatch", "agent_ai_dispatch")
                    ),
                    ConversationMessageProvenance.content_normalized_hash
                    == normalized_content_hash(remote.content),
                    ConversationMessageProvenance.created_at >= start,
                    ConversationMessageProvenance.created_at <= end,
                )
            )
        ).scalars().all()
        return list(rows)

    async def _apply_local_evidence(self, message, evidence, method: str) -> None:
        provenance = evidence if isinstance(evidence, ConversationMessageProvenance) else None
        attempt = None
        if isinstance(evidence, AgentDraftSendAttempt):
            attempt = evidence
        elif provenance and provenance.send_attempt_id:
            attempt = await self.session.get(AgentDraftSendAttempt, provenance.send_attempt_id)

        if provenance and provenance.source_type == "human_action" and not attempt:
            message.content_origin = "human"
            message.dispatch_origin = "human_action"
            message.reply_type = "human"
            message.origin_confidence = "high"
            message.reconciliation_status = "reconciled"
            provenance.canonical_message_id = message.id
            provenance.match_method = method
            provenance.match_confidence = "high"
            return

        if provenance and provenance.source_type in {
            "rule_template_dispatch",
            "agent_ai_dispatch",
        } and not attempt:
            is_rule = provenance.source_type == "rule_template_dispatch"
            message.content_origin = "rule_template" if is_rule else "agent_ai"
            message.dispatch_origin = "automatic"
            message.reply_type = "rule_automatic" if is_rule else "ai_automatic"
            message.origin_confidence = "high" if method == "provenance_id" else "medium"
            message.reconciliation_status = "reconciled"
            message.origin_evidence_json = {
                "match_method": method,
                "source_type": provenance.source_type,
            }
            provenance.canonical_message_id = message.id
            provenance.match_method = method
            provenance.match_confidence = message.origin_confidence
            return

        if not attempt:
            return
        draft = await self.session.get(AgentReplyDraft, attempt.draft_id)
        run = await self.session.get(AgentRun, draft.agent_run_id) if draft else None
        edited = bool(draft and draft.edited_content and normalize_message_content(draft.edited_content) != normalize_message_content(draft.content))
        message.content_origin = "agent_ai_edited" if edited else "agent_ai"
        message.dispatch_origin = "human_action" if await self._has_human_approval(draft) else "automatic"
        message.reply_type = "ai_assisted_human" if message.dispatch_origin == "human_action" else "ai_automatic"
        message.origin_confidence = "high" if method != "composite" else "medium"
        message.reconciliation_status = "reconciled"
        message.agent_run_id = run.id if run else None
        message.agent_draft_id = draft.id if draft else None
        message.send_attempt_id = attempt.id
        message.origin_evidence_json = {
            "match_method": method,
            "edited": edited,
            "send_certainty": attempt.result_certainty,
        }
        event = provenance or ConversationMessageProvenance(
            event_id=uuid.uuid4().hex,
            platform_user_id=self.platform_user_id,
            account_id=self.account_id,
            platform_conversation_id=message.platform_conversation_id,
            event_type="message_reconciled",
            source_type="agent_send",
            match_confidence=message.origin_confidence,
            platform_message_id=message.platform_message_id,
            content_normalized_hash=message.content_normalized_hash,
            agent_run_id=message.agent_run_id,
            agent_draft_id=message.agent_draft_id,
            send_attempt_id=message.send_attempt_id,
            safe_evidence_json={"edited": edited},
        )
        event.canonical_message_id = message.id
        event.match_method = method
        event.match_confidence = message.origin_confidence
        if provenance is None:
            self.session.add(event)

    async def _has_human_approval(self, draft: AgentReplyDraft | None) -> bool:
        if not draft:
            return False
        return (
            await self.session.execute(
                select(AgentApprovalAction.id).where(
                    AgentApprovalAction.draft_id == draft.id,
                    AgentApprovalAction.action.in_(("approve", "edit")),
                )
            )
        ).first() is not None


async def record_human_dispatch_evidence(
    session: AsyncSession,
    *,
    platform_user_id: int,
    account_id: str,
    platform_conversation_id: str,
    platform_message_id: str | None,
    client_message_id: str | None,
    content: str,
) -> ConversationMessageProvenance:
    """Record a successful system-internal human action without claiming remote observation."""
    row = ConversationMessageProvenance(
        event_id=uuid.uuid4().hex,
        platform_user_id=platform_user_id,
        account_id=account_id,
        platform_conversation_id=platform_conversation_id,
        event_type="local_human_dispatch_recorded",
        source_type="human_action",
        match_method="platform_message_id" if platform_message_id else "client_message_id",
        match_confidence="high" if platform_message_id or client_message_id else "medium",
        platform_message_id=platform_message_id,
        client_message_id=client_message_id,
        content_normalized_hash=normalized_content_hash(content),
        safe_evidence_json={"dispatch_recorded": True},
    )
    session.add(row)
    await session.flush()
    return row


def automatic_reply_text_segments(record: XYAutoReplyMessageLog) -> tuple[str, ...]:
    segments = tuple(
        str(item.get("content") or "").strip()
        for item in (record.reply_segments or ())
        if isinstance(item, dict)
        and item.get("mode") == "text"
        and str(item.get("content") or "").strip()
    )
    if segments:
        return segments
    fallback = str(record.reply_text or "").strip()
    return (fallback,) if fallback else ()


async def record_automatic_dispatch_evidence(
    session: AsyncSession,
    record: XYAutoReplyMessageLog,
) -> tuple[ConversationMessageProvenance, ...]:
    """Persist exact, safe provenance for one successful automatic reply log."""
    if (
        record.send_status != "success"
        or not record.owner_id
        or not record.account_id
        or not record.chat_id
    ):
        return ()
    source_type = (
        "agent_ai_dispatch"
        if record.reply_strategy == "ai"
        else "rule_template_dispatch"
    )
    output: list[ConversationMessageProvenance] = []
    for index, content in enumerate(automatic_reply_text_segments(record)):
        event_id = f"auto-reply-log:{record.id}:{index}"
        existing = (
            await session.execute(
                select(ConversationMessageProvenance).where(
                    ConversationMessageProvenance.event_id == event_id
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            output.append(existing)
            continue
        row = ConversationMessageProvenance(
            event_id=event_id,
            platform_user_id=record.owner_id,
            account_id=record.account_id,
            platform_conversation_id=record.chat_id,
            event_type="local_automatic_dispatch_recorded",
            source_type=source_type,
            match_method="content_time_window",
            match_confidence="medium",
            content_normalized_hash=normalized_content_hash(content),
            safe_evidence_json={
                "auto_reply_log_id": record.id,
                "reply_strategy": record.reply_strategy,
                "segment_index": index,
                "match_window_seconds": AUTO_REPLY_MATCH_WINDOW_SECONDS,
            },
            # The matching contract is based on the automatic-reply record
            # time, not the later provenance-backfill time.
            created_at=record.created_at,
        )
        session.add(row)
        output.append(row)
    await session.flush()
    return tuple(output)


async def record_remote_incoming_observation(
    session: AsyncSession,
    *,
    platform_user_id: int,
    account_id: str,
    platform_conversation_id: str,
    platform_message_id: str,
    sender_platform_id: str | None,
    content: str,
    observed_at: datetime | None = None,
) -> CanonicalConversationMessage:
    """Persist a stable-ID incoming WebSocket observation idempotently."""
    conversation = (
        await session.execute(
            select(CanonicalConversation).where(
                CanonicalConversation.platform_user_id == platform_user_id,
                CanonicalConversation.account_id == account_id,
                CanonicalConversation.platform_conversation_id == platform_conversation_id,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        conversation = CanonicalConversation(
            platform_user_id=platform_user_id,
            account_id=account_id,
            platform_conversation_id=platform_conversation_id,
            counterparty_id=sender_platform_id,
            needs_message_sync=True,
        )
        session.add(conversation)
        await session.flush()
    identity_key = f"id:{platform_message_id}"
    row = (
        await session.execute(
            select(CanonicalConversationMessage).where(
                CanonicalConversationMessage.platform_user_id == platform_user_id,
                CanonicalConversationMessage.account_id == account_id,
                CanonicalConversationMessage.platform_conversation_id == platform_conversation_id,
                CanonicalConversationMessage.remote_identity_key == identity_key,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        created_at = observed_at or utc_now()
        row = CanonicalConversationMessage(
            platform_user_id=platform_user_id,
            account_id=account_id,
            conversation_id=conversation.id,
            platform_conversation_id=platform_conversation_id,
            platform_message_id=platform_message_id,
            remote_identity_key=identity_key,
            sender_role="buyer",
            direction="inbound",
            sender_platform_id=sender_platform_id,
            message_type="text",
            content=content,
            content_normalized_hash=normalized_content_hash(content),
            attachment_summary_json={"count": 0, "fingerprints": []},
            content_origin="human",
            dispatch_origin="external_unknown",
            reply_type="human",
            origin_confidence="high",
            origin_evidence_json={"identity": "platform_message_id", "source": "websocket_push"},
            reconciliation_status="not_applicable",
            remote_created_at=created_at,
            delivery_status="observed",
        )
        session.add(row)
        await session.flush()
        conversation.last_message_at = created_at
    return row

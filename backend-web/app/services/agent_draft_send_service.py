"""Durable, fail-closed delivery of human-approved Agent drafts.

Adapters never decide pricing and never receive credentials.  The service owns
the state transition and the database is the final idempotency boundary.
"""
from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.websocket_client import WebSocketServiceClient
from common.agent.pricing import draft_price_validation
from common.models import AgentApprovalAction, AgentConversation, AgentDraftSendAttempt, AgentFixtureNamespace, AgentReplyDraft, PricingQuoteDecision


class SendCertainty(StrEnum):
    CONFIRMED_SUCCESS = "confirmed_success"
    CONFIRMED_FAILURE = "confirmed_failure"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SendCommand:
    platform_user_id: int
    draft_id: int
    draft_version: int
    conversation_id: int
    chat_id: str
    account_id: str
    buyer_id_ref: str | None
    item_id: str | None
    final_text: str
    final_text_hash: str
    quote_id: str | None
    adapter_type: str
    idempotency_key: str
    send_attempt_id: int
    created_at: datetime
    fixture_namespace: str | None = None


@dataclass(frozen=True)
class SendResult:
    certainty: SendCertainty
    safe_error_code: str | None = None
    external_message_id: str | None = None


@dataclass(frozen=True)
class AgentDraftSendResult:
    """Compatibility projection for the old adapter unit contract only."""
    success: bool
    code: str | None = None


class DraftSendError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class DraftStateMachine:
    """The only service-layer authority for draft delivery status changes."""
    LEGAL = {
        "generating": {"pending"}, "pending": {"edited", "dismissed", "superseded", "sending"},
        "edited": {"dismissed", "superseded", "sending"}, "send_failed": {"sending"},
        # Historical rows can be left in this pre-send state by the previous
        # route implementation. They remain manually sendable.
        "approved": {"edited", "dismissed", "superseded", "sending"},
        "sending": {"sent", "send_failed", "send_unknown"},
        # An indeterminate delivery can only be resolved through the explicit
        # administrator reconciliation flow; it must never be retried as a
        # normal send.
        "send_unknown": {"sent", "send_failed"},
    }

    @classmethod
    def transition(cls, draft: AgentReplyDraft, target: str) -> None:
        if target not in cls.LEGAL.get(draft.status, set()):
            raise DraftSendError("AGENT_DRAFT_INVALID_TRANSITION")
        draft.status = target


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def stable_send_family(*, platform_user_id: int, draft_id: int, draft_version: int, conversation_id: int, final_text_hash: str, quote_id: str | None) -> str:
    return _hash("|".join((str(platform_user_id), str(draft_id), str(draft_version), str(conversation_id), final_text_hash, quote_id or "")))


class RealXianyuSendAdapter:
    """Thin wrapper around the existing internal protocol; it is never used for fixtures."""
    async def send(self, command: SendCommand) -> SendResult:
        if command.fixture_namespace or command.account_id.startswith("fixture:") or command.buyer_id_ref and command.buyer_id_ref.startswith("fixture:"):
            raise DraftSendError("AGENT_FIXTURE_REAL_SEND_FORBIDDEN")
        segments = [part.strip() for part in command.final_text.split("；") if part.strip()][:5] or [command.final_text]
        message_ids: list[str] = []
        sent_count = 0
        for segment in segments:
            response = await WebSocketServiceClient().send_message(
                command.account_id, command.chat_id, segment, wait_result=True,
            )
            if not isinstance(response, dict) or not response.get("success"):
                return SendResult(SendCertainty.UNKNOWN, "AGENT_SEND_PARTIAL" if sent_count else "AGENT_SEND_UNAVAILABLE")
            data = response.get("data") if isinstance(response.get("data"), dict) else {}
            if data.get("send_status") == "failed":
                return SendResult(SendCertainty.UNKNOWN if sent_count else SendCertainty.CONFIRMED_FAILURE, "AGENT_SEND_PARTIAL" if sent_count else "AGENT_SEND_REJECTED")
            if data.get("send_status") != "success":
                return SendResult(SendCertainty.UNKNOWN, "AGENT_SEND_UNCONFIRMED")
            sent_count += 1
            if data.get("message_id"):
                message_ids.append(str(data["message_id"]))
        return SendResult(
            SendCertainty.CONFIRMED_SUCCESS,
            external_message_id=",".join(message_ids)[:160] or None,
        )


class LocalMockSendAdapter:
    """Development/test-only, in-process adapter.  It has no network dependency."""
    _next: dict[tuple[int, str], SendCertainty] = {}

    def __init__(self, runtime_mode: str | None = None):
        self.runtime_mode = runtime_mode or os.getenv("ENVIRONMENT", "production")

    def set_next_result(self, *, platform_user_id: int, fixture_namespace: str, result: SendCertainty) -> None:
        if self.runtime_mode not in {"development", "test"}:
            raise DraftSendError("AGENT_MOCK_DISABLED")
        self._next[(platform_user_id, fixture_namespace)] = result

    async def send(self, command: SendCommand) -> SendResult:
        if self.runtime_mode not in {"development", "test"} or not command.fixture_namespace:
            raise DraftSendError("AGENT_MOCK_DISABLED")
        result = self._next.pop((command.platform_user_id, command.fixture_namespace), SendCertainty.CONFIRMED_SUCCESS)
        if result == SendCertainty.CONFIRMED_SUCCESS:
            return SendResult(result, external_message_id=f"mock:{command.send_attempt_id}")
        if result == SendCertainty.CONFIRMED_FAILURE:
            return SendResult(result, "AGENT_MOCK_FAILED")
        return SendResult(SendCertainty.UNKNOWN, "AGENT_MOCK_UNKNOWN")


async def _send_with_uncertainty(adapter: RealXianyuSendAdapter | LocalMockSendAdapter, command: SendCommand) -> SendResult:
    try:
        return await adapter.send(command)
    except Exception:
        # The request may have reached the remote service before its transport
        # failed. Preserve that uncertainty and require reconciliation instead
        # of allowing an automatic retry.
        return SendResult(SendCertainty.UNKNOWN, "AGENT_SEND_UNAVAILABLE")


class AgentDraftSendService:
    def __init__(self, session: AsyncSession | None = None, *, runtime_mode: str | None = None, real_adapter: RealXianyuSendAdapter | None = None, mock_adapter: LocalMockSendAdapter | None = None):
        self.session = session
        self.runtime_mode = runtime_mode or os.getenv("ENVIRONMENT", "production")
        self.real_adapter = real_adapter or RealXianyuSendAdapter()
        self.mock_adapter = mock_adapter or LocalMockSendAdapter(self.runtime_mode)

    async def send(self, *, platform_user_id: int | None = None, draft: AgentReplyDraft | None = None, conversation: AgentConversation | None = None, actor_user_id: int | None = None, account_id: str | None = None, chat_id: str | None = None, content: str | None = None, idempotency_key: str | None = None):
        # Retain a narrow compatibility path for old unit callers.  It has no
        # database writes and is deliberately not used by the API route.
        if draft is None or conversation is None or platform_user_id is None or actor_user_id is None:
            if not account_id or not chat_id or content is None or not idempotency_key:
                raise DraftSendError("AGENT_SEND_COMMAND_INVALID")
            command = SendCommand(platform_user_id=0, draft_id=0, draft_version=0, conversation_id=0, chat_id=chat_id, account_id=account_id, buyer_id_ref=None, item_id=None, final_text=content, final_text_hash=_hash(content), quote_id=None, adapter_type="real_xianyu", idempotency_key=idempotency_key, send_attempt_id=0, created_at=datetime.now(timezone.utc))
            result = await self.real_adapter.send(command)
            return AgentDraftSendResult(result.certainty == SendCertainty.CONFIRMED_SUCCESS, result.safe_error_code)
        if self.session is None:
            raise DraftSendError("AGENT_SEND_SESSION_REQUIRED")
        text = (draft.edited_content or draft.content).strip()
        if not text:
            raise DraftSendError("AGENT_DRAFT_EMPTY")
        validation = await draft_price_validation(self.session, content=text, quote_id=draft.quote_id, owner_id=platform_user_id, conversation_id=draft.conversation_id)
        if validation == "invalid":
            raise DraftSendError("draft_price_invalid")
        quote = await self._guard_quote(platform_user_id, draft)
        if draft.status == "send_unknown":
            raise DraftSendError("AGENT_DRAFT_RECONCILIATION_REQUIRED")
        if draft.status not in {"pending", "edited", "approved", "send_failed"}:
            raise DraftSendError("AGENT_DRAFT_NOT_SENDABLE")
        if draft.fixture_namespace and self.runtime_mode not in {"development", "test"}:
            raise DraftSendError("AGENT_MOCK_DISABLED")
        text_hash = _hash(text)
        family = stable_send_family(platform_user_id=platform_user_id, draft_id=draft.id, draft_version=draft.version, conversation_id=draft.conversation_id, final_text_hash=text_hash, quote_id=draft.quote_id)
        previous = list((await self.session.execute(select(AgentDraftSendAttempt).where(AgentDraftSendAttempt.draft_id == draft.id, AgentDraftSendAttempt.draft_version == draft.version).order_by(AgentDraftSendAttempt.attempt_number.desc()))).scalars())
        if previous and draft.status != "send_failed":
            return draft, SendResult(SendCertainty.CONFIRMED_FAILURE, "AGENT_SEND_DUPLICATE_SUPPRESSED"), True
        attempt_number = (previous[0].attempt_number + 1) if previous else 1
        key = family if attempt_number == 1 else f"{family}:{attempt_number}"
        adapter_type = "local_mock" if draft.fixture_namespace else "real_xianyu"
        attempt = AgentDraftSendAttempt(platform_user_id=platform_user_id, draft_id=draft.id, draft_version=draft.version, conversation_id=draft.conversation_id, adapter_type=adapter_type, idempotency_key=key, attempt_number=attempt_number, status="created", request_hash=_hash(f"{key}|{adapter_type}"), final_text_hash=text_hash, quote_id=draft.quote_id, fixture_namespace=draft.fixture_namespace)
        self.session.add(attempt)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            raise DraftSendError("AGENT_SEND_DUPLICATE_SUPPRESSED")
        DraftStateMachine.transition(draft, "sending")
        attempt.status, attempt.started_at = "sending", datetime.now(timezone.utc)
        # Persisted fixture control is consumed before the adapter call, so a
        # restart cannot replay a requested mock outcome.
        if draft.fixture_namespace:
            fixture = (await self.session.execute(select(AgentFixtureNamespace).where(AgentFixtureNamespace.platform_user_id == platform_user_id, AgentFixtureNamespace.namespace == draft.fixture_namespace))).scalar_one_or_none()
            if not fixture:
                raise DraftSendError("AGENT_FIXTURE_NOT_FOUND")
            if fixture.mock_next_result:
                self.mock_adapter.set_next_result(platform_user_id=platform_user_id, fixture_namespace=draft.fixture_namespace, result=SendCertainty({"success": "confirmed_success", "failed": "confirmed_failure", "unknown": "unknown"}[fixture.mock_next_result]))
                fixture.mock_next_result = None
        await self.session.commit()
        command = SendCommand(platform_user_id=platform_user_id, draft_id=draft.id, draft_version=draft.version, conversation_id=draft.conversation_id, chat_id=conversation.chat_id, account_id=conversation.cookie_id, buyer_id_ref=conversation.buyer_id, item_id=conversation.item_id, final_text=text, final_text_hash=text_hash, quote_id=draft.quote_id, adapter_type=adapter_type, idempotency_key=key, send_attempt_id=attempt.id, created_at=attempt.started_at, fixture_namespace=draft.fixture_namespace)
        started = time.monotonic()
        result = await _send_with_uncertainty(self.mock_adapter if adapter_type == "local_mock" else self.real_adapter, command)
        await self.session.refresh(draft)
        await self.session.refresh(attempt)
        attempt.completed_at, attempt.latency_ms, attempt.result_certainty = datetime.now(timezone.utc), int((time.monotonic() - started) * 1000), result.certainty.value
        attempt.safe_error_code, attempt.external_message_id = result.safe_error_code, result.external_message_id
        if result.certainty == SendCertainty.CONFIRMED_SUCCESS:
            DraftStateMachine.transition(draft, "sent"); attempt.status = "confirmed_success"
            if quote:
                quote.status, quote.used_at = "consumed", datetime.now(timezone.utc)
            action = "approve"
        elif result.certainty == SendCertainty.CONFIRMED_FAILURE:
            DraftStateMachine.transition(draft, "send_failed"); attempt.status = "confirmed_failure"
            action = "send_failed"
        else:
            DraftStateMachine.transition(draft, "send_unknown"); attempt.status = "unknown"
            if quote:
                quote.status = "pending_review"
            action = "send_unknown"
        self.session.add(AgentApprovalAction(draft_id=draft.id, actor_user_id=actor_user_id, action=action, before_content=text, after_content=text if action == "approve" else None, reason=result.safe_error_code))
        await self.session.commit()
        return draft, result, False

    async def _guard_quote(self, owner_id: int, draft: AgentReplyDraft) -> PricingQuoteDecision | None:
        if not draft.quote_id:
            return None
        quote = (await self.session.execute(select(PricingQuoteDecision).where(
            PricingQuoteDecision.quote_id == draft.quote_id,
            PricingQuoteDecision.platform_user_id == owner_id,
            PricingQuoteDecision.conversation_id == draft.conversation_id,
        ))).scalar_one_or_none()
        if quote is None or quote.status != "active":
            raise DraftSendError("quote_scope_mismatch" if quote is None else "quote_superseded")
        expires = quote.quote_expires_at.replace(tzinfo=timezone.utc) if quote.quote_expires_at.tzinfo is None else quote.quote_expires_at
        if expires <= datetime.now(timezone.utc):
            quote.status = "expired"
            raise DraftSendError("quote_expired")
        return quote

    async def edit(self, *, draft: AgentReplyDraft, content: str, version: int, actor_user_id: int, validation_status: str) -> AgentReplyDraft:
        if draft.version != version:
            raise DraftSendError("AGENT_DRAFT_VERSION_CONFLICT")
        DraftStateMachine.transition(draft, "edited")
        draft.edited_content, draft.version, draft.price_validation_status = content, draft.version + 1, validation_status
        self.session.add(AgentApprovalAction(draft_id=draft.id, actor_user_id=actor_user_id, action="edit", before_content=draft.content, after_content=content))
        await self.session.commit()
        return draft

    async def dismiss(self, *, draft: AgentReplyDraft, actor_user_id: int) -> AgentReplyDraft:
        DraftStateMachine.transition(draft, "dismissed")
        self.session.add(AgentApprovalAction(draft_id=draft.id, actor_user_id=actor_user_id, action="dismiss", before_content=draft.edited_content or draft.content, after_content=None))
        await self.session.commit()
        return draft

    async def supersede(self, *, draft: AgentReplyDraft, actor_user_id: int, reason: str) -> AgentReplyDraft:
        DraftStateMachine.transition(draft, "superseded")
        self.session.add(AgentApprovalAction(draft_id=draft.id, actor_user_id=actor_user_id, action="supersede", before_content=draft.edited_content or draft.content, after_content=None, reason=reason))
        await self.session.flush()
        return draft

    async def reconcile(self, *, draft: AgentReplyDraft, actor_user_id: int, sent: bool, reason: str) -> AgentReplyDraft:
        if draft.status != "send_unknown":
            if draft.status == "sent" and sent:
                return draft
            raise DraftSendError("AGENT_DRAFT_NOT_RECONCILABLE")
        attempt = (await self.session.execute(select(AgentDraftSendAttempt).where(AgentDraftSendAttempt.draft_id == draft.id, AgentDraftSendAttempt.status == "unknown").order_by(AgentDraftSendAttempt.id.desc()))).scalars().first()
        if not attempt:
            raise DraftSendError("AGENT_SEND_ATTEMPT_MISSING")
        DraftStateMachine.transition(draft, "sent" if sent else "send_failed")
        attempt.status = "reconciled_sent" if sent else "reconciled_not_sent"
        if draft.quote_id:
            quote = (await self.session.execute(select(PricingQuoteDecision).where(PricingQuoteDecision.quote_id == draft.quote_id))).scalar_one_or_none()
            if quote:
                quote.status = "consumed" if sent else "active"
                quote.used_at = datetime.now(timezone.utc) if sent else None
        self.session.add(AgentApprovalAction(draft_id=draft.id, actor_user_id=actor_user_id, action="reconcile_sent" if sent else "reconcile_not_sent", before_content=None, after_content=None, reason=reason[:500]))
        await self.session.commit()
        return draft

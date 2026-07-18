"""Build the durable, safe metadata envelope shared by Debug and Runtime."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import CanonicalConversation, CanonicalConversationMessage, ConversationSummary

from common.services.agent_user_config_resolver import ResolvedAgentConfig
from common.services.product_source_router import ProductSourceSnapshot


@dataclass(frozen=True)
class ContextHistoryMessage:
    owner_id: int
    role: str
    content: str
    sent_at: datetime
    source: str
    external_message_id: str | None = None
    reply_group_id: str | None = None
    origin: str | None = None


@dataclass(frozen=True)
class ContextHistoryMergeResult:
    messages: tuple[ContextHistoryMessage, ...]
    external_history_count: int
    session_history_count: int
    deduplicated_count: int
    reply_group_count: int
    history_watermark: datetime | None
    truncated: bool


@dataclass(frozen=True)
class CanonicalPromptMessage:
    message_id: int
    role: str
    origin: str
    text: str
    remote_created_at: datetime
    external_message_id: str | None = None

    def prompt_content(self) -> str:
        return json.dumps(
            {"role": self.role, "origin": self.origin, "text": self.text},
            ensure_ascii=False,
            separators=(",", ":"),
        )


@dataclass(frozen=True)
class CanonicalHistoryWindow:
    conversation_id: int | None
    summary_text: str | None
    summary_until_message_id: int | None
    recent_messages: tuple[CanonicalPromptMessage, ...]
    retrieved_messages: tuple[CanonicalPromptMessage, ...]
    origin_counts: dict[str, int]
    token_estimate: int
    truncated: bool
    high_trust_commitment_message_ids: tuple[int, ...]


def _token_estimate(text: str) -> int:
    # Conservative deterministic estimator; provider tokenizers remain the
    # authoritative usage source after the call.
    return max(1, (len(text) + 2) // 3)


def _prompt_role(sender_role: str) -> str:
    return {"buyer": "user", "seller": "assistant", "system": "system"}.get(
        sender_role, "user"
    )


def _history_keywords(value: str) -> set[str]:
    normalized = _normalized_message_content(value).casefold()
    return {
        token
        for token in re.findall(r"[\w\u4e00-\u9fff]{2,24}", normalized)
        if token not in {"这个", "那个", "可以", "请问", "你好", "谢谢"}
    }


async def load_canonical_history(
    session: AsyncSession,
    *,
    platform_user_id: int,
    account_id: str,
    platform_conversation_id: str,
    current_question: str,
    max_messages: int = 12,
    token_budget: int = 1800,
) -> CanonicalHistoryWindow:
    """Load one bounded, non-overlapping history window from canonical messages only."""
    if max_messages < 1 or token_budget < 1:
        raise ValueError("token_budget_invalid")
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
        return CanonicalHistoryWindow(None, None, None, (), (), {}, 0, False, ())

    summary = (
        await session.execute(
            select(ConversationSummary)
            .where(
                ConversationSummary.platform_user_id == platform_user_id,
                ConversationSummary.conversation_id == conversation.id,
            )
            .order_by(desc(ConversationSummary.summary_version))
            .limit(1)
        )
    ).scalar_one_or_none()
    summary_until = summary.summary_until_message_id if summary else None
    summary_text = summary.summary_text[: max(0, token_budget * 3)] if summary else None
    conditions = [
        CanonicalConversationMessage.platform_user_id == platform_user_id,
        CanonicalConversationMessage.conversation_id == conversation.id,
        CanonicalConversationMessage.is_recalled.is_(False),
    ]
    if summary_until is not None:
        conditions.append(CanonicalConversationMessage.id > summary_until)
    rows = list(
        (
            await session.execute(
                select(CanonicalConversationMessage)
                .where(*conditions)
                .order_by(desc(CanonicalConversationMessage.remote_created_at), desc(CanonicalConversationMessage.id))
                .limit(max(max_messages * 8, 80))
            )
        ).scalars().all()
    )
    rows.reverse()
    selected: list[CanonicalPromptMessage] = []
    used = _token_estimate(summary_text) if summary_text else 0
    for row in reversed(rows):
        cost = _token_estimate(row.content) + 12
        if len(selected) >= max_messages or used + cost > token_budget:
            continue
        selected.append(
            CanonicalPromptMessage(
                message_id=row.id,
                role=_prompt_role(row.sender_role),
                origin=row.content_origin,
                text=row.content,
                remote_created_at=row.remote_created_at,
                external_message_id=row.platform_message_id,
            )
        )
        used += cost
    selected.reverse()

    # Retrieve at most three older, relevant canonical facts that are outside
    # both the summary boundary and recent window. IDs prevent double injection.
    selected_ids = {row.message_id for row in selected}
    query_terms = _history_keywords(current_question)
    retrieved: list[CanonicalPromptMessage] = []
    if query_terms and rows:
        for row in reversed(rows):
            if row.id in selected_ids or len(retrieved) >= 3:
                continue
            if not (_history_keywords(row.content) & query_terms):
                continue
            cost = _token_estimate(row.content) + 12
            if used + cost > token_budget:
                continue
            retrieved.append(
                CanonicalPromptMessage(
                    message_id=row.id,
                    role=_prompt_role(row.sender_role),
                    origin=row.content_origin,
                    text=row.content,
                    remote_created_at=row.remote_created_at,
                    external_message_id=row.platform_message_id,
                )
            )
            used += cost
        retrieved.reverse()

    origin_counts: dict[str, int] = {}
    commitments: list[int] = []
    for prompt_row in [*selected, *retrieved]:
        origin_counts[prompt_row.origin] = origin_counts.get(prompt_row.origin, 0) + 1
        if prompt_row.role == "assistant" and prompt_row.origin in {"human", "agent_ai_edited"}:
            if re.search(r"价格|库存|现货|发货|包邮|退货|售后|承诺|可以给", prompt_row.text):
                commitments.append(prompt_row.message_id)
    return CanonicalHistoryWindow(
        conversation_id=conversation.id,
        summary_text=summary_text,
        summary_until_message_id=summary_until,
        recent_messages=tuple(selected),
        retrieved_messages=tuple(retrieved),
        origin_counts=origin_counts,
        token_estimate=used,
        truncated=len(rows) > len(selected) + len(retrieved),
        high_trust_commitment_message_ids=tuple(commitments),
    )


async def refresh_conversation_summary(
    session: AsyncSession,
    *,
    platform_user_id: int,
    conversation_id: int,
    keep_recent_messages: int = 12,
) -> ConversationSummary | None:
    """Create a bounded rolling summary whose coverage never overlaps the recent tail."""
    conversation = (
        await session.execute(
            select(CanonicalConversation).where(
                CanonicalConversation.id == conversation_id,
                CanonicalConversation.platform_user_id == platform_user_id,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise ValueError("canonical_conversation_not_found")
    rows = list(
        (
            await session.execute(
                select(CanonicalConversationMessage)
                .where(
                    CanonicalConversationMessage.conversation_id == conversation.id,
                    CanonicalConversationMessage.platform_user_id == platform_user_id,
                    CanonicalConversationMessage.is_recalled.is_(False),
                )
                .order_by(CanonicalConversationMessage.remote_created_at, CanonicalConversationMessage.id)
            )
        ).scalars().all()
    )
    covered = rows[:-keep_recent_messages] if len(rows) > keep_recent_messages else []
    if not covered:
        return None
    source_hash = hashlib.sha256(
        "|".join(f"{row.id}:{row.revision}:{row.content_normalized_hash}" for row in covered).encode()
    ).hexdigest()
    existing = (
        await session.execute(
            select(ConversationSummary).where(
                ConversationSummary.platform_user_id == platform_user_id,
                ConversationSummary.conversation_id == conversation.id,
                ConversationSummary.source_hash == source_hash,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return existing

    open_questions: list[dict[str, Any]] = []
    commitments: list[dict[str, Any]] = []
    mentioned_products: list[dict[str, Any]] = []
    pending_actions: list[dict[str, Any]] = []
    summary_lines: list[str] = []
    for row in covered[-24:]:
        short = _normalized_message_content(row.content)[:96]
        if not short:
            continue
        label = "买家" if row.sender_role == "buyer" else "卖家" if row.sender_role == "seller" else "系统"
        summary_lines.append(f"{label}({row.content_origin},{row.remote_created_at.isoformat()}): {short}")
        evidence = {"message_id": row.id, "at": row.remote_created_at.isoformat(), "text": short[:64]}
        if row.sender_role == "buyer" and ("?" in short or "？" in short or re.search(r"吗|多少|怎么|能否", short)):
            open_questions.append(evidence)
        if row.sender_role == "seller" and row.content_origin in {"human", "agent_ai_edited"} and re.search(r"价格|库存|现货|发货|包邮|退货|售后|可以给", short):
            commitments.append({**evidence, "origin": row.content_origin})
        if re.search(r"商品|型号|SKU|V\d+|Pro", short, re.I):
            mentioned_products.append(evidence)
        if re.search(r"稍后|待|需要确认|核实|补发|处理", short):
            pending_actions.append(evidence)
    latest_version = (
        await session.execute(
            select(func.max(ConversationSummary.summary_version)).where(
                ConversationSummary.conversation_id == conversation.id
            )
        )
    ).scalar_one_or_none() or 0
    summary = ConversationSummary(
        platform_user_id=platform_user_id,
        conversation_id=conversation.id,
        summary_until_message_id=covered[-1].id,
        summary_until_remote_created_at=covered[-1].remote_created_at,
        summary_text="\n".join(summary_lines)[:4000],
        open_questions_json=open_questions[-12:],
        mentioned_products_json=mentioned_products[-12:],
        commitments_json=commitments[-12:],
        pending_actions_json=pending_actions[-12:],
        summary_version=int(latest_version) + 1,
        source_hash=source_hash,
    )
    session.add(summary)
    await session.flush()
    return summary


def _normalized_message_content(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _history_dedup_key(message: ContextHistoryMessage) -> str:
    if message.external_message_id:
        return f"id:{message.external_message_id}"
    sent_at = message.sent_at.astimezone(timezone.utc) if message.sent_at.tzinfo else message.sent_at.replace(tzinfo=timezone.utc)
    material = f"{message.role}|{sent_at.isoformat()}|{_normalized_message_content(message.content)}"
    return "hash:" + hashlib.sha256(material.encode()).hexdigest()


def _history_seconds_apart(left: datetime, right: datetime) -> float:
    left_utc = left.astimezone(timezone.utc) if left.tzinfo else left.replace(tzinfo=timezone.utc)
    right_utc = right.astimezone(timezone.utc) if right.tzinfo else right.replace(tzinfo=timezone.utc)
    return abs((left_utc - right_utc).total_seconds())


def _merge_reply_groups(messages: list[ContextHistoryMessage]) -> tuple[list[ContextHistoryMessage], int]:
    output: list[ContextHistoryMessage] = []
    positions: dict[str, int] = {}
    groups: set[str] = set()
    for message in messages:
        group_id = message.reply_group_id
        if not group_id:
            output.append(message)
            continue
        groups.add(group_id)
        if group_id not in positions:
            positions[group_id] = len(output)
            output.append(message)
            continue
        index = positions[group_id]
        current = output[index]
        parts = [part for part in current.content.split("；") if part]
        candidate = _normalized_message_content(message.content)
        if candidate and candidate not in parts:
            parts.append(candidate)
        output[index] = ContextHistoryMessage(
            owner_id=current.owner_id, role=current.role, content="；".join(parts),
            sent_at=max(current.sent_at, message.sent_at), source=current.source,
            external_message_id=current.external_message_id, reply_group_id=group_id,
            origin=current.origin,
        )
    return output, len(groups)


def merge_context_history(
    *, owner_id: int, external_history: list[ContextHistoryMessage], session_history: list[ContextHistoryMessage],
    history_watermark: datetime | None = None, max_messages: int = 12,
) -> ContextHistoryMergeResult:
    if max_messages < 1:
        raise ValueError("token_budget_invalid")
    all_messages = [*external_history, *session_history]
    if any(message.owner_id != owner_id for message in all_messages):
        raise ValueError("owner_scope_mismatch")
    watermark = history_watermark
    external = [message for message in external_history if watermark is None or message.sent_at > watermark]
    # Canonical session data wins every duplicate key and reply group.
    session_by_key = {_history_dedup_key(message): message for message in session_history}
    session_group_ids = {message.reply_group_id for message in session_history if message.reply_group_id}
    accepted_external: list[ContextHistoryMessage] = []
    deduplicated = 0
    for message in external:
        same_content_nearby = any(
            candidate.role == message.role
            and _normalized_message_content(candidate.content).casefold()
            == _normalized_message_content(message.content).casefold()
            and _history_seconds_apart(candidate.sent_at, message.sent_at) <= 10
            for candidate in session_history
        )
        if (
            _history_dedup_key(message) in session_by_key
            or (message.reply_group_id and message.reply_group_id in session_group_ids)
            or same_content_nearby
        ):
            deduplicated += 1
            continue
        accepted_external.append(message)
    merged = sorted([*accepted_external, *session_history], key=lambda message: (message.sent_at, 0 if message.source == "external" else 1, _history_dedup_key(message)))
    merged, reply_group_count = _merge_reply_groups(merged)
    truncated = len(merged) > max_messages
    merged = merged[-max_messages:]
    next_watermark = max((message.sent_at for message in external_history), default=history_watermark)
    return ContextHistoryMergeResult(
        messages=tuple(merged), external_history_count=len(external_history), session_history_count=len(session_history),
        deduplicated_count=deduplicated, reply_group_count=reply_group_count,
        history_watermark=next_watermark, truncated=truncated,
    )


def stable_prefix_hash(sections: list[str] | tuple[str, ...]) -> str:
    return hashlib.sha256(json.dumps(list(sections), ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class ContextEnvelope:
    platform_user_id: int
    account_id: str | None
    conversation_id: int
    item_id: str | None
    debug_session_id: str | None
    message_window_count: int
    resolved_settings_version: int
    credential_version: int | None
    product_source: dict[str, Any] | None
    allowed_tool_names: tuple[str, ...]
    prompt_policy_version: int
    prompt_policy_hash: str
    grounded_product_ids: tuple[str, ...]
    context_sources: tuple[str, ...]
    token_budget: int
    created_at: str
    hash: str
    conversation_message_count: int = 0
    summary_until_message_id: int | None = None
    recent_message_ids: tuple[int, ...] = ()
    retrieved_history_message_ids: tuple[int, ...] = ()
    message_origin_counts: dict[str, int] | None = None
    selected_policy_ids: tuple[int, ...] = ()
    selected_policy_versions: tuple[int, ...] = ()

    def snapshot(self) -> dict[str, Any]:
        return {
            "platform_user_id": self.platform_user_id, "account_id": self.account_id,
            "conversation_id": self.conversation_id, "item_id": self.item_id,
            "debug_session_id": self.debug_session_id, "message_window_count": self.message_window_count,
            "resolved_settings_version": self.resolved_settings_version,
            "credential_version": self.credential_version, "product_source": self.product_source,
            "allowed_tool_names": list(self.allowed_tool_names), "prompt_policy_version": self.prompt_policy_version,
            "prompt_policy_hash": self.prompt_policy_hash, "grounded_product_ids": list(self.grounded_product_ids),
            "context_sources": list(self.context_sources), "token_budget": self.token_budget,
            "created_at": self.created_at, "hash": self.hash,
            "conversation_message_count": self.conversation_message_count,
            "summary_until_message_id": self.summary_until_message_id,
            "recent_message_ids": list(self.recent_message_ids),
            "retrieved_history_message_ids": list(self.retrieved_history_message_ids),
            "message_origin_counts": dict(self.message_origin_counts or {}),
            "selected_policy_ids": list(self.selected_policy_ids),
            "selected_policy_versions": list(self.selected_policy_versions),
        }


class ContextBuilder:
    MAX_MESSAGE_WINDOW = 12

    @classmethod
    def build(cls, *, config: ResolvedAgentConfig, conversation_id: int, account_id: str | None, item_id: str | None, debug_session_id: str | None, message_count: int, grounded_product_ids: set[str], source: ProductSourceSnapshot | None, history: CanonicalHistoryWindow | None = None, selected_policy_ids: tuple[int, ...] = (), selected_policy_versions: tuple[int, ...] = ()) -> ContextEnvelope:
        # Metadata intentionally excludes effective prompt, message contents,
        # credential identifiers/secrets, raw HTTP, and product commercial data.
        public = {
            "platform_user_id": config.platform_user_id, "account_id": account_id,
            "conversation_id": conversation_id, "item_id": item_id, "debug_session_id": debug_session_id,
            "message_window_count": min(message_count, cls.MAX_MESSAGE_WINDOW),
            "resolved_settings_version": config.settings_version, "credential_version": config.credential_version,
            "product_source": ({"id": source.source_id, "version": source.version, "hash": source.config_hash} if source else None),
            "allowed_tool_names": sorted(config.allowed_tools), "prompt_policy_version": config.settings_version,
            "prompt_policy_hash": config.effective_prompt_hash,
            "grounded_product_ids": sorted(str(value) for value in grounded_product_ids)[:20],
            "context_sources": ["platform_policy", "business_prompt", "bounded_conversation"] + (["product_grounding"] if grounded_product_ids else []),
            "token_budget": config.max_tokens,
        }
        digest_material = {
            **public,
            "summary_until_message_id": history.summary_until_message_id if history else None,
            "recent_message_ids": [row.message_id for row in history.recent_messages] if history else [],
            "retrieved_history_message_ids": [row.message_id for row in history.retrieved_messages] if history else [],
            "message_origin_counts": dict(history.origin_counts) if history else {},
            "selected_policy_ids": list(selected_policy_ids),
            "selected_policy_versions": list(selected_policy_versions),
        }
        digest = hashlib.sha256(json.dumps(digest_material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return ContextEnvelope(
            **public,
            created_at=datetime.now(timezone.utc).isoformat(),
            hash=digest,
            conversation_message_count=(len(history.recent_messages) + len(history.retrieved_messages)) if history else 0,
            summary_until_message_id=history.summary_until_message_id if history else None,
            recent_message_ids=tuple(row.message_id for row in history.recent_messages) if history else (),
            retrieved_history_message_ids=tuple(row.message_id for row in history.retrieved_messages) if history else (),
            message_origin_counts=dict(history.origin_counts) if history else {},
            selected_policy_ids=selected_policy_ids,
            selected_policy_versions=selected_policy_versions,
        )

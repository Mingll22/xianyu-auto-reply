"""Build the durable, safe metadata envelope shared by Debug and Runtime."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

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


@dataclass(frozen=True)
class ContextHistoryMergeResult:
    messages: tuple[ContextHistoryMessage, ...]
    external_history_count: int
    session_history_count: int
    deduplicated_count: int
    reply_group_count: int
    history_watermark: datetime | None
    truncated: bool


def _normalized_message_content(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _history_dedup_key(message: ContextHistoryMessage) -> str:
    if message.external_message_id:
        return f"id:{message.external_message_id}"
    sent_at = message.sent_at.astimezone(timezone.utc) if message.sent_at.tzinfo else message.sent_at.replace(tzinfo=timezone.utc)
    material = f"{message.role}|{sent_at.isoformat()}|{_normalized_message_content(message.content)}"
    return "hash:" + hashlib.sha256(material.encode()).hexdigest()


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
        if _history_dedup_key(message) in session_by_key or (message.reply_group_id and message.reply_group_id in session_group_ids):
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
        }


class ContextBuilder:
    MAX_MESSAGE_WINDOW = 12

    @classmethod
    def build(cls, *, config: ResolvedAgentConfig, conversation_id: int, account_id: str | None, item_id: str | None, debug_session_id: str | None, message_count: int, grounded_product_ids: set[str], source: ProductSourceSnapshot | None) -> ContextEnvelope:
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
        digest = hashlib.sha256(json.dumps(public, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return ContextEnvelope(**public, created_at=datetime.now(timezone.utc).isoformat(), hash=digest)

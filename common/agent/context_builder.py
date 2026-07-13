"""Build the durable, safe metadata envelope shared by Debug and Runtime."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from common.services.agent_user_config_resolver import ResolvedAgentConfig
from common.services.product_source_router import ProductSourceSnapshot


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

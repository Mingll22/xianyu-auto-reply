"""The only runtime configuration resolver for platform-user scoped Agents.

This module intentionally returns value objects, never SQLAlchemy rows.  Callers
therefore cannot accidentally retain a session-bound setting or credential and
there is no fallback path to the legacy global settings singleton.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.agent.policies import (
    SAFETY_REGISTRY_VERSION,
    default_safety_policy_rules,
    public_sales_policy_snapshot,
    render_public_sales_policy_prompt,
    safety_policy_hash,
    upgrade_safety_policy_rules,
)
from common.agent.prompts import (
    LEGACY_RECOMMENDED_BUSINESS_PROMPT,
    PREVIOUS_RECOMMENDED_BUSINESS_PROMPT,
    RECOMMENDED_BUSINESS_PROMPT,
    build_effective_system_prompt,
    effective_prompt_hash,
)
from common.models import AgentProviderCredential, AgentUserSettings, PricingPolicySettings, User, UserStatus
from common.models.agent_policy import AgentSafetyPolicy


class AgentConfigResolutionError(ValueError):
    """A safe, stable error code; it never includes a key, prompt, or URL."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _valid_url(value: str, *, allow_empty: bool = False) -> bool:
    if not value:
        return allow_empty
    try:
        parsed = urlsplit(value)
        _ = parsed.port
        return parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password
    except ValueError:
        return False


@dataclass(frozen=True)
class RuntimeCredential:
    id: int
    name: str
    version: int
    api_key: str = field(repr=False)

    # Compatibility with the call recorder without exposing a session-bound ORM
    # object or changing the recorder's public shape.
    @property
    def credential_id(self) -> int:
        return self.id

    @property
    def credential_name(self) -> str:
        return self.name

    @property
    def credential_version(self) -> int:
        return self.version


@dataclass(frozen=True)
class ResolvedAgentConfig:
    platform_user_id: int
    settings_id: int
    settings_version: int
    enabled: bool
    trigger_mode: str
    auto_send_enabled: bool
    provider: str
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    credential_id: int | None
    credential_version: int | None
    credential: RuntimeCredential | None = field(repr=False)
    effective_prompt: str = field(repr=False)
    effective_prompt_hash: str
    safety_policy_version: int
    safety_policy_hash: str
    safety_rules: tuple[dict[str, Any], ...] = field(repr=False)
    sales_policy_version: int
    sales_policy_hash: str
    public_sales_policy: dict[str, Any] = field(repr=False)
    dynamic_sales_prompt: str = field(repr=False)
    product_intelligence_enabled: bool
    product_intelligence_base_url: str
    product_timeout_seconds: int
    product_retry_policy: str
    max_grounded_products: int
    allowed_tools: tuple[str, ...]
    max_tool_rounds: int
    request_timeout_seconds: int
    resolved_config_hash: str
    active_product_source_id: int | None = None


class AgentUserConfigResolver:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create_settings(self, platform_user_id: int) -> AgentUserSettings:
        user = await self.session.get(User, platform_user_id)
        status = getattr(user, "status", None)
        status_value = getattr(status, "value", status)
        if user is None or str(status_value).upper() != UserStatus.ACTIVE.value:
            raise AgentConfigResolutionError("agent_platform_user_unavailable")
        settings = (await self.session.execute(
            select(AgentUserSettings).where(AgentUserSettings.platform_user_id == platform_user_id)
        )).scalar_one_or_none()
        if settings is None:
            settings = AgentUserSettings(
                platform_user_id=platform_user_id,
                enabled=False,
                trigger_mode="manual",
                allowed_tools_json=[],
                business_prompt="",
            )
            self.session.add(settings)
            await self.session.flush()
        elif (settings.business_prompt or "").strip() in {
            LEGACY_RECOMMENDED_BUSINESS_PROMPT.strip(),
            PREVIOUS_RECOMMENDED_BUSINESS_PROMPT.strip(),
        }:
            # Exact-match only: custom prompts are preserved and surfaced with
            # duplicate warnings by the composition API instead of rewritten.
            settings.business_prompt = RECOMMENDED_BUSINESS_PROMPT
            settings.prompt_version = int(getattr(settings, "prompt_version", 1)) + 1
            settings.settings_version = int(settings.settings_version) + 1
            await self.session.flush()
        return settings

    async def resolve(
        self,
        platform_user_id: int,
        *,
        request_source: str,
        xy_account_id: str | None = None,
        require_credential: bool = False,
    ) -> ResolvedAgentConfig:
        """Resolve exactly one user's config; ``xy_account_id`` is audit context.

        It is deliberately not used to select another owner.  The WebSocket
        caller must derive ``platform_user_id`` from ``XYAccount.owner_id`` first.
        """
        del request_source, xy_account_id
        settings = await self.get_or_create_settings(platform_user_id)
        if settings.trigger_mode not in {"manual", "incoming_draft"}:
            raise AgentConfigResolutionError("agent_settings_invalid")
        if settings.provider != "deepseek_official" or not _valid_url(settings.base_url):
            raise AgentConfigResolutionError("agent_settings_invalid")
        if not settings.model.strip() or not 0 <= float(settings.temperature) <= 2 or not 1 <= int(settings.max_tokens) <= 16384:
            raise AgentConfigResolutionError("agent_settings_invalid")
        if settings.product_intelligence_enabled and not _valid_url(settings.product_intelligence_base_url):
            raise AgentConfigResolutionError("product_intelligence_invalid_configuration")

        credential: RuntimeCredential | None = None
        if settings.active_credential_id:
            row = (await self.session.execute(select(AgentProviderCredential).where(
                AgentProviderCredential.id == settings.active_credential_id,
                AgentProviderCredential.platform_user_id == platform_user_id,
            ))).scalar_one_or_none()
            if row is not None and row.enabled and row.api_key.strip():
                credential = RuntimeCredential(row.id, row.name, row.credential_version, row.api_key)
        if require_credential and credential is None:
            raise AgentConfigResolutionError("agent_no_active_credential")

        safety_row = (await self.session.execute(
            select(AgentSafetyPolicy).where(AgentSafetyPolicy.platform_user_id == platform_user_id)
        )).scalar_one_or_none()
        safety_rules = (
            upgrade_safety_policy_rules(safety_row.rules_json, safety_row.registry_version)
            if safety_row else default_safety_policy_rules()
        )
        safety_version = int(safety_row.version) if safety_row else 0
        safety_digest = safety_policy_hash(safety_rules)
        sales_row = (await self.session.execute(
            select(PricingPolicySettings).where(PricingPolicySettings.platform_user_id == platform_user_id)
        )).scalar_one_or_none()
        public_sales = public_sales_policy_snapshot(sales_row) if sales_row else public_sales_policy_snapshot({
            "version": 0,
            "shipping_policy": "unconfirmed",
            "shipping_bearer": "unconfirmed",
            "dispatch_policy": "unconfirmed",
            "after_sales_policy": "manual_confirmation",
            "return_policy": "manual_confirmation",
        })
        sales_version = int(public_sales.get("version") or 0)
        sales_digest = hashlib.sha256(json.dumps(public_sales, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        dynamic_sales_prompt = render_public_sales_policy_prompt(public_sales)
        prompt = build_effective_system_prompt(settings.business_prompt, safety_rules, public_sales)
        prompt_hash = effective_prompt_hash(settings.business_prompt, safety_rules, public_sales)
        normalized = {
            "user": platform_user_id,
            "settings": settings.id,
            "settings_version": settings.settings_version,
            "auto_send_enabled": bool(getattr(settings, "auto_send_enabled", False)),
            "provider": settings.provider,
            "base_url": settings.base_url,
            "model": settings.model,
            "temperature": float(settings.temperature),
            "max_tokens": int(settings.max_tokens),
            "credential_id": credential.id if credential else None,
            "credential_version": credential.version if credential else None,
            "prompt_hash": prompt_hash,
            "safety_policy_version": safety_version,
            "safety_registry_version": SAFETY_REGISTRY_VERSION,
            "safety_policy_hash": safety_digest,
            "sales_policy_version": sales_version,
            "sales_policy_hash": sales_digest,
            "product_enabled": bool(settings.product_intelligence_enabled),
            "product_url": settings.product_intelligence_base_url,
            "product_timeout": int(settings.product_timeout_seconds),
            "retry": settings.product_retry_policy,
            "max_grounded_products": min(max(int(settings.max_grounded_products), 1), 8),
            "allowed_tools": list(settings.allowed_tools_json or []),
            "max_tool_rounds": min(max(int(settings.max_tool_rounds), 0), 3),
            "request_timeout_seconds": min(max(int(settings.request_timeout_seconds), 5), 120),
            "active_product_source_id": getattr(settings, "active_product_source_id", None),
        }
        config_hash = hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return ResolvedAgentConfig(
            platform_user_id=platform_user_id,
            settings_id=settings.id,
            settings_version=settings.settings_version,
            enabled=bool(settings.enabled),
            trigger_mode=settings.trigger_mode,
            auto_send_enabled=bool(getattr(settings, "auto_send_enabled", False)),
            provider=settings.provider,
            base_url=settings.base_url,
            model=settings.model,
            temperature=float(settings.temperature),
            max_tokens=int(settings.max_tokens),
            credential_id=credential.id if credential else None,
            credential_version=credential.version if credential else None,
            credential=credential,
            effective_prompt=prompt,
            effective_prompt_hash=prompt_hash,
            safety_policy_version=safety_version,
            safety_policy_hash=safety_digest,
            safety_rules=tuple(dict(rule) for rule in safety_rules),
            sales_policy_version=sales_version,
            sales_policy_hash=sales_digest,
            public_sales_policy=public_sales,
            dynamic_sales_prompt=dynamic_sales_prompt,
            product_intelligence_enabled=bool(settings.product_intelligence_enabled),
            product_intelligence_base_url=settings.product_intelligence_base_url,
            product_timeout_seconds=min(max(int(settings.product_timeout_seconds), 1), 120),
            product_retry_policy=settings.product_retry_policy,
            max_grounded_products=normalized["max_grounded_products"],
            allowed_tools=tuple(settings.allowed_tools_json or ()),
            max_tool_rounds=normalized["max_tool_rounds"],
            request_timeout_seconds=normalized["request_timeout_seconds"],
            resolved_config_hash=config_hash,
            active_product_source_id=getattr(settings, "active_product_source_id", None),
        )

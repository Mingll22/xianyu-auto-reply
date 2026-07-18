"""User-scoped Agent configuration regression coverage."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from common.models import AgentProviderCredential, AgentUserSettings, User
from common.agent.prompts import LEGACY_RECOMMENDED_BUSINESS_PROMPT, PREVIOUS_RECOMMENDED_BUSINESS_PROMPT, RECOMMENDED_BUSINESS_PROMPT
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver


class _Result:
    def __init__(self, row):
        self.row = row

    def scalar_one_or_none(self):
        return self.row


class _ResolverSession:
    def __init__(self, user_id: int, *, credential: bool = True):
        self.user_id = user_id
        self.credential = credential
        self.added = []
        self.settings = SimpleNamespace(
            id=user_id + 100, platform_user_id=user_id, enabled=True,
            trigger_mode="incoming_draft", provider="deepseek_official",
            base_url="https://api.deepseek.com", model=f"model-{user_id}",
            temperature=0.4, max_tokens=700, business_prompt=f"user {user_id} prompt",
            product_intelligence_enabled=True,
            product_intelligence_base_url=f"https://products-{user_id}.example.test",
            product_timeout_seconds=9, product_retry_policy="transient_once",
            max_grounded_products=2, allowed_tools_json=["search_products"],
            max_tool_rounds=1, request_timeout_seconds=20, active_credential_id=user_id + 200,
            settings_version=5,
            prompt_version=2,
        )
        self.sales_policy = SimpleNamespace(
            platform_user_id=user_id,
            version=user_id,
            shipping_policy="free_shipping" if user_id == 10 else "buyer_paid",
            shipping_bearer="seller" if user_id == 10 else "buyer",
            dispatch_policy="within_24h",
            after_sales_policy="standard_support",
            return_policy="quality_issue_only",
        )

    async def get(self, model, value):
        assert model is User
        if value != self.user_id:
            return None
        return SimpleNamespace(id=value, status="ACTIVE")

    async def execute(self, statement):
        # Every owner-scoped lookup is explicit. This fake makes any accidental
        # global lookup fail rather than silently returning user A's data.
        if "xy_agent_user_settings" in str(statement):
            return _Result(self.settings)
        if "xy_agent_provider_credentials" in str(statement):
            return _Result(SimpleNamespace(
                id=self.user_id + 200, platform_user_id=self.user_id,
                name=f"key-{self.user_id}", credential_version=8,
                enabled=self.credential, api_key="secret-key" if self.credential else "",
            ))
        if "xy_agent_safety_policies" in str(statement):
            return _Result(None)
        if "pricing_policy_settings" in str(statement):
            return _Result(self.sales_policy)
        raise AssertionError(f"unexpected statement: {statement}")

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        pass


@pytest.mark.asyncio
async def test_resolver_returns_only_requested_platform_user_configuration():
    a = await AgentUserConfigResolver(_ResolverSession(10)).resolve(10, request_source="debug")
    b = await AgentUserConfigResolver(_ResolverSession(20)).resolve(20, request_source="debug")

    assert (a.platform_user_id, a.settings_id, a.model, a.credential_id) == (10, 110, "model-10", 210)
    assert (b.platform_user_id, b.settings_id, b.model, b.credential_id) == (20, 120, "model-20", 220)
    assert a.product_intelligence_base_url != b.product_intelligence_base_url
    assert "user 10 prompt" not in repr(a)
    assert "secret-key" not in repr(a)
    assert "Safety Policy 动态注入" in a.effective_prompt
    assert a.safety_policy_version == 0
    assert "销售策略动态注入" in a.effective_prompt
    assert a.sales_policy_version == 10
    assert b.sales_policy_version == 20
    assert a.public_sales_policy["shipping_policy"] == "free_shipping"
    assert b.public_sales_policy["shipping_policy"] == "buyer_paid"
    assert "包邮" in a.dynamic_sales_prompt
    assert "运费由买家承担" in b.dynamic_sales_prompt


@pytest.mark.asyncio
async def test_resolver_never_falls_back_to_another_user_or_global_id_one():
    session = _ResolverSession(20)
    with pytest.raises(AgentConfigResolutionError, match="agent_platform_user_unavailable"):
        await AgentUserConfigResolver(session).resolve(1, request_source="websocket_incoming")


@pytest.mark.asyncio
async def test_resolver_rejects_missing_active_credential_when_runtime_requires_one():
    with pytest.raises(AgentConfigResolutionError, match="agent_no_active_credential"):
        await AgentUserConfigResolver(_ResolverSession(10, credential=False)).resolve(
            10, request_source="manual_draft", require_credential=True,
        )


def test_credential_model_keeps_owner_field_and_api_response_has_no_plaintext_field():
    assert "platform_user_id" in AgentProviderCredential.__annotations__
    assert "api_key" not in __import__("common.schemas.agent_credentials", fromlist=["CredentialDetail"]).CredentialDetail.model_fields


@pytest.mark.asyncio
async def test_resolver_migrates_only_the_exact_legacy_official_prompt():
    session = _ResolverSession(10)
    session.settings.business_prompt = LEGACY_RECOMMENDED_BUSINESS_PROMPT
    config = await AgentUserConfigResolver(session).resolve(10, request_source="debug")
    assert session.settings.business_prompt == RECOMMENDED_BUSINESS_PROMPT
    assert session.settings.prompt_version == 3
    assert session.settings.settings_version == 6
    assert LEGACY_RECOMMENDED_BUSINESS_PROMPT not in config.effective_prompt


@pytest.mark.asyncio
async def test_resolver_migrates_the_previous_official_business_template():
    session = _ResolverSession(10)
    session.settings.business_prompt = PREVIOUS_RECOMMENDED_BUSINESS_PROMPT
    await AgentUserConfigResolver(session).resolve(10, request_source="debug")
    assert session.settings.business_prompt == RECOMMENDED_BUSINESS_PROMPT
    assert session.settings.prompt_version == 3
    assert session.settings.settings_version == 6

"""Opt-in MySQL acceptance coverage for user-scoped Agent configuration.

Set ``A21_MYSQL_URL`` to an isolated MySQL database.  This suite never uses a
project database and makes no Provider, product-tool, draft, or send request.
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes import agent as agent_routes
from app.api.routes._exports import api_router
from common.models import (
    AgentGlobalSettings,
    AgentLegacyConfigClaim,
    AgentProviderCredential,
    AgentUserSettings,
    User,
    UserRole,
    UserStatus,
)
from common.schemas.agent import AgentSettingsUpdate
from common.services.agent_user_config_resolver import AgentUserConfigResolver


MYSQL_URL = os.getenv("A21_MYSQL_URL")
pytestmark = pytest.mark.skipif(not MYSQL_URL, reason="requires isolated A21_MYSQL_URL")


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine(MYSQL_URL, pool_pre_ping=True)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        for model in (AgentLegacyConfigClaim, AgentUserSettings, AgentProviderCredential, AgentGlobalSettings):
            await session.execute(delete(model))
        await session.execute(delete(User).where(User.id.in_((91001, 91002))))
        session.add_all([
            User(id=91001, username="user_a", email="user_a@example.test", password_hash="test", status=UserStatus.ACTIVE, role=UserRole.ADMIN),
            User(id=91002, username="user_b", email="user_b@example.test", password_hash="test", status=UserStatus.ACTIVE, role=UserRole.ADMIN),
        ])
        await session.commit()
    try:
        yield maker
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_two_user_resolver_isolation_and_restart_recovery(db):
    async with db() as session:
        credential_a = AgentProviderCredential(platform_user_id=91001, name="a-key", api_key="a-synthetic-key", enabled=True, credential_version=4)
        credential_b = AgentProviderCredential(platform_user_id=91002, name="b-key", api_key="b-synthetic-key", enabled=True, credential_version=7)
        session.add_all([credential_a, credential_b])
        await session.flush()
        setting_a = AgentUserSettings(platform_user_id=91001, enabled=False, trigger_mode="manual", business_prompt="A business prompt", product_intelligence_enabled=True, product_intelligence_base_url="https://a-products.example.test", active_credential_id=credential_a.id, allowed_tools_json=["search_products"], settings_version=3)
        setting_b = AgentUserSettings(platform_user_id=91002, enabled=False, trigger_mode="manual", business_prompt="B business prompt", product_intelligence_enabled=True, product_intelligence_base_url="https://b-products.example.test", active_credential_id=credential_b.id, allowed_tools_json=["search_products"], settings_version=8)
        session.add_all([setting_a, setting_b]); await session.commit()

    async with db() as session:
        a = await AgentUserConfigResolver(session).resolve(91001, request_source="a21")
        b = await AgentUserConfigResolver(session).resolve(91002, request_source="a21")
        assert (a.settings_id, a.credential_id, a.settings_version) == (setting_a.id, credential_a.id, 3)
        assert (b.settings_id, b.credential_id, b.settings_version) == (setting_b.id, credential_b.id, 8)
        assert a.product_intelligence_base_url == "https://a-products.example.test"
        assert b.product_intelligence_base_url == "https://b-products.example.test"
        assert a.effective_prompt_hash != b.effective_prompt_hash
        assert a.resolved_config_hash != b.resolved_config_hash
        assert "synthetic-key" not in repr(a) and "business prompt" not in repr(a)

    # A new session represents process reconstruction: only persisted values
    # are available, and empty process environment values cannot override them.
    async with db() as session:
        restored_a = await AgentUserConfigResolver(session).resolve(91001, request_source="restart")
        restored_b = await AgentUserConfigResolver(session).resolve(91002, request_source="restart")
        assert (restored_a.settings_id, restored_a.settings_version, restored_a.credential_id, restored_a.credential_version) == (setting_a.id, 3, credential_a.id, 4)
        assert (restored_a.effective_prompt_hash, restored_a.resolved_config_hash) == (a.effective_prompt_hash, a.resolved_config_hash)
        assert restored_a.product_intelligence_base_url == "https://a-products.example.test"
        assert restored_b.product_intelligence_base_url == "https://b-products.example.test"

        # Route handlers use authenticated context only; a caller cannot supply
        # another owner through a credential ID or settings payload.
        with pytest.raises(HTTPException) as denied:
            await agent_routes.credential_detail(credential_b.id, SimpleNamespace(id=91001), session)
        assert denied.value.status_code == 404
        for handler in (agent_routes.activate_credential, agent_routes.delete_credential, agent_routes.test_credential):
            with pytest.raises(HTTPException) as denied:
                await handler(credential_b.id, SimpleNamespace(id=91001), session)
            assert denied.value.status_code == 404
        updated = await agent_routes.update_agent_settings(
            AgentSettingsUpdate(system_prompt="A updated prompt"), SimpleNamespace(id=91001), session,
        )
        assert updated.settings_version == 4
        b_after = (await session.execute(select(AgentUserSettings).where(AgentUserSettings.platform_user_id == 91002))).scalar_one()
        assert b_after.settings_version == 8 and b_after.business_prompt == "B business prompt"


@pytest.mark.asyncio
async def test_legacy_claim_is_safe_atomic_and_single_winner(db):
    async with db() as session:
        credential = AgentProviderCredential(name="legacy-key", api_key="legacy-synthetic-key", enabled=True, credential_version=2)
        session.add(credential); await session.flush()
        session.add(AgentGlobalSettings(id=1, enabled=True, trigger_mode="incoming_draft", system_prompt="legacy secret prompt", active_credential_id=credential.id, allowed_tools_json=["search_products"]))
        await session.commit()

    async with db() as session:
        summary = await agent_routes.get_legacy_config_summary(SimpleNamespace(id=91001), session)
        assert summary["claimable"] is True
        assert "legacy-synthetic-key" not in str(summary)
        assert "legacy secret prompt" not in str(summary)
        with pytest.raises(Exception):
            agent_routes.LegacyConfigClaimPayload.model_validate({"confirm": False})

    async def claim(user_id: int):
        async with db() as session:
            try:
                return await agent_routes.claim_legacy_config(agent_routes.LegacyConfigClaimPayload(confirm=True), SimpleNamespace(id=user_id), session)
            except HTTPException as exc:
                return exc.status_code

    results = await asyncio.gather(claim(91001), claim(91002))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert 409 in results

    async with db() as session:
        claim_row = (await session.execute(select(AgentLegacyConfigClaim))).scalar_one()
        setting = (await session.execute(select(AgentUserSettings).where(AgentUserSettings.id == claim_row.settings_id))).scalar_one()
        credential = await session.get(AgentProviderCredential, claim_row.credential_id)
        assert setting.platform_user_id == credential.platform_user_id == claim_row.platform_user_id
        assert setting.enabled is False and setting.trigger_mode == "manual"
        assert setting.active_credential_id == credential.id


def test_claim_routes_are_registered_in_openapi_without_bootstrapping_runtime():
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    schema = app.openapi()
    assert set(schema["paths"]["/api/v1/admin/agent-settings/legacy-config"]) == {"get"}
    assert set(schema["paths"]["/api/v1/admin/agent-settings/legacy-config/claim"]) == {"post"}

"""Opt-in isolated MySQL acceptance for Debug traces and lightweight fixtures."""
from __future__ import annotations

import os

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.agent_debug_fixture_manager import AgentDebugFixtureManager, DebugFixtureError
from common.db.base_class import Base
from common.models import (
    AgentConversation, AgentDebugFixture, AgentDraftSendAttempt, AgentExecutionEvent,
    AgentProductSource, AgentReplyDraft, AgentRun, AgentUserSettings, User, UserRole, UserStatus,
)
from common.services.agent_execution_events import ExecutionEventWriter
from common.services.product_source_router import ProductSourceError, ProductSourceRouter


MYSQL_URL = os.getenv("DEBUG_FIXTURE_MYSQL_URL")
pytestmark = pytest.mark.skipif(not MYSQL_URL, reason="requires isolated DEBUG_FIXTURE_MYSQL_URL")


@pytest_asyncio.fixture
async def db(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    engine = create_async_engine(MYSQL_URL, pool_pre_ping=True)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with maker() as session:
        for model in (AgentExecutionEvent, AgentDraftSendAttempt, AgentReplyDraft, AgentRun, AgentConversation, AgentDebugFixture, AgentProductSource, AgentUserSettings):
            await session.execute(delete(model))
        await session.execute(delete(User).where(User.id.in_((92001, 92002))))
        session.add_all([
            User(id=92001, username="debug_a", email="debug_a@example.test", password_hash="test", status=UserStatus.ACTIVE, role=UserRole.ADMIN),
            User(id=92002, username="debug_b", email="debug_b@example.test", password_hash="test", status=UserStatus.ACTIVE, role=UserRole.ADMIN),
        ])
        await session.commit()
    try:
        yield maker
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_fixture_initialize_modes_owner_isolation_and_cleanup(db):
    async with db() as session:
        real_source = AgentProductSource(platform_user_id=92001, name="real-preserved", source_type="http_product_v1", base_url="https://products.example.test", enabled=True, parameter_mapping_json={}, response_mapping_json={}, protected_price_mapping_json={}, authentication_type="none")
        session.add(real_source)
        await session.commit()

    async with db() as session:
        manager = AgentDebugFixtureManager(session)
        initialized = await manager.initialize(platform_user_id=92001, namespace="mysql-debug")
        repeated = await manager.initialize(platform_user_id=92001, namespace="mysql-debug")
        assert initialized["product_source"]["id"] == repeated["product_source"]["id"]
        assert initialized["tools"] == ["product.list_categories", "product.search_products", "product.get_product_detail"]
        with pytest.raises(DebugFixtureError, match="debug_fixture_not_found"):
            await manager.status(platform_user_id=92002, namespace="mysql-debug")

        router = ProductSourceRouter(session, 92001)
        categories = await router.category_tree()
        products, _ = await router.search_page(__import__("common.schemas.product_intelligence", fromlist=["ProductSearchInput"]).ProductSearchInput(query="网球拍", limit=3))
        detail = await router.product("debug-racket-100")
        assert [row.name for row in categories] == ["网球", "运动配件"]
        assert [row.product_id for row in products] == ["debug-racket-100", "debug-racket-98"]
        assert detail.product_id == "debug-racket-100"

        await manager.set_mode(platform_user_id=92001, namespace="mysql-debug", mode="timeout")
        router.source = None
        with pytest.raises(ProductSourceError, match="source_timeout"):
            await router.category_tree()

        cleaned = await manager.cleanup(platform_user_id=92001, namespace="mysql-debug")
        repeated_cleanup = await manager.cleanup(platform_user_id=92001, namespace="mysql-debug")
        assert cleaned["removed"] == {"sources": 1, "fixtures": 1}
        assert repeated_cleanup["already_clean"] is True
        assert (await session.execute(select(func.count()).select_from(AgentProductSource).where(AgentProductSource.name == "real-preserved"))).scalar_one() == 1
        settings = (await session.execute(select(AgentUserSettings).where(AgentUserSettings.platform_user_id == 92001))).scalar_one()
        assert settings.active_product_source_id is None
        assert settings.allowed_tools_json == []
        assert (await session.execute(select(func.count()).select_from(AgentReplyDraft))).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(AgentDraftSendAttempt))).scalar_one() == 0


@pytest.mark.asyncio
async def test_execution_event_restart_recovery_and_run_idempotency(db):
    async with db() as session:
        conversation = AgentConversation(conversation_key="mysql-debug-restart", cookie_id="debug:92001", chat_id="restart", item_id="")
        session.add(conversation)
        await session.flush()
        run = AgentRun(conversation_id=conversation.id, source_message_id="debug:request", idempotency_key="mysql-debug-idempotency", status="running", run_source="debug_console", platform_user_id=92001, model="deepseek-chat", credential_version=1)
        session.add(run)
        await session.flush()
        writer = ExecutionEventWriter(session, platform_user_id=92001, run_id=run.id, debug_session_id="restart", config_snapshot_hash="a" * 64, context_hash="b" * 64)
        await writer.emit("request_received", status="success", summary={"run_source": "debug_console"})
        await writer.emit("provider_decision_failed", phase="decision", status="failed", summary={"attempt": 1, "retryable": True}, error_code="provider_timeout")
        run.status = "provider_failed"
        run.error_code = "provider_timeout"
        await session.commit()
        run_id = run.id

    async with db() as session:
        restored = await session.get(AgentRun, run_id)
        events = list((await session.execute(select(AgentExecutionEvent).where(AgentExecutionEvent.run_id == run_id).order_by(AgentExecutionEvent.sequence))).scalars())
        assert restored.status == "provider_failed"
        assert [row.sequence for row in events] == [1, 2]
        assert {row.safe_summary_json["correlation_id"] for row in events} == {f"AR-{run_id:08X}"}
        duplicate = AgentRun(conversation_id=restored.conversation_id, source_message_id="debug:request", idempotency_key="mysql-debug-idempotency", status="running", run_source="debug_console", platform_user_id=92001, model="deepseek-chat", credential_version=1)
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()
        assert (await session.execute(select(func.count()).select_from(AgentReplyDraft))).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(AgentDraftSendAttempt))).scalar_one() == 0

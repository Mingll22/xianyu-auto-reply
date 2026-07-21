"""Opt-in isolated MySQL acceptance for Debug traces and lightweight fixtures."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.agent_debug_fixture_manager import AgentDebugFixtureManager, DebugFixtureError
from common.db.base_class import Base
from common.models import (
    AgentConversation, AgentConversationMessage, AgentDebugFixture, AgentDraftSendAttempt, AgentExecutionEvent,
    AgentProductSource, AgentReplyDraft, AgentRun, AgentUserSettings, User, UserRole, UserStatus,
)
from common.models.xy_catalog_item import XYCatalogItem
from common.agent.runtime import AgentRunResult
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
        for model in (AgentExecutionEvent, AgentDraftSendAttempt, AgentReplyDraft, AgentRun, AgentConversation, AgentDebugFixture, AgentProductSource, AgentUserSettings, XYCatalogItem):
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
        source_id = initialized["product_source"]["id"]
        expected_product_ids = [
            f"src:{source_id}:debug-racket-100",
            f"src:{source_id}:debug-racket-98",
        ]
        detail = await router.product(expected_product_ids[0])
        assert [row.name for row in categories] == ["网球", "运动配件"]
        assert [row.product_id for row in products] == expected_product_ids
        assert detail.product_id == expected_product_ids[0]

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


@pytest.mark.asyncio
async def test_debug_session_linked_item_is_owner_scoped_and_run_snapshot_survives_unlink(db):
    from app.api.routes import agent as routes
    from fastapi import HTTPException

    owner = SimpleNamespace(id=92001)
    now = datetime.now(timezone.utc)
    session_id = str(uuid.uuid4())
    async with db() as session:
        session.add_all([
            XYCatalogItem(owner_id=92001, account_pk=1, item_id="xy-owner-item", title="Owner Wilson 网球拍", price=None, ai_prompt=None, is_polished=False, metadata_json={"status": "在售", "product_id": "inventory-1"}, created_at=now, updated_at=now),
            XYCatalogItem(owner_id=92002, account_pk=2, item_id="xy-other-item", title="Other 商品", price=None, ai_prompt=None, is_polished=False, metadata_json={"status": "在售"}, created_at=now, updated_at=now),
        ])
        conversation = AgentConversation(
            conversation_key=f"debug:92001:{session_id}:", cookie_id="debug:92001",
            chat_id=session_id, item_id="", status="active",
        )
        session.add(conversation)
        await session.commit()

        found = await routes.search_debug_items(query="Wilson", limit=20, current=owner, session=session)
        assert [item["item_id"] for item in found["items"]] == ["xy-owner-item"]
        linked = await routes.update_debug_session_linked_item(
            uuid.UUID(session_id), routes.DebugSessionLinkedItemPayload(item_id="xy-owner-item"),
            current=owner, session=session,
        )
        assert linked["linked_item"]["linked_product_id"] == "inventory-1"

        with pytest.raises(HTTPException) as exc:
            await routes.update_debug_session_linked_item(
                uuid.UUID(session_id), routes.DebugSessionLinkedItemPayload(item_id="xy-other-item"),
                current=owner, session=session,
            )
        assert exc.value.status_code == 404

        snapshot = linked["linked_item"]
        run = AgentRun(
            conversation_id=conversation.id, source_message_id="debug:linked-item",
            idempotency_key="mysql:debug:linked-item", status="generated",
            run_source="debug_console", platform_user_id=92001, model="deepseek-chat",
            credential_version=1, context_snapshot_json={"debug_session_id": session_id, "linked_item": snapshot},
        )
        session.add(run)
        await session.commit()
        await routes.update_debug_session_linked_item(
            uuid.UUID(session_id), routes.DebugSessionLinkedItemPayload(item_id=None),
            current=owner, session=session,
        )
        await session.refresh(run)
        assert run.context_snapshot_json["linked_item"]["item_id"] == "xy-owner-item"
        assert run.context_snapshot_json["linked_item"]["snapshot_hash"] == snapshot["snapshot_hash"]
        assert (await session.execute(select(func.count()).select_from(AgentReplyDraft))).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(AgentDraftSendAttempt))).scalar_one() == 0


@pytest.mark.asyncio
async def test_opening_debug_sessions_expires_only_owner_scoped_stale_running_runs(db):
    from app.api.routes import agent as routes

    owner = SimpleNamespace(id=92001)
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    async with db() as session:
        owner_session_id = str(uuid.uuid4())
        other_session_id = str(uuid.uuid4())
        owner_conversation = AgentConversation(
            conversation_key=f"debug:92001:{owner_session_id}:",
            cookie_id="debug:92001", chat_id=owner_session_id, item_id="", status="active",
        )
        other_conversation = AgentConversation(
            conversation_key=f"debug:92002:{other_session_id}:",
            cookie_id="debug:92002", chat_id=other_session_id, item_id="", status="active",
        )
        session.add_all([owner_conversation, other_conversation])
        await session.flush()
        owner_run = AgentRun(
            conversation_id=owner_conversation.id, source_message_id="debug:stale-owner",
            idempotency_key="mysql:debug:stale-owner", status="running", run_source="debug_console",
            platform_user_id=92001, model="deepseek-chat", credential_version=1,
            started_at=stale_at, processing_started_at=stale_at, server_received_at=stale_at,
        )
        other_run = AgentRun(
            conversation_id=other_conversation.id, source_message_id="debug:stale-other",
            idempotency_key="mysql:debug:stale-other", status="running", run_source="debug_console",
            platform_user_id=92002, model="deepseek-chat", credential_version=1,
            started_at=stale_at, processing_started_at=stale_at, server_received_at=stale_at,
        )
        session.add_all([owner_run, other_run])
        await session.commit()

        await routes.list_debug_sessions(
            page=1, page_size=30, query=None, status=None, archived=False,
            current=owner, session=session,
        )
        await session.refresh(owner_run)
        await session.refresh(other_run)

        assert owner_run.status == "provider_failed"
        assert owner_run.error_code == "provider_timeout"
        assert owner_run.completed_at is not None
        terminal = (await session.execute(select(AgentExecutionEvent).where(
            AgentExecutionEvent.run_id == owner_run.id,
            AgentExecutionEvent.event_type == "run_failed",
        ))).scalar_one()
        assert terminal.error_code == "provider_timeout"
        assert terminal.safe_summary_json["timeout_seconds"] == 120
        assert other_run.status == "running"


@pytest.mark.asyncio
async def test_session_management_pagination_and_rerun_linkage_remain_owner_scoped(db, monkeypatch):
    from app.api.routes import agent as routes

    owner = SimpleNamespace(id=92001)
    other = SimpleNamespace(id=92002)
    async with db() as session:
        owner_conversations = []
        for index in range(50):
            session_id = str(uuid.uuid4())
            conversation = AgentConversation(
                conversation_key=f"debug:92001:{session_id}:", cookie_id="debug:92001",
                chat_id=session_id, item_id="", status="active",
            )
            session.add(conversation)
            await session.flush()
            session.add(AgentConversationMessage(
                conversation_id=conversation.id, source_message_id=f"debug:seed:{index}",
                role="user", content=f"调试会话 {index}", message_type="text",
            ))
            owner_conversations.append(conversation)

        other_session_id = str(uuid.uuid4())
        other_conversation = AgentConversation(
            conversation_key=f"debug:92002:{other_session_id}:", cookie_id="debug:92002",
            chat_id=other_session_id, item_id="", status="active",
        )
        session.add(other_conversation)
        await session.commit()

        first_page = await routes.list_debug_sessions(page=1, page_size=30, query=None, status=None, archived=False, current=owner, session=session)
        second_page = await routes.list_debug_sessions(page=2, page_size=30, query=None, status=None, archived=False, current=owner, session=session)
        other_page = await routes.list_debug_sessions(page=1, page_size=30, query=None, status=None, archived=False, current=other, session=session)
        assert first_page["total"] == 50
        assert len(first_page["items"]) == 30
        assert len(second_page["items"]) == 20
        assert not ({item["session_id"] for item in first_page["items"]} & {item["session_id"] for item in second_page["items"]})
        assert other_page["total"] == 1

        renamed = owner_conversations[0]
        rename_result = await routes.rename_debug_session(
            uuid.UUID(renamed.chat_id), routes.DebugSessionRenamePayload(title=" 售前 问答 "),
            current=owner, session=session,
        )
        assert rename_result["title"] == "售前 问答"
        await routes.archive_debug_session(uuid.UUID(renamed.chat_id), current=owner, session=session)
        active_page = await routes.list_debug_sessions(page=1, page_size=50, query=None, status=None, archived=False, current=owner, session=session)
        archived_page = await routes.list_debug_sessions(page=1, page_size=50, query=None, status=None, archived=True, current=owner, session=session)
        assert active_page["total"] == 49
        assert archived_page["total"] == 1
        assert archived_page["items"][0]["title"] == "售前 问答"

        run_conversation = owner_conversations[1]
        for index in range(99):
            session.add(AgentRun(
                conversation_id=run_conversation.id, source_message_id=f"debug:run:{index}",
                idempotency_key=f"mysql:debug:run:{index}", status="generated",
                run_source="debug_console", platform_user_id=92001, model="deepseek-chat",
                credential_version=1,
            ))
        source_run = AgentRun(
            conversation_id=run_conversation.id, source_message_id="debug:rerun-source",
            idempotency_key="mysql:debug:rerun-source", status="provider_failed",
            run_source="debug_console", platform_user_id=92001, model="deepseek-chat",
            credential_version=1, error_code="provider_timeout",
        )
        session.add(source_run)
        await session.flush()
        session.add(AgentConversationMessage(
            conversation_id=run_conversation.id, source_message_id=source_run.source_message_id,
            role="user", content="请继续回答", message_type="text", agent_run_id=source_run.id,
        ))
        session.add_all([
            AgentExecutionEvent(
                platform_user_id=92001, run_id=source_run.id, debug_session_id=run_conversation.chat_id, sequence=index + 1,
                event_type="request_received", phase="request", status="success",
                safe_summary_json={"correlation_id": f"AR-{source_run.id:08X}", "index": index},
            )
            for index in range(300)
        ])
        await session.commit()

        runs_page_one = await routes.get_debug_session_runs(uuid.UUID(run_conversation.chat_id), page=1, page_size=50, status=None, current=owner, session=session)
        runs_page_two = await routes.get_debug_session_runs(uuid.UUID(run_conversation.chat_id), page=2, page_size=50, status=None, current=owner, session=session)
        assert runs_page_one["total"] == 100
        assert len(runs_page_one["items"]) == 50
        assert len(runs_page_two["items"]) == 50
        large_trace = await routes.get_debug_run_trace(source_run.id, current=owner, session=session)
        assert len(large_trace["trace"]) == 300
        assert all("raw_response" not in event["detail"] for event in large_trace["trace"])

        class FakeResolver:
            def __init__(self, _session): pass
            async def resolve(self, _user_id, request_source):
                assert request_source == "debug"
                return SimpleNamespace()

        class FakeRuntime:
            def __init__(self, current_session): self.session = current_session
            async def generate(self, **kwargs):
                existing = (await self.session.execute(select(AgentRun).where(
                    AgentRun.conversation_id == run_conversation.id,
                    AgentRun.source_message_id == kwargs["source_message_id"],
                ))).scalar_one_or_none()
                if existing:
                    return AgentRunResult(existing.id, existing.status, existing.final_reply)
                rerun = AgentRun(
                    conversation_id=run_conversation.id, source_message_id=kwargs["source_message_id"],
                    idempotency_key=f"mysql:{kwargs['source_message_id']}", status="generated",
                    run_source="debug_console", platform_user_id=92001, model="deepseek-chat",
                    credential_version=1, final_reply="安全回答",
                )
                self.session.add(rerun)
                await self.session.flush()
                self.session.add(AgentConversationMessage(
                    conversation_id=run_conversation.id, source_message_id=kwargs["source_message_id"],
                    role="user", content=kwargs["content"], message_type="text", agent_run_id=rerun.id,
                ))
                return AgentRunResult(rerun.id, "generated", "安全回答")

        monkeypatch.setattr(routes, "AgentUserConfigResolver", FakeResolver)
        monkeypatch.setattr(routes, "AgentRuntime", FakeRuntime)
        request = routes.DebugRerunPayload(request_id=uuid.uuid4())
        rerun_result = await routes.rerun_debug_run(source_run.id, request, current=owner, session=session)
        duplicate_result = await routes.rerun_debug_run(source_run.id, request, current=owner, session=session)
        persisted = await session.get(AgentRun, rerun_result["run_id"])
        assert rerun_result["source_run_id"] == source_run.id
        assert duplicate_result["run_id"] == rerun_result["run_id"]
        assert duplicate_result["duplicate"] is True
        assert routes._rerun_source_run_id(persisted.source_message_id) == source_run.id
        assert (await session.execute(select(func.count()).select_from(AgentReplyDraft))).scalar_one() == 0
        assert (await session.execute(select(func.count()).select_from(AgentDraftSendAttempt))).scalar_one() == 0

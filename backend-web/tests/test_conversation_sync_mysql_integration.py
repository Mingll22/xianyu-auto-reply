"""Opt-in acceptance suite for an isolated MySQL database only.

Set ``CONVERSATION_SYNC_MYSQL_URL`` to a disposable schema. This suite never
connects to the project development schema and never makes remote or send calls.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from common.agent.context_builder import load_canonical_history, refresh_conversation_summary
from common.db.base_class import Base
from app.api.routes.conversation_sync import _prune_account_sync_runs
from common.models import CanonicalConversation, CanonicalConversationMessage, ConversationMessageProvenance, ConversationSyncCursor, ConversationSyncRun, ReplyPolicyCandidate, ReviewedReplyPolicy, XYAutoReplyMessageLog
from common.services.conversation_sync import ConversationSyncError, ConversationSyncService, ConversationSyncSettings, RemoteConversation, RemoteMessage, RemotePage, normalized_content_hash
from common.services.reply_policy_mining import ExtractedCandidate, ReplyPolicyMiningService, select_runtime_policies

MYSQL_URL = os.getenv("CONVERSATION_SYNC_MYSQL_URL")
if not MYSQL_URL and os.getenv("CONVERSATION_SYNC_MYSQL_DATABASE"):
    MYSQL_URL = URL.create(
        "mysql+asyncmy",
        username=os.getenv("MYSQL_USER"),
        password=os.getenv("MYSQL_PASSWORD"),
        host=os.getenv("MYSQL_HOST", "mysql"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        database=os.environ["CONVERSATION_SYNC_MYSQL_DATABASE"],
    )
pytestmark = pytest.mark.skipif(not MYSQL_URL, reason="requires isolated CONVERSATION_SYNC_MYSQL_URL")
SYNC_END = datetime(2026, 7, 16, 23, 59, 59)


class FakeProvider:
    def __init__(self):
        self.messages: list[RemoteMessage] = []
        self.fail_messages = False

    async def list_conversations(self, *, cursor, limit):
        return RemotePage((RemoteConversation("c-1", "buyer-1", datetime(2026, 7, 16, 10), datetime(2026, 7, 16, 10)),), None, False)

    async def list_messages(self, *, platform_conversation_id, cursor, limit):
        if self.fail_messages:
            raise RuntimeError("synthetic provider failure")
        return RemotePage(tuple(self.messages), None, False)


class PaginatedProvider(FakeProvider):
    async def list_messages(self, *, platform_conversation_id, cursor, limit):
        if cursor == "older-page":
            return RemotePage((remote_message(1),), None, False)
        return RemotePage((remote_message(2),), "older-page", True)


@pytest_asyncio.fixture
async def db(monkeypatch):
    engine = create_async_engine(MYSQL_URL, pool_pre_ping=True)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)

    @asynccontextmanager
    async def unlocked(*_args, **_kwargs):
        yield SimpleNamespace(is_locked=True)

    monkeypatch.setattr("common.services.conversation_sync.distributed_lock", unlocked)
    try:
        yield maker
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()


def remote_message(index: int, *, seller: bool = False, content: str | None = None, message_id: str | None = None):
    return RemoteMessage(
        platform_conversation_id="c-1",
        platform_message_id=message_id if message_id is not None else f"m-{index}",
        client_message_id=None,
        sender_platform_id="seller-1" if seller else "buyer-1",
        sender_role="seller" if seller else "buyer",
        direction="outbound" if seller else "inbound",
        message_type="text",
        content=content or f"消息 {index}",
        created_at=datetime(2026, 7, 16, 10) + timedelta(minutes=index),
    )


@pytest.mark.asyncio
async def test_incremental_idempotency_unknown_origin_and_cursor_rollback(db):
    provider = FakeProvider()
    provider.messages = [remote_message(1), remote_message(2, seller=True, content="历史卖家回复")]
    async with db() as session:
        service = ConversationSyncService(session, platform_user_id=91001, account_id="a-1", provider=provider)
        first_list = await service.sync_conversations(window_end_at=SYNC_END)
        first = await service.sync_messages(platform_conversation_id="c-1", window_end_at=SYNC_END)
        second = await service.sync_messages(platform_conversation_id="c-1", window_end_at=SYNC_END)
        assert first_list.inserted_count == 1
        assert (first.inserted_count, first.deduplicated_count) == (2, 0)
        assert (second.inserted_count, second.deduplicated_count) == (0, 2)
        seller = (await session.execute(select(CanonicalConversationMessage).where(CanonicalConversationMessage.sender_role == "seller"))).scalar_one()
        assert (seller.content_origin, seller.dispatch_origin, seller.reply_type, seller.origin_confidence) == ("imported_unknown", "external_unknown", "probable_human", "low")
        cursor = (await session.execute(select(ConversationSyncCursor).where(ConversationSyncCursor.scope == "messages"))).scalar_one()
        successful_watermark = cursor.watermark_at

        provider.fail_messages = True
        with pytest.raises(ConversationSyncError):
            await service.sync_messages(platform_conversation_id="c-1", window_end_at=SYNC_END)
        await session.refresh(cursor)
        assert cursor.watermark_at == successful_watermark
        assert cursor.consecutive_failures == 1


@pytest.mark.asyncio
async def test_page_limited_backfill_resumes_before_day_increment(db):
    provider = PaginatedProvider()
    settings = ConversationSyncSettings(page_size=1, max_pages=1, lookback_days=1)
    async with db() as session:
        service = ConversationSyncService(
            session,
            platform_user_id=91001,
            account_id="a-1",
            provider=provider,
            settings=settings,
        )
        await service.sync_conversations(window_end_at=SYNC_END)
        first = await service.sync_messages(
            platform_conversation_id="c-1",
            batch_id="batch-one",
            window_end_at=SYNC_END,
        )
        assert first.status == "partial"
        assert first.sync_mode == "initial_backfill"
        assert first.truncated is True
        cursor = (
            await session.execute(
                select(ConversationSyncCursor).where(ConversationSyncCursor.scope == "messages")
            )
        ).scalar_one()
        assert cursor.remote_cursor == "older-page"
        assert cursor.backfill_completed is False

        second = await service.sync_messages(
            platform_conversation_id="c-1",
            batch_id="batch-two",
            window_end_at=SYNC_END + timedelta(days=1),
        )
        assert second.status == "success"
        assert second.sync_mode == "resume_backfill"
        assert second.window_end_at == SYNC_END
        await session.refresh(cursor)
        assert cursor.remote_cursor is None
        assert cursor.backfill_completed is True
        assert (
            await session.execute(select(func.count()).select_from(CanonicalConversationMessage))
        ).scalar_one() == 2


@pytest.mark.asyncio
async def test_summary_window_policy_filter_review_and_owner_isolation(db):
    provider = FakeProvider()
    provider.messages = [
        *[remote_message(i, seller=i % 2 == 0) for i in range(1, 13)],
        remote_message(13, content="这款现在有库存吗"),
        remote_message(14, content="如果有的话今天能发吗"),
        remote_message(15, seller=True, content="库存需要先核实"),
        remote_message(16),
    ]
    async with db() as session:
        service = ConversationSyncService(session, platform_user_id=91001, account_id="a-1", provider=provider)
        await service.sync_conversations(window_end_at=SYNC_END); await service.sync_messages(platform_conversation_id="c-1", window_end_at=SYNC_END)
        conversation = (await session.execute(select(CanonicalConversation))).scalar_one()
        sellers = list((await session.execute(select(CanonicalConversationMessage).where(CanonicalConversationMessage.sender_role == "seller").order_by(CanonicalConversationMessage.id))).scalars())
        trusted = sellers[-1]
        trusted.content_origin = "human"; trusted.dispatch_origin = "human_action"; trusted.reply_type = "human"; trusted.origin_confidence = "high"
        await session.commit()

        summary = await refresh_conversation_summary(session, platform_user_id=91001, conversation_id=conversation.id)
        await session.commit()
        history = await load_canonical_history(session, platform_user_id=91001, account_id="a-1", platform_conversation_id="c-1", current_question="库存", max_messages=4, token_budget=160)
        assert summary is not None and history.summary_until_message_id == summary.summary_until_message_id
        combined = (*history.recent_messages, *history.retrieved_messages)
        assert all(message.message_id > summary.summary_until_message_id for message in combined)
        assert len({message.message_id for message in combined}) == len(combined)
        assert history.token_estimate <= 160
        other = await load_canonical_history(session, platform_user_id=91002, account_id="a-1", platform_conversation_id="c-1", current_question="库存")
        assert other.conversation_id is None

        mining = ReplyPolicyMiningService(session, platform_user_id=91001)
        samples = await mining.select_samples(conversation_ids=(conversation.id,))
        assert [sample.message_id for sample in samples] == [trusted.id]
        assert "买家连续咨询：这款现在有库存吗\n如果有的话今天能发吗" in samples[0].text

        class Extractor:
            model_name = "synthetic"
            model_version = "v1"

            async def extract(self, selected):
                return (ExtractedCandidate("reply_guideline", "inventory", {"intent": "inventory"}, {"account_id": "a-1"}, "库存问题先核实工具事实", "调用商品工具确认后再回复，不承诺历史库存", ("不得虚构库存",), ("product.search_products",), ("工具与人工承诺冲突时人工复核",), (*tuple(row.message_id for row in selected), 999999)),)

        created = await mining.generate_candidates(extractor=Extractor(), conversation_ids=(conversation.id,))
        assert len(created) == 1 and created[0].status == "pending"
        assert created[0].source_message_ids_json == [trusted.id]
        additional = sellers[-2]
        additional.content_origin = "human"; additional.dispatch_origin = "human_action"; additional.reply_type = "human"; additional.origin_confidence = "high"
        await session.flush()
        duplicate = await mining.generate_candidates(extractor=Extractor(), conversation_ids=(conversation.id,))
        assert duplicate == []
        await session.refresh(created[0])
        assert set(created[0].source_message_ids_json) == {trusted.id, additional.id}
        assert created[0].support_count == 2
        assert await select_runtime_policies(session, platform_user_id=91001, account_id="a-1", intent="inventory", product_id=None, trigger_mode="manual") == []
        policy = await mining.approve(candidate_id=created[0].id, actor_user_id=91001)
        assert policy.scope_json == {"account_id": "a-1", "intent": "inventory"}
        await session.commit()
        selected = await select_runtime_policies(session, platform_user_id=91001, account_id="a-1", intent="inventory", product_id=None, trigger_mode="manual")
        assert [(row.id, row.version, row.status) for row in selected] == [(policy.id, 1, "published")]
        revised = await mining.revise_policy(
            policy_id=policy.id,
            actor_user_id=91001,
            instructions="库存问题必须调用商品工具核实；工具不可用时只说明需要进一步确认。",
        )
        await session.commit()
        selected = await select_runtime_policies(session, platform_user_id=91001, account_id="a-1", intent="inventory", product_id=None, trigger_mode="manual")
        assert [(row.id, row.version, row.status) for row in selected] == [(revised.id, 2, "published")]
        assert policy.effective_until is not None
        assert await select_runtime_policies(session, platform_user_id=91002, account_id="a-1", intent="inventory", product_id=None, trigger_mode="manual") == []
        assert (await session.execute(select(func.count()).select_from(ReplyPolicyCandidate))).scalar_one() == 1
        assert (await session.execute(select(func.count()).select_from(ReviewedReplyPolicy))).scalar_one() == 2


@pytest.mark.asyncio
async def test_automatic_dispatch_provenance_and_ambiguity_are_conservative(db):
    provider = FakeProvider()
    provider.messages = [
        remote_message(1, seller=True, content="AI 已发送", message_id="m-ai"),
        remote_message(2, seller=True, content="规则已发送", message_id="m-rule"),
        remote_message(3, seller=True, content="重复候选", message_id="m-ambiguous"),
    ]
    async with db() as session:
        session.add_all(
            [
                ConversationMessageProvenance(
                    event_id="ai-deterministic",
                    platform_user_id=91001,
                    account_id="a-1",
                    platform_conversation_id="c-1",
                    event_type="local_automatic_dispatch_recorded",
                    source_type="agent_ai_dispatch",
                    match_method="platform_message_id",
                    match_confidence="high",
                    platform_message_id="m-ai",
                    content_normalized_hash="unused-for-deterministic-match",
                    safe_evidence_json={},
                    created_at=datetime(2026, 7, 16, 10, 1),
                ),
                ConversationMessageProvenance(
                    event_id="rule-composite",
                    platform_user_id=91001,
                    account_id="a-1",
                    platform_conversation_id="c-1",
                    event_type="local_automatic_dispatch_recorded",
                    source_type="rule_template_dispatch",
                    match_method="content_time_window",
                    match_confidence="medium",
                    content_normalized_hash=normalized_content_hash("规则已发送"),
                    safe_evidence_json={},
                    created_at=datetime(2026, 7, 16, 10, 2),
                ),
            ]
        )
        ambiguous_hash = normalized_content_hash("重复候选")
        for index in range(2):
            session.add(
                ConversationMessageProvenance(
                    event_id=f"ambiguous-{index}",
                    platform_user_id=91001,
                    account_id="a-1",
                    platform_conversation_id="c-1",
                    event_type="local_automatic_dispatch_recorded",
                    source_type="rule_template_dispatch",
                    match_method="content_time_window",
                    match_confidence="medium",
                    content_normalized_hash=ambiguous_hash,
                    safe_evidence_json={},
                    created_at=datetime(2026, 7, 16, 10, 3),
                )
            )
        await session.commit()

        service = ConversationSyncService(
            session, platform_user_id=91001, account_id="a-1", provider=provider
        )
        await service.sync_conversations(window_end_at=SYNC_END)
        result = await service.sync_messages(platform_conversation_id="c-1", window_end_at=SYNC_END)
        rows = list(
            (
                await session.execute(
                    select(CanonicalConversationMessage).order_by(
                        CanonicalConversationMessage.remote_created_at
                    )
                )
            ).scalars()
        )
        assert (rows[0].content_origin, rows[0].dispatch_origin, rows[0].reply_type) == (
            "agent_ai",
            "automatic",
            "ai_automatic",
        )
        assert (rows[1].content_origin, rows[1].reply_type, rows[1].origin_confidence) == (
            "rule_template",
            "rule_automatic",
            "medium",
        )
        assert rows[2].reconciliation_status == "ambiguous"
        assert rows[2].content_origin == "imported_unknown"
        assert result.ambiguous_count == 1


@pytest.mark.asyncio
async def test_successful_auto_reply_log_matches_exact_text_only_within_ten_seconds(db):
    provider = FakeProvider()
    provider.messages = [
        RemoteMessage(
            platform_conversation_id="c-1", platform_message_id="m-boundary", client_message_id=None,
            sender_platform_id="seller-1", sender_role="seller", direction="outbound", message_type="text",
            content="  自动回复内容  ", created_at=datetime(2026, 7, 16, 10, 0, 0),
        ),
        RemoteMessage(
            platform_conversation_id="c-1", platform_message_id="m-late", client_message_id=None,
            sender_platform_id="seller-1", sender_role="seller", direction="outbound", message_type="text",
            content="超时同文", created_at=datetime(2026, 7, 16, 10, 1, 0),
        ),
        RemoteMessage(
            platform_conversation_id="c-1", platform_message_id="m-different", client_message_id=None,
            sender_platform_id="seller-1", sender_role="seller", direction="outbound", message_type="text",
            content="实际消息", created_at=datetime(2026, 7, 16, 10, 2, 0),
        ),
    ]
    async with db() as session:
        session.add_all([
            XYAutoReplyMessageLog(
                owner_id=91001, account_id="a-1", chat_id="c-1", sender_user_id="buyer-1",
                process_status="success", decision_reason="keyword", reply_strategy="keyword", reply_mode="text",
                reply_text="自动回复内容", send_status="success", created_at=datetime(2026, 7, 16, 10, 0, 10),
            ),
            XYAutoReplyMessageLog(
                owner_id=91001, account_id="a-1", chat_id="c-1", sender_user_id="buyer-1",
                process_status="success", decision_reason="keyword", reply_strategy="keyword", reply_mode="text",
                reply_text="超时同文", send_status="success", created_at=datetime(2026, 7, 16, 10, 1, 11),
            ),
            XYAutoReplyMessageLog(
                owner_id=91001, account_id="a-1", chat_id="c-1", sender_user_id="buyer-1",
                process_status="success", decision_reason="keyword", reply_strategy="keyword", reply_mode="text",
                reply_text="不同文本", send_status="success", created_at=datetime(2026, 7, 16, 10, 2, 5),
            ),
        ])
        await session.commit()
        service = ConversationSyncService(session, platform_user_id=91001, account_id="a-1", provider=provider)
        await service.sync_conversations(window_end_at=SYNC_END)
        await service.sync_messages(platform_conversation_id="c-1", window_end_at=SYNC_END)
        rows = list((await session.execute(select(CanonicalConversationMessage).order_by(CanonicalConversationMessage.remote_created_at))).scalars())
        assert (rows[0].content_origin, rows[0].dispatch_origin, rows[0].reply_type) == ("rule_template", "automatic", "rule_automatic")
        assert rows[0].origin_evidence_json["match_method"] == "composite"
        assert rows[1].content_origin == "imported_unknown"
        assert rows[1].reconciliation_status == "unmatched"
        assert rows[2].content_origin == "imported_unknown"
        assert rows[2].reconciliation_status == "unmatched"


@pytest.mark.asyncio
async def test_sync_run_retention_keeps_latest_batches_and_active_work(db):
    async with db() as session:
        for index in range(12):
            batch_id = f"batch-{index:02d}"
            started_at = SYNC_END + timedelta(minutes=index)
            session.add_all(
                [
                    ConversationSyncRun(
                        sync_run_id=f"root-{index:02d}",
                        batch_id=batch_id,
                        platform_user_id=91001,
                        account_id="a-1",
                        scope="account_batch",
                        trigger_source="scheduled",
                        sync_mode="batch",
                        started_at=started_at,
                        finished_at=started_at,
                        status="success",
                    ),
                    ConversationSyncRun(
                        sync_run_id=f"child-{index:02d}",
                        batch_id=batch_id,
                        platform_user_id=91001,
                        account_id="a-1",
                        scope="messages",
                        platform_conversation_id=f"conversation-{index:02d}",
                        trigger_source="scheduled",
                        sync_mode="incremental_day",
                        started_at=started_at,
                        finished_at=started_at,
                        status="success",
                    ),
                ]
            )
        session.add(
            ConversationSyncRun(
                sync_run_id="active-old-root",
                batch_id="active-old-batch",
                platform_user_id=91001,
                account_id="a-1",
                scope="account_batch",
                trigger_source="scheduled",
                sync_mode="batch",
                started_at=SYNC_END - timedelta(days=1),
                status="running",
            )
        )
        await session.commit()

        await _prune_account_sync_runs(session, owner_id=91001, account_id="a-1")

        rows = list(
            (
                await session.execute(
                    select(ConversationSyncRun).order_by(ConversationSyncRun.sync_run_id)
                )
            ).scalars()
        )
        root_ids = {row.sync_run_id for row in rows if row.scope == "account_batch"}
        child_batches = {row.batch_id for row in rows if row.scope == "messages"}
        assert "active-old-root" in root_ids
        assert {f"root-{index:02d}" for index in range(2, 12)} <= root_ids
        assert "root-00" not in root_ids and "root-01" not in root_ids
        assert child_batches == {f"batch-{index:02d}" for index in range(2, 12)}

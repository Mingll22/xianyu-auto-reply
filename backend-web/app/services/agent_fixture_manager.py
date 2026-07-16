"""Server-owned, development/test-only online-chat fixture lifecycle."""
from __future__ import annotations

import hashlib
import os

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import AgentApprovalAction, AgentConversation, AgentConversationMessage, AgentDraftSendAttempt, AgentFixtureNamespace, AgentReplyDraft, AgentRun, AgentToolCall, XYAccount


class FixtureError(ValueError):
    def __init__(self, code: str): self.code = code; super().__init__(code)


def _runtime_allowed() -> bool:
    return os.getenv("ENVIRONMENT", "production") in {"development", "test"}


def _fixture_key(platform_user_id: int, namespace: str) -> str:
    digest = hashlib.sha256(f"{platform_user_id}\0{namespace}".encode()).hexdigest()[:16]
    return f"{platform_user_id:x}-{digest}"


class AgentFixtureManager:
    def __init__(self, session: AsyncSession): self.session = session

    def _allowed(self) -> None:
        if not _runtime_allowed(): raise FixtureError("AGENT_FIXTURE_DISABLED")

    async def initialize(self, *, platform_user_id: int, namespace: str) -> dict:
        self._allowed()
        namespace = namespace.strip()
        if not namespace or len(namespace) > 96 or not namespace.replace("-", "").replace("_", "").isalnum():
            raise FixtureError("AGENT_FIXTURE_NAMESPACE_INVALID")
        row = (await self.session.execute(select(AgentFixtureNamespace).where(AgentFixtureNamespace.platform_user_id == platform_user_id, AgentFixtureNamespace.namespace == namespace))).scalar_one_or_none()
        if row: return await self.status(platform_user_id=platform_user_id, namespace=namespace)
        fixture_key = _fixture_key(platform_user_id, namespace)
        account_id = f"fixture:{fixture_key}:account"
        self.session.add(AgentFixtureNamespace(platform_user_id=platform_user_id, namespace=namespace))
        self.session.add(XYAccount(owner_id=platform_user_id, account_id=account_id, display_name="阶段7测试账号", cookie="fixture-no-cookie", login_method="fixture", status="active", metadata_json={"fixture_namespace": namespace, "fixture": True}))
        await self.session.flush()
        for suffix in ("a", "b"):
            conversation = AgentConversation(conversation_key=f"fixture:{fixture_key}:{suffix}", cookie_id=account_id, chat_id=f"fixture:{fixture_key}:{suffix}", buyer_id=f"fixture-buyer:{suffix}", item_id=f"fixture-item:{suffix}", status="fixture", fixture_namespace=namespace, platform_user_id=platform_user_id)
            self.session.add(conversation); await self.session.flush()
            run = AgentRun(conversation_id=conversation.id, source_message_id=f"fixture-source:{suffix}", idempotency_key=hashlib.sha256(f"{fixture_key}:{suffix}".encode()).hexdigest(), status="draft_pending", run_source="fixture", platform_user_id=platform_user_id, model="fixture", credential_version=0)
            self.session.add(run); await self.session.flush()
            self.session.add(AgentConversationMessage(conversation_id=conversation.id, source_message_id=f"fixture-source:{suffix}", role="user", content="这款网球拍多少钱？", message_type="text", agent_run_id=run.id))
            self.session.add(AgentReplyDraft(agent_run_id=run.id, conversation_id=conversation.id, content="您好，测试商品可正常下单。", status="pending", fixture_namespace=namespace, price_validation_status="non_price"))
        await self.session.commit()
        return await self.status(platform_user_id=platform_user_id, namespace=namespace)

    async def status(self, *, platform_user_id: int, namespace: str) -> dict:
        self._allowed()
        row = (await self.session.execute(select(AgentFixtureNamespace).where(AgentFixtureNamespace.platform_user_id == platform_user_id, AgentFixtureNamespace.namespace == namespace))).scalar_one_or_none()
        if not row: raise FixtureError("AGENT_FIXTURE_NOT_FOUND")
        conversations = list((await self.session.execute(select(AgentConversation).where(
            AgentConversation.fixture_namespace == namespace,
            AgentConversation.platform_user_id == platform_user_id,
        ))).scalars())
        conversation_ids = [c.id for c in conversations]
        drafts = list((await self.session.execute(select(AgentReplyDraft).where(
            AgentReplyDraft.fixture_namespace == namespace,
            AgentReplyDraft.conversation_id.in_(conversation_ids),
        ))).scalars()) if conversation_ids else []
        attempts = list((await self.session.execute(select(AgentDraftSendAttempt).where(
            AgentDraftSendAttempt.fixture_namespace == namespace,
            AgentDraftSendAttempt.platform_user_id == platform_user_id,
        ))).scalars())
        counts = {"sessions": len(conversations), "drafts": len(drafts), "pending": sum(d.status == "pending" for d in drafts), "edited": sum(d.status == "edited" for d in drafts), "failed": sum(d.status == "send_failed" for d in drafts), "unknown": sum(d.status == "send_unknown" for d in drafts), "attempts": len(attempts)}
        return {"namespace": namespace, "status": row.status, "mock_next_result": row.mock_next_result, "counts": counts, "sessions": [{"conversation_id": c.id, "chat_id": c.chat_id, "buyer": "测试买家", "item_id": c.item_id} for c in conversations], "fixture": True}

    async def set_mock_result(self, *, platform_user_id: int, namespace: str, result: str) -> dict:
        self._allowed()
        if result not in {"success", "failed", "unknown"}: raise FixtureError("AGENT_FIXTURE_MOCK_RESULT_INVALID")
        row = (await self.session.execute(select(AgentFixtureNamespace).where(AgentFixtureNamespace.platform_user_id == platform_user_id, AgentFixtureNamespace.namespace == namespace))).scalar_one_or_none()
        if not row: raise FixtureError("AGENT_FIXTURE_NOT_FOUND")
        row.mock_next_result = result; await self.session.commit()
        return {"namespace": namespace, "mock_next_result": result}

    async def cleanup(self, *, platform_user_id: int, namespace: str) -> dict:
        self._allowed()
        row = (await self.session.execute(select(AgentFixtureNamespace).where(AgentFixtureNamespace.platform_user_id == platform_user_id, AgentFixtureNamespace.namespace == namespace))).scalar_one_or_none()
        if not row: return {"namespace": namespace, "removed": 0, "already_clean": True}
        conversations = list((await self.session.execute(select(AgentConversation).where(
            AgentConversation.fixture_namespace == namespace,
            AgentConversation.platform_user_id == platform_user_id,
        ))).scalars())
        ids = [c.id for c in conversations]
        drafts = list((await self.session.execute(select(AgentReplyDraft).where(
            AgentReplyDraft.fixture_namespace == namespace,
            AgentReplyDraft.conversation_id.in_(ids),
        ))).scalars()) if ids else []
        draft_ids = [d.id for d in drafts]; run_ids = [d.agent_run_id for d in drafts]
        removed = len(conversations) + len(drafts)
        if draft_ids: await self.session.execute(delete(AgentApprovalAction).where(AgentApprovalAction.draft_id.in_(draft_ids)))
        await self.session.execute(delete(AgentDraftSendAttempt).where(
            AgentDraftSendAttempt.fixture_namespace == namespace,
            AgentDraftSendAttempt.platform_user_id == platform_user_id,
        ))
        if draft_ids:
            await self.session.execute(delete(AgentReplyDraft).where(AgentReplyDraft.id.in_(draft_ids)))
        if ids: await self.session.execute(delete(AgentConversationMessage).where(AgentConversationMessage.conversation_id.in_(ids)))
        if run_ids:
            await self.session.execute(delete(AgentToolCall).where(AgentToolCall.agent_run_id.in_(run_ids)))
            await self.session.execute(delete(AgentRun).where(AgentRun.id.in_(run_ids)))
        if ids: await self.session.execute(delete(AgentConversation).where(AgentConversation.id.in_(ids)))
        await self.session.execute(delete(XYAccount).where(
            XYAccount.owner_id == platform_user_id,
            XYAccount.account_id == f"fixture:{_fixture_key(platform_user_id, namespace)}:account",
        ))
        await self.session.delete(row); await self.session.commit()
        return {"namespace": namespace, "removed": removed, "already_clean": False}

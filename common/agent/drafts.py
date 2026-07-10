"""真实会话的草稿失效操作；调试会话永远不进入这里。"""
from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import AgentApprovalAction, AgentConversation, AgentReplyDraft, AgentRun


async def supersede_for_human_takeover(
    session: AsyncSession, *, cookie_id: str, chat_id: str, actor_user_id: int, reason: str = "human_takeover",
) -> int:
    conversations = list((await session.execute(select(AgentConversation).where(
        AgentConversation.cookie_id == cookie_id,
        AgentConversation.chat_id == chat_id,
        ~AgentConversation.cookie_id.startswith("debug:"),
    ))).scalars())
    changed = 0
    for conversation in conversations:
        drafts = list((await session.execute(select(AgentReplyDraft).where(
            AgentReplyDraft.conversation_id == conversation.id,
            AgentReplyDraft.status.in_(("pending", "edited", "approved")),
        ))).scalars())
        if not drafts:
            continue
        conversation.status = "human_takeover"
        for draft in drafts:
            result = await session.execute(update(AgentReplyDraft).where(
                AgentReplyDraft.id == draft.id,
                AgentReplyDraft.status.in_(("pending", "edited", "approved")),
            ).values(status="superseded"))
            if result.rowcount:
                changed += 1
                run = await session.get(AgentRun, draft.agent_run_id)
                if run and run.status not in {"sent", "sending"}:
                    run.status = "human_takeover"
                session.add(AgentApprovalAction(
                    draft_id=draft.id, actor_user_id=actor_user_id, action="human_takeover",
                    before_content=draft.edited_content or draft.content, after_content=None, reason=reason,
                ))
    return changed

"""Owner-scoped review workflow for mined human reply policies."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models import CanonicalConversationMessage, ReplyPolicyCandidate, ReviewedReplyPolicy, User
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver
from common.services.reply_policy_mining import (
    LLMPolicyCandidateExtractor,
    ReplyPolicyError,
    ReplyPolicyMiningService,
)


router = APIRouter(prefix="/agent/reply-policies", tags=["Agent Reply Policies"])


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_ids: list[int] = Field(default_factory=list, max_length=50)
    extraction_model: str | None = Field(default=None, min_length=1, max_length=120)


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instructions: str | None = Field(default=None, min_length=1, max_length=4000)
    scope: dict[str, Any] | None = None
    priority: int = Field(default=100, ge=0, le=1000)
    merge_policy_key: str | None = Field(default=None, min_length=1, max_length=120)


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=1, max_length=500)
    disposition: Literal["rejected", "one_time_exception"] = "rejected"


class ReviseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instructions: str = Field(min_length=1, max_length=4000)
    scope: dict[str, Any] | None = None
    priority: int | None = Field(default=None, ge=0, le=1000)


def _candidate_view(row: ReplyPolicyCandidate, *, include_rule: bool = True) -> dict:
    output = {
        "id": row.id,
        "candidate_type": row.candidate_type,
        "intent": row.intent,
        "scope": row.scope_json,
        "support_count": row.support_count,
        "conflict_count": row.conflict_count,
        "confidence": row.confidence,
        "risk_level": row.risk_level,
        "status": row.status,
        "source_message_ids": row.source_message_ids_json,
        "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at,
        "review_note": row.review_note,
        "merged_into_policy_key": row.merged_into_policy_key,
        "created_at": row.created_at,
    }
    if include_rule:
        output.update(
            trigger_conditions=row.trigger_conditions_json,
            proposed_rule=row.proposed_rule,
            response_guideline=row.response_guideline,
            prohibited_behavior=row.prohibited_behavior_json,
            required_tools=row.required_tools_json,
            manual_review_conditions=row.manual_review_conditions_json,
            extraction_model=row.extraction_model,
            extraction_model_version=row.extraction_model_version,
        )
    return output


def _policy_view(row: ReviewedReplyPolicy) -> dict:
    return {
        "id": row.id,
        "policy_key": row.policy_key,
        "version": row.version,
        "status": row.status,
        "priority": row.priority,
        "scope": row.scope_json,
        "conditions": row.conditions_json,
        "instructions": row.instructions,
        "safety_constraints": row.safety_constraints_json,
        "effective_from": row.effective_from,
        "effective_until": row.effective_until,
        "source_candidate_id": row.source_candidate_id,
        "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at,
    }


def _policy_http_error(exc: ReplyPolicyError) -> HTTPException:
    status = 404 if exc.code.endswith("NOT_FOUND") else 409
    return HTTPException(status_code=status, detail={"code": exc.code})


@router.post("/candidates/generate")
async def generate(
    payload: GenerateRequest,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    try:
        config = await AgentUserConfigResolver(session).resolve(
            current.id, request_source="reply_policy_mining", require_credential=True
        )
        extractor = LLMPolicyCandidateExtractor(config, payload.extraction_model)
        rows = await ReplyPolicyMiningService(session, platform_user_id=current.id).generate_candidates(
            extractor=extractor,
            conversation_ids=tuple(dict.fromkeys(payload.conversation_ids)),
        )
        await session.commit()
        return {"created_count": len(rows), "items": [_candidate_view(row) for row in rows]}
    except AgentConfigResolutionError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
    except ReplyPolicyError as exc:
        raise _policy_http_error(exc) from exc


@router.get("/candidates")
async def candidates(
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    conditions = [ReplyPolicyCandidate.platform_user_id == current.id]
    if status:
        conditions.append(ReplyPolicyCandidate.status == status)
    rows = (
        await session.execute(
            select(ReplyPolicyCandidate)
            .where(*conditions)
            .order_by(desc(ReplyPolicyCandidate.created_at))
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    total = (
        await session.execute(select(func.count()).select_from(ReplyPolicyCandidate).where(*conditions))
    ).scalar_one()
    return {"total": total, "items": [_candidate_view(row, include_rule=False) for row in rows]}


@router.get("/candidates/{candidate_id}")
async def candidate_detail(
    candidate_id: int,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    row = (
        await session.execute(
            select(ReplyPolicyCandidate).where(
                ReplyPolicyCandidate.id == candidate_id,
                ReplyPolicyCandidate.platform_user_id == current.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "POLICY_CANDIDATE_NOT_FOUND"})
    source_ids = [int(value) for value in row.source_message_ids_json if isinstance(value, int)]
    evidence = []
    if source_ids:
        messages = (
            await session.execute(
                select(CanonicalConversationMessage).where(
                    CanonicalConversationMessage.platform_user_id == current.id,
                    CanonicalConversationMessage.id.in_(source_ids),
                )
            )
        ).scalars().all()
        for message in messages:
            buyer_question = (
                await session.execute(
                    select(CanonicalConversationMessage.content)
                    .where(
                        CanonicalConversationMessage.platform_user_id == current.id,
                        CanonicalConversationMessage.conversation_id == message.conversation_id,
                        CanonicalConversationMessage.sender_role == "buyer",
                        CanonicalConversationMessage.is_recalled.is_(False),
                        CanonicalConversationMessage.remote_created_at <= message.remote_created_at,
                    )
                    .order_by(desc(CanonicalConversationMessage.remote_created_at), desc(CanonicalConversationMessage.id))
                    .limit(1)
                )
            ).scalar_one_or_none()
            evidence.append(
                {
                    "message_id": message.id,
                    "conversation_id": message.conversation_id,
                    "buyer_question_context": buyer_question,
                    "seller_reply": message.content,
                    "content_origin": message.content_origin,
                    "origin_confidence": message.origin_confidence,
                    "remote_created_at": message.remote_created_at,
                }
            )
    return {**_candidate_view(row), "evidence": evidence}


@router.post("/candidates/{candidate_id}/approve")
async def approve(
    candidate_id: int,
    payload: ApproveRequest,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    try:
        row = await ReplyPolicyMiningService(session, platform_user_id=current.id).approve(
            candidate_id=candidate_id,
            actor_user_id=current.id,
            instructions=payload.instructions,
            scope=payload.scope,
            priority=payload.priority,
            merge_policy_key=payload.merge_policy_key,
        )
        await session.commit()
        return _policy_view(row)
    except ReplyPolicyError as exc:
        raise _policy_http_error(exc) from exc


@router.post("/candidates/{candidate_id}/reject")
async def reject(
    candidate_id: int,
    payload: RejectRequest,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    try:
        await ReplyPolicyMiningService(session, platform_user_id=current.id).reject(
            candidate_id=candidate_id,
            actor_user_id=current.id,
            note=payload.note,
            one_time=payload.disposition == "one_time_exception",
        )
        await session.commit()
        return {"status": payload.disposition}
    except ReplyPolicyError as exc:
        raise _policy_http_error(exc) from exc


@router.get("/policies")
async def policies(
    status: str | None = Query(default=None, max_length=24),
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    conditions = [ReviewedReplyPolicy.platform_user_id == current.id]
    if status:
        conditions.append(ReviewedReplyPolicy.status == status)
    rows = (
        await session.execute(
            select(ReviewedReplyPolicy)
            .where(*conditions)
            .order_by(ReviewedReplyPolicy.policy_key, desc(ReviewedReplyPolicy.version))
            .limit(200)
        )
    ).scalars().all()
    return {"items": [_policy_view(row) for row in rows]}


@router.get("/policies/{policy_key}/versions")
async def policy_versions(
    policy_key: str,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    rows = (
        await session.execute(
            select(ReviewedReplyPolicy)
            .where(
                ReviewedReplyPolicy.platform_user_id == current.id,
                ReviewedReplyPolicy.policy_key == policy_key,
            )
            .order_by(desc(ReviewedReplyPolicy.version))
        )
    ).scalars().all()
    return {"items": [_policy_view(row) for row in rows]}


@router.post("/policies/{policy_id}/disable")
async def disable_policy(
    policy_id: int,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    try:
        row = await ReplyPolicyMiningService(session, platform_user_id=current.id).disable_policy(
            policy_id=policy_id, actor_user_id=current.id
        )
        await session.commit()
        return _policy_view(row)
    except ReplyPolicyError as exc:
        raise _policy_http_error(exc) from exc


@router.post("/policies/{policy_id}/revise")
async def revise_policy(
    policy_id: int,
    payload: ReviseRequest,
    current: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
):
    try:
        row = await ReplyPolicyMiningService(session, platform_user_id=current.id).revise_policy(
            policy_id=policy_id,
            actor_user_id=current.id,
            instructions=payload.instructions,
            scope=payload.scope,
            priority=payload.priority,
        )
        await session.commit()
        return _policy_view(row)
    except ReplyPolicyError as exc:
        raise _policy_http_error(exc) from exc

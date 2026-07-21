"""Human-reply policy candidate extraction, review, versioning, and runtime recall."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Protocol

from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import (
    AgentDraftSendAttempt,
    AgentReplyDraft,
    AgentRunPolicySelection,
    CanonicalConversation,
    CanonicalConversationMessage,
    ReplyPolicyCandidate,
    ReplyPolicyAuditEvent,
    ReviewedReplyPolicy,
)
from common.services.agent_provider_client import AgentProviderClient
from common.services.agent_user_config_resolver import ResolvedAgentConfig


class ReplyPolicyError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PolicySample:
    message_id: int
    sample_type: str
    text: str
    conversation_id: int


@dataclass(frozen=True)
class ExtractedCandidate:
    candidate_type: str
    intent: str
    trigger_conditions: dict[str, Any]
    scope: dict[str, Any]
    proposed_rule: str
    response_guideline: str
    prohibited_behavior: tuple[str, ...]
    required_tools: tuple[str, ...]
    manual_review_conditions: tuple[str, ...]
    source_message_ids: tuple[int, ...]


class PolicyCandidateExtractor(Protocol):
    model_name: str
    model_version: str

    async def extract(self, samples: tuple[PolicySample, ...]) -> tuple[ExtractedCandidate, ...]: ...


_SENSITIVE_PATTERN = re.compile(
    r"(?i)(cookie|authorization|bearer|api[_ -]?key|token|供应商|供货商|成本价|进货价|私钥|密码|手机号|微信号)"
)
_PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")


def redact_policy_text(value: str) -> str:
    text = _PHONE_PATTERN.sub("<redacted-phone>", str(value or ""))
    return text[:500]


def is_safe_policy_sample(value: str) -> bool:
    return bool(value.strip()) and _SENSITIVE_PATTERN.search(value) is None


def substantial_human_edit(original: str, final: str) -> bool:
    left = re.sub(r"\s+", "", original or "")
    right = re.sub(r"\s+", "", final or "")
    if not left or not right or left == right:
        return False
    punctuation = re.compile(r"[\W_]+", re.UNICODE)
    if punctuation.sub("", left) == punctuation.sub("", right):
        return False
    return SequenceMatcher(a=left, b=right).ratio() < 0.82


def human_edit_delta(original: str, final: str) -> str:
    before = set(re.findall(r"[\w\u4e00-\u9fff]{2,}", original or ""))
    after = [token for token in re.findall(r"[\w\u4e00-\u9fff]{2,}", final or "") if token not in before]
    return " ".join(dict.fromkeys(after))[:300]


def _normalized_policy_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _normalized_policy_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalized_policy_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_normalized_policy_value(item) for item in value)
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value.strip()).casefold()
    return value


def _normalized_rule(value: str) -> str:
    return re.sub(r"[\W_]+", "", str(value or "").casefold(), flags=re.UNICODE)


def _candidate_dedup_key(candidate: ExtractedCandidate, *, normalized: bool) -> str:
    material = json.dumps(
        {
            "type": candidate.candidate_type,
            "intent": candidate.intent.strip().casefold(),
            "scope": _normalized_policy_value(candidate.scope) if normalized else candidate.scope,
            "rule": (
                _normalized_rule(candidate.proposed_rule)
                if normalized
                else re.sub(r"\s+", " ", candidate.proposed_rule.strip()).casefold()
            ),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def candidate_dedup_key(candidate: ExtractedCandidate) -> str:
    """Return the canonical key while ignoring presentation-only differences."""
    return _candidate_dedup_key(candidate, normalized=True)


def candidate_dedup_keys(candidate: ExtractedCandidate) -> tuple[str, ...]:
    """Return canonical and legacy keys so existing candidates remain deduplicated."""
    keys = (candidate_dedup_key(candidate), _candidate_dedup_key(candidate, normalized=False))
    return tuple(dict.fromkeys(keys))


def _stored_candidate_dedup_key(row: ReplyPolicyCandidate) -> str:
    """Rebuild the canonical key for rows persisted before key normalization."""
    return candidate_dedup_key(
        ExtractedCandidate(
            candidate_type=row.candidate_type,
            intent=row.intent,
            trigger_conditions=row.trigger_conditions_json,
            scope=row.scope_json,
            proposed_rule=row.proposed_rule,
            response_guideline=row.response_guideline,
            prohibited_behavior=tuple(row.prohibited_behavior_json),
            required_tools=tuple(row.required_tools_json),
            manual_review_conditions=tuple(row.manual_review_conditions_json),
            source_message_ids=tuple(row.source_message_ids_json),
        )
    )


def decode_candidate_rows(content: str) -> list[Any]:
    """Decode a bounded candidate payload without trusting provider formatting."""
    text = str(content or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    decoder = json.JSONDecoder()
    decoded: Any = None
    for match in re.finditer(r"[\[{]", text):
        try:
            decoded, _ = decoder.raw_decode(text[match.start():])
            break
        except ValueError:
            continue
    if isinstance(decoded, list):
        return decoded
    if isinstance(decoded, dict):
        candidates = decoded.get("candidates")
        if isinstance(candidates, list):
            return candidates
        if "candidate_type" in decoded or "proposed_rule" in decoded:
            return [decoded]
    raise ReplyPolicyError("POLICY_EXTRACTION_RESPONSE_INVALID")


def _bounded_string_tuple(value: Any, *, limit: int, item_limit: int) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item).strip()[:item_limit] for item in value[:limit] if str(item).strip())


class LLMPolicyCandidateExtractor:
    model_version = "reply-policy-extractor-v2"

    def __init__(self, config: ResolvedAgentConfig, model_name: str | None = None):
        if config.credential is None:
            raise ReplyPolicyError("POLICY_EXTRACTION_CREDENTIAL_MISSING")
        self.config = config
        self.model_name = model_name or config.model
        self.client = AgentProviderClient()

    async def extract(self, samples: tuple[PolicySample, ...]) -> tuple[ExtractedCandidate, ...]:
        evidence = [
            {"message_id": row.message_id, "sample_type": row.sample_type, "text": redact_policy_text(row.text)}
            for row in samples[:40]
        ]
        result = await self.client.chat_completion(
            base_url=self.config.base_url,
            api_key=self.config.credential.api_key,
            timeout_seconds=min(self.config.request_timeout_seconds, 60),
            model=self.model_name,
            temperature=0.1,
            max_tokens=min(self.config.max_tokens, 2400),
            tools=None,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "从高可信人工客服证据中提炼可复用规则。只输出 JSON 数组。"
                        "每项字段必须为 candidate_type,intent,trigger_conditions,scope,proposed_rule,"
                        "response_guideline,prohibited_behavior,required_tools,manual_review_conditions,source_message_ids。"
                        "不得复制联系方式、一次性价格/库存/补偿或凭据。"
                        "价格只能沉淀销售策略和 pricing.propose_quote 的调用条件，库存只能沉淀何时查询以及有货/无货的表达方式；"
                        "不能把历史金额、库存数量或机械的‘人工确认’话术写进 response_guideline。"
                        "response_guideline 必须是日常卖家口语，短句直说，不使用 AI 客服腔。"
                    ),
                },
                {"role": "user", "content": json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))},
            ],
        )
        if result.error_code:
            raise ReplyPolicyError("POLICY_EXTRACTION_PROVIDER_FAILED")
        content = result.message.get("content")
        if not isinstance(content, str):
            raise ReplyPolicyError("POLICY_EXTRACTION_RESPONSE_INVALID")
        rows = decode_candidate_rows(content)
        allowed_ids = {sample.message_id for sample in samples}
        output: list[ExtractedCandidate] = []
        for row in rows[:20]:
            if not isinstance(row, dict):
                continue
            raw_source_ids = row.get("source_message_ids")
            if not isinstance(raw_source_ids, list):
                continue
            source_ids = tuple(
                int(value) for value in raw_source_ids
                if isinstance(value, int) and value in allowed_ids
            )
            if not source_ids:
                continue
            proposed_rule = str(row.get("proposed_rule") or "").strip()[:2000]
            guideline = str(row.get("response_guideline") or "").strip()[:2000]
            if not proposed_rule or not guideline or not is_safe_policy_sample(proposed_rule + guideline):
                continue
            output.append(
                ExtractedCandidate(
                    candidate_type=str(row.get("candidate_type") or "reply_guideline")[:32],
                    intent=str(row.get("intent") or "general")[:80],
                    trigger_conditions=row.get("trigger_conditions") if isinstance(row.get("trigger_conditions"), dict) else {},
                    scope=row.get("scope") if isinstance(row.get("scope"), dict) else {},
                    proposed_rule=proposed_rule,
                    response_guideline=guideline,
                    prohibited_behavior=_bounded_string_tuple(row.get("prohibited_behavior"), limit=20, item_limit=300),
                    required_tools=_bounded_string_tuple(row.get("required_tools"), limit=10, item_limit=80),
                    manual_review_conditions=_bounded_string_tuple(
                        row.get("manual_review_conditions"), limit=20, item_limit=300
                    ),
                    source_message_ids=source_ids,
                )
            )
        return tuple(output)


class ReplyPolicyMiningService:
    def __init__(self, session: AsyncSession, *, platform_user_id: int):
        self.session = session
        self.platform_user_id = platform_user_id

    async def select_samples(
        self,
        *,
        conversation_ids: tuple[int, ...] = (),
        limit: int = 200,
    ) -> tuple[PolicySample, ...]:
        conditions = [
            CanonicalConversationMessage.platform_user_id == self.platform_user_id,
            CanonicalConversationMessage.sender_role == "seller",
            CanonicalConversationMessage.origin_confidence == "high",
            CanonicalConversationMessage.is_recalled.is_(False),
            CanonicalConversation.source_kind == "remote",
            CanonicalConversation.fixture_namespace.is_(None),
        ]
        if conversation_ids:
            conditions.append(CanonicalConversationMessage.conversation_id.in_(conversation_ids))
        rows = list(
            (
                await self.session.execute(
                    select(CanonicalConversationMessage)
                    .join(CanonicalConversation, CanonicalConversation.id == CanonicalConversationMessage.conversation_id)
                    .where(
                        *conditions,
                        CanonicalConversationMessage.content_origin.in_(("human", "agent_ai_edited")),
                    )
                    .order_by(desc(CanonicalConversationMessage.remote_created_at))
                    .limit(limit)
                )
            ).scalars().all()
        )
        output: list[PolicySample] = []
        for row in rows:
            if not is_safe_policy_sample(row.content):
                continue
            previous_seller = (
                await self.session.execute(
                    select(
                        CanonicalConversationMessage.remote_created_at,
                        CanonicalConversationMessage.id,
                    )
                    .where(
                        CanonicalConversationMessage.platform_user_id == self.platform_user_id,
                        CanonicalConversationMessage.conversation_id == row.conversation_id,
                        CanonicalConversationMessage.sender_role == "seller",
                        CanonicalConversationMessage.is_recalled.is_(False),
                        or_(
                            CanonicalConversationMessage.remote_created_at < row.remote_created_at,
                            and_(
                                CanonicalConversationMessage.remote_created_at == row.remote_created_at,
                                CanonicalConversationMessage.id < row.id,
                            ),
                        ),
                    )
                    .order_by(desc(CanonicalConversationMessage.remote_created_at), desc(CanonicalConversationMessage.id))
                    .limit(1)
                )
            ).one_or_none()
            buyer_conditions = [
                CanonicalConversationMessage.platform_user_id == self.platform_user_id,
                CanonicalConversationMessage.conversation_id == row.conversation_id,
                CanonicalConversationMessage.sender_role == "buyer",
                CanonicalConversationMessage.is_recalled.is_(False),
                or_(
                    CanonicalConversationMessage.remote_created_at < row.remote_created_at,
                    and_(
                        CanonicalConversationMessage.remote_created_at == row.remote_created_at,
                        CanonicalConversationMessage.id < row.id,
                    ),
                ),
            ]
            if previous_seller is not None:
                previous_at, previous_id = previous_seller
                buyer_conditions.append(
                    or_(
                        CanonicalConversationMessage.remote_created_at > previous_at,
                        and_(
                            CanonicalConversationMessage.remote_created_at == previous_at,
                            CanonicalConversationMessage.id > previous_id,
                        ),
                    )
                )
            buyer_questions = list(
                (
                    await self.session.execute(
                        select(CanonicalConversationMessage.content)
                        .where(*buyer_conditions)
                        .order_by(
                            desc(CanonicalConversationMessage.remote_created_at),
                            desc(CanonicalConversationMessage.id),
                        )
                        .limit(5)
                    )
                ).scalars().all()
            )
            questions = [
                redact_policy_text(value)
                for value in reversed(buyer_questions)
                if is_safe_policy_sample(value)
            ]
            question = "\n".join(questions)
            if not question:
                self._audit(
                    "source_message_skipped",
                    details={"reason": "buyer_context_missing", "message_id": row.id},
                )
                continue
            if row.content_origin == "human":
                output.append(
                    PolicySample(
                        row.id,
                        "human_reply",
                        f"买家连续咨询：{question}\n卖家人工回复：{redact_policy_text(row.content)}",
                        row.conversation_id,
                    )
                )
                continue
            if not row.agent_draft_id:
                continue
            draft = await self.session.get(AgentReplyDraft, row.agent_draft_id)
            final = (draft.edited_content or draft.content) if draft else ""
            if draft and substantial_human_edit(draft.content, final):
                delta = human_edit_delta(draft.content, final)
                if delta and is_safe_policy_sample(delta):
                    output.append(
                        PolicySample(
                            row.id,
                            "human_edit_delta",
                            (
                                f"买家连续咨询：{question}\n"
                                f"人工最终回复：{redact_policy_text(row.content)}\n"
                                f"相对初稿的修改重点：{redact_policy_text(delta)}"
                            ),
                            row.conversation_id,
                        )
                    )
        return tuple(output)

    async def generate_candidates(
        self,
        *,
        extractor: PolicyCandidateExtractor,
        conversation_ids: tuple[int, ...] = (),
    ) -> list[ReplyPolicyCandidate]:
        self._audit("candidate_generation_started", details={"conversation_count": len(conversation_ids)})
        samples = await self.select_samples(conversation_ids=conversation_ids)
        self._audit("source_messages_selected", details={"source_count": len(samples)})
        if not samples:
            return []
        extracted = await extractor.extract(samples)
        allowed_source_ids = {sample.message_id for sample in samples}
        created: list[ReplyPolicyCandidate] = []
        for raw_candidate in extracted:
            source_ids = tuple(
                dict.fromkeys(
                    value
                    for value in raw_candidate.source_message_ids
                    if isinstance(value, int) and value in allowed_source_ids
                )
            )
            if not source_ids:
                self._audit("candidate_dropped", details={"reason": "source_evidence_invalid"})
                continue
            safety_material = json.dumps(
                {
                    "trigger_conditions": raw_candidate.trigger_conditions,
                    "scope": raw_candidate.scope,
                    "proposed_rule": raw_candidate.proposed_rule,
                    "response_guideline": raw_candidate.response_guideline,
                    "prohibited_behavior": raw_candidate.prohibited_behavior,
                    "required_tools": raw_candidate.required_tools,
                    "manual_review_conditions": raw_candidate.manual_review_conditions,
                },
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )
            if not is_safe_policy_sample(safety_material):
                self._audit("candidate_dropped", details={"reason": "unsafe_candidate_material"})
                continue
            candidate = replace(raw_candidate, source_message_ids=source_ids)
            dedup_keys = candidate_dedup_keys(candidate)
            key = dedup_keys[0]
            exact_matches = list(
                (
                    await self.session.execute(
                        select(ReplyPolicyCandidate).where(
                            ReplyPolicyCandidate.platform_user_id == self.platform_user_id,
                            ReplyPolicyCandidate.dedup_key.in_(dedup_keys),
                        )
                    )
                ).scalars()
            )
            existing = next(
                (row for row in exact_matches if row.dedup_key == key),
                None,
            )
            if existing is None:
                existing = next(iter(exact_matches), None)
            if existing is None:
                legacy_rows = (
                    await self.session.execute(
                        select(ReplyPolicyCandidate)
                        .where(
                            ReplyPolicyCandidate.platform_user_id == self.platform_user_id,
                            ReplyPolicyCandidate.candidate_type == candidate.candidate_type,
                            func.lower(ReplyPolicyCandidate.intent) == candidate.intent.strip().casefold(),
                        )
                        .order_by(desc(ReplyPolicyCandidate.id))
                        .limit(200)
                    )
                ).scalars()
                existing = next(
                    (row for row in legacy_rows if _stored_candidate_dedup_key(row) == key),
                    None,
                )
            if existing:
                merged_source_ids = list(
                    dict.fromkeys(
                        [
                            *(
                                value
                                for value in existing.source_message_ids_json
                                if isinstance(value, int)
                            ),
                            *candidate.source_message_ids,
                        ]
                    )
                )[:200]
                existing.source_message_ids_json = merged_source_ids
                existing.support_count = len(merged_source_ids)
                existing.confidence = 0.9 if existing.support_count >= 3 else 0.7
                existing.dedup_key = key
                self._audit(
                    "candidate_deduplicated",
                    candidate=existing,
                    details={
                        "support_count": existing.support_count,
                        "evidence_count": len(merged_source_ids),
                    },
                )
                continue
            conflicts = (
                await self.session.execute(
                    select(func.count()).select_from(ReplyPolicyCandidate).where(
                        ReplyPolicyCandidate.platform_user_id == self.platform_user_id,
                        ReplyPolicyCandidate.intent == candidate.intent,
                        ReplyPolicyCandidate.dedup_key != key,
                        ReplyPolicyCandidate.status.notin_(("rejected", "one_time_exception")),
                    )
                )
            ).scalar_one()
            high_risk = bool(
                re.search(r"价格|库存|优惠|补偿|联系方式", candidate.proposed_rule + candidate.response_guideline)
            )
            row = ReplyPolicyCandidate(
                platform_user_id=self.platform_user_id,
                candidate_type=candidate.candidate_type,
                intent=candidate.intent,
                trigger_conditions_json=candidate.trigger_conditions,
                scope_json=candidate.scope,
                proposed_rule=candidate.proposed_rule,
                response_guideline=candidate.response_guideline,
                prohibited_behavior_json=list(candidate.prohibited_behavior),
                required_tools_json=list(candidate.required_tools),
                manual_review_conditions_json=list(candidate.manual_review_conditions),
                source_message_ids_json=list(candidate.source_message_ids),
                support_count=len(candidate.source_message_ids),
                conflict_count=int(conflicts),
                confidence=0.9 if len(candidate.source_message_ids) >= 3 else 0.7,
                risk_level="high" if high_risk else "normal",
                status="pending",
                dedup_key=key,
                extraction_model=extractor.model_name,
                extraction_model_version=extractor.model_version,
            )
            self.session.add(row)
            self._audit("candidate_generated", candidate=row, details={"support_count": len(candidate.source_message_ids), "risk_level": row.risk_level})
            if conflicts:
                self._audit("candidate_conflict_detected", candidate=row, details={"conflict_count": int(conflicts)})
            created.append(row)
        await self.session.flush()
        return created

    async def approve(
        self,
        *,
        candidate_id: int,
        actor_user_id: int,
        instructions: str | None = None,
        scope: dict[str, Any] | None = None,
        priority: int = 100,
        merge_policy_key: str | None = None,
    ) -> ReviewedReplyPolicy:
        candidate = await self._candidate(candidate_id)
        if candidate.status not in {"pending", "edited"}:
            raise ReplyPolicyError("POLICY_CANDIDATE_NOT_REVIEWABLE")
        policy_key = merge_policy_key or f"candidate-{candidate.id}"
        latest = (
            await self.session.execute(
                select(func.max(ReviewedReplyPolicy.version)).where(
                    ReviewedReplyPolicy.platform_user_id == self.platform_user_id,
                    ReviewedReplyPolicy.policy_key == policy_key,
                )
            )
        ).scalar_one_or_none() or 0
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        resolved_scope = dict(scope if scope is not None else candidate.scope_json or {})
        if not resolved_scope.get("intent"):
            inferred_intent = infer_policy_intent(
                " ".join(
                    (
                        str(candidate.intent or ""),
                        str(candidate.proposed_rule or ""),
                        str(candidate.response_guideline or ""),
                    )
                )
            )
            if inferred_intent != "general":
                resolved_scope["intent"] = inferred_intent
        policy = ReviewedReplyPolicy(
            platform_user_id=self.platform_user_id,
            policy_key=policy_key,
            version=int(latest) + 1,
            status="published",
            priority=max(0, min(int(priority), 1000)),
            scope_json=resolved_scope,
            conditions_json=candidate.trigger_conditions_json,
            instructions=(instructions or candidate.response_guideline).strip()[:4000],
            safety_constraints_json=[
                *candidate.prohibited_behavior_json,
                *candidate.manual_review_conditions_json,
                "不得绕过价格、库存、成本、隐私和发送安全规则",
            ],
            effective_from=now,
            source_candidate_id=candidate.id,
            reviewed_by=actor_user_id,
            reviewed_at=now,
        )
        self.session.add(policy)
        candidate.status = "merged" if merge_policy_key else "approved"
        candidate.reviewed_by = actor_user_id
        candidate.reviewed_at = now
        candidate.merged_into_policy_key = merge_policy_key
        await self.session.flush()
        self._audit("candidate_approved", candidate=candidate, policy=policy, actor_user_id=actor_user_id)
        self._audit("policy_published", candidate=candidate, policy=policy, actor_user_id=actor_user_id, details={"version": policy.version})
        return policy

    async def reject(self, *, candidate_id: int, actor_user_id: int, note: str, one_time: bool = False) -> None:
        candidate = await self._candidate(candidate_id)
        if candidate.status not in {"pending", "edited"}:
            raise ReplyPolicyError("POLICY_CANDIDATE_NOT_REVIEWABLE")
        candidate.status = "one_time_exception" if one_time else "rejected"
        candidate.reviewed_by = actor_user_id
        candidate.reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        candidate.review_note = note[:500]
        self._audit("candidate_rejected", candidate=candidate, actor_user_id=actor_user_id, details={"disposition": candidate.status})

    async def disable_policy(self, *, policy_id: int, actor_user_id: int) -> ReviewedReplyPolicy:
        current = (
            await self.session.execute(
                select(ReviewedReplyPolicy).where(
                    ReviewedReplyPolicy.id == policy_id,
                    ReviewedReplyPolicy.platform_user_id == self.platform_user_id,
                )
            )
        ).scalar_one_or_none()
        if current is None:
            raise ReplyPolicyError("POLICY_NOT_FOUND")
        latest = (
            await self.session.execute(
                select(func.max(ReviewedReplyPolicy.version)).where(
                    ReviewedReplyPolicy.platform_user_id == self.platform_user_id,
                    ReviewedReplyPolicy.policy_key == current.policy_key,
                )
            )
        ).scalar_one()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        disabled = ReviewedReplyPolicy(
            platform_user_id=self.platform_user_id,
            policy_key=current.policy_key,
            version=int(latest) + 1,
            status="disabled",
            priority=current.priority,
            scope_json=current.scope_json,
            conditions_json=current.conditions_json,
            instructions=current.instructions,
            safety_constraints_json=current.safety_constraints_json,
            effective_from=now,
            source_candidate_id=current.source_candidate_id,
            reviewed_by=actor_user_id,
            reviewed_at=now,
        )
        self.session.add(disabled)
        current.effective_until = now
        await self.session.flush()
        self._audit("policy_disabled", policy=disabled, actor_user_id=actor_user_id, details={"version": disabled.version})
        return disabled

    async def revise_policy(
        self,
        *,
        policy_id: int,
        actor_user_id: int,
        instructions: str,
        scope: dict[str, Any] | None = None,
        priority: int | None = None,
    ) -> ReviewedReplyPolicy:
        current = (
            await self.session.execute(
                select(ReviewedReplyPolicy).where(
                    ReviewedReplyPolicy.id == policy_id,
                    ReviewedReplyPolicy.platform_user_id == self.platform_user_id,
                )
            )
        ).scalar_one_or_none()
        if current is None:
            raise ReplyPolicyError("POLICY_NOT_FOUND")
        if current.status != "published" or current.effective_until is not None:
            raise ReplyPolicyError("POLICY_VERSION_NOT_CURRENT")
        latest = (
            await self.session.execute(
                select(func.max(ReviewedReplyPolicy.version)).where(
                    ReviewedReplyPolicy.platform_user_id == self.platform_user_id,
                    ReviewedReplyPolicy.policy_key == current.policy_key,
                )
            )
        ).scalar_one()
        if int(latest or 0) != current.version:
            raise ReplyPolicyError("POLICY_VERSION_NOT_CURRENT")
        normalized = str(instructions or "").strip()
        if not normalized:
            raise ReplyPolicyError("POLICY_INSTRUCTIONS_REQUIRED")
        resolved_scope = dict(current.scope_json if scope is None else scope)
        if not resolved_scope.get("intent"):
            inferred_intent = infer_policy_intent(normalized)
            if inferred_intent != "general":
                resolved_scope["intent"] = inferred_intent
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        revised = ReviewedReplyPolicy(
            platform_user_id=self.platform_user_id,
            policy_key=current.policy_key,
            version=current.version + 1,
            status="published",
            priority=current.priority if priority is None else max(0, min(int(priority), 1000)),
            scope_json=resolved_scope,
            conditions_json=current.conditions_json,
            instructions=normalized[:4000],
            safety_constraints_json=current.safety_constraints_json,
            effective_from=now,
            source_candidate_id=current.source_candidate_id,
            reviewed_by=actor_user_id,
            reviewed_at=now,
        )
        current.effective_until = now
        self.session.add(revised)
        await self.session.flush()
        self._audit(
            "policy_revised",
            policy=revised,
            actor_user_id=actor_user_id,
            details={"previous_policy_id": current.id, "version": revised.version},
        )
        return revised

    def _audit(
        self,
        event_type: str,
        *,
        candidate: ReplyPolicyCandidate | None = None,
        policy: ReviewedReplyPolicy | None = None,
        actor_user_id: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.session.add(
            ReplyPolicyAuditEvent(
                event_id=uuid.uuid4().hex,
                platform_user_id=self.platform_user_id,
                event_type=event_type,
                candidate_id=candidate.id if candidate else None,
                policy_id=policy.id if policy else None,
                actor_user_id=actor_user_id,
                safe_details_json=details or {},
            )
        )

    async def _candidate(self, candidate_id: int) -> ReplyPolicyCandidate:
        row = (
            await self.session.execute(
                select(ReplyPolicyCandidate).where(
                    ReplyPolicyCandidate.id == candidate_id,
                    ReplyPolicyCandidate.platform_user_id == self.platform_user_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ReplyPolicyError("POLICY_CANDIDATE_NOT_FOUND")
        return row


def infer_policy_intent(message: str) -> str:
    text = str(message or "")
    for intent, pattern in (
        ("price", r"价格|多少钱|优惠|便宜|降价|议价|还价|砍价"),
        ("inventory", r"库存|现货|还有吗"),
        ("shipping", r"发货|快递|多久到|包邮"),
        ("after_sales", r"售后|退货|退款|质量"),
    ):
        if re.search(pattern, text):
            return intent
    return "general"


async def select_runtime_policies(
    session: AsyncSession,
    *,
    platform_user_id: int,
    account_id: str,
    intent: str,
    product_id: str | None,
    category_id: str | None = None,
    trigger_mode: str,
    limit: int = 8,
) -> list[ReviewedReplyPolicy]:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = list(
        (
            await session.execute(
                select(ReviewedReplyPolicy)
                .where(
                    ReviewedReplyPolicy.platform_user_id == platform_user_id,
                    ReviewedReplyPolicy.status == "published",
                )
                .order_by(ReviewedReplyPolicy.priority, desc(ReviewedReplyPolicy.version))
                .limit(100)
            )
        ).scalars().all()
    )
    selected: list[ReviewedReplyPolicy] = []
    seen_keys: set[str] = set()
    for row in rows:
        effective_from = row.effective_from.replace(tzinfo=None) if row.effective_from else None
        effective_until = row.effective_until.replace(tzinfo=None) if row.effective_until else None
        if effective_from and effective_from > now:
            continue
        if effective_until and effective_until <= now:
            continue
        if row.policy_key in seen_keys:
            continue
        scope = row.scope_json or {}
        conditions = row.conditions_json or {}
        if scope.get("account_id") not in (None, "", account_id):
            continue
        if scope.get("product_id") not in (None, "", product_id):
            continue
        if scope.get("category_id") not in (None, "", category_id):
            continue
        if scope.get("intent") not in (None, "", intent):
            continue
        if conditions.get("trigger_mode") not in (None, "", trigger_mode):
            continue
        selected.append(row)
        seen_keys.add(row.policy_key)
        if len(selected) >= limit:
            break
    return selected


async def persist_policy_selections(
    session: AsyncSession,
    *,
    platform_user_id: int,
    agent_run_id: int,
    policies: list[ReviewedReplyPolicy],
    intent: str,
) -> None:
    for policy in policies:
        session.add(
            AgentRunPolicySelection(
                platform_user_id=platform_user_id,
                agent_run_id=agent_run_id,
                policy_id=policy.id,
                policy_key=policy.policy_key,
                policy_version=policy.version,
                selection_reason_json={"intent": intent, "scope": policy.scope_json},
            )
        )

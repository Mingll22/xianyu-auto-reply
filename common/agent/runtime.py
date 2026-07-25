from __future__ import annotations
import asyncio, hashlib, json, re, time, uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from common.db.redis_client import get_redis_client
from common.models import AgentConversation, AgentConversationMessage, AgentExecutionEvent, AgentReplyDraft, AgentRun, AgentToolCall, AgentUnansweredReview, AgentUserSettings, CanonicalConversation, PricingQuoteDecision, AgentToolDefinition, AgentToolGroup, AgentProductSource
from common.models.xy_catalog_item import XYCatalogItem
from common.services.agent_global_service import AgentProviderCallRecorder, utc_now
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver, ResolvedAgentConfig
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService, normalize_product_intelligence_error_code, product_intelligence_error_summary
from common.agent.output_policy import FINAL_REPLY_CONTRACT_VERSION, ChatReplyValidationError, CheckResult, ValidationReport, build_catalog_reply_contract, catalog_list_request_detected, compile_correction_prompt, evaluate_final_chat_reply, final_reply_instruction, grounded_comparison_fallback, grounded_product_list_fallback, linked_item_fact_fallback, price_confirmation_fallback, public_sales_policy_fallback, unmatched_product_identifier_fallback, validate_final_chat_reply
from common.agent.prompts import PLATFORM_PROMPT_VERSION, safe_prompt_composition_projection
from common.agent.pricing import PriceIntentDetector, PricingError, PricingPolicyEngine, QuoteBoundOutputValidator, extract_price_amounts, public_quote_reply, requested_quantity
from common.agent.product_tools import ProductToolContext, ProductToolRegistry, assert_safe_product_payload, safe_historical_debug_message_content, safe_historical_product_projection
from common.agent.context_builder import CanonicalHistoryWindow, ContextBuilder, ContextHistoryMessage, load_canonical_history, merge_context_history
from common.agent.policies import (
    ReplyGroupError,
    SAFETY_REGISTRY_VERSION,
    default_safety_policy_rules,
    normalize_reply_group,
    safety_policy_hash,
    safety_rule_codes_for_validation_code,
)
from common.models.agent_policy import AgentReplyGroup
from common.services.agent_execution_events import ExecutionEventWriter
from common.services.product_source_router import ProductSourceRouter, ProductSourceError
from common.services.agent_provider_client import AgentProviderClient
from common.services.agent_tool_groups import resolve_managed_tool_names
from common.services.openapi_runtime import dispatch as dispatch_openapi_tool, provider_schema as openapi_provider_schema
from common.services.reply_policy_mining import (
    infer_policy_intent,
    persist_policy_selections,
    select_runtime_policies,
)


@dataclass
class AgentRunResult:
    run_id: int|None; status: str; reply_text: str|None=None; provider_call_count:int=0; tool_call_count:int=0; prompt_tokens:int=0; completion_tokens:int=0; total_tokens:int=0; error_code:str|None=None; history_message_count:int=0; allowed_tool_count:int=0; elapsed_ms:int=0; item_attached:bool=False; cached_prompt_tokens:int=0


def _policy_safety_constraints(value: object) -> list[str]:
    """Normalize legacy JSON-string policy rows without splitting characters."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            value = [value]
    if not isinstance(value, list):
        return []
    normalized = [str(item).strip() for item in value if str(item).strip()]
    # A former serializer converted a JSON string with ``list(value)`` and
    # persisted one Chinese character per array element. Reassemble that
    # legacy shape so the Debug trace shows the actual policy sentence.
    if len(normalized) >= 4 and sum(len(item) == 1 for item in normalized) / len(normalized) >= 0.8:
        normalized = ["".join(normalized)]
    return [item[:1000] for item in normalized][:50]

def conversation_key(cookie_id: str, chat_id: str, item_id: str|None) -> str: return f"{cookie_id}:{chat_id}:{item_id or ''}"

def _stable_tool_name(registry: ProductToolRegistry, provider_name: object) -> str:
    value = registry.stable_name_from_provider(provider_name)
    return value if value in {definition.name for definition in registry.definitions()} or not str(value).startswith("openapi_") else str(value).replace("openapi_", "openapi.", 1)
def idempotency_key(cookie_id: str, chat_id: str, item_id: str|None, source_message_id: str) -> str: return f"agent:{conversation_key(cookie_id, chat_id, item_id)}:{source_message_id}"

def stable_source_message_id(*, cookie_id: str, chat_id: str, item_id: str | None, sender_id: str, message_time: str | None, content: str) -> str:
    """没有平台消息 ID 时的稳定兜底键，绝不使用当前时间制造重复 Run。"""
    raw = "\x1f".join((cookie_id, chat_id, item_id or "", sender_id, message_time or "", content.strip()))
    return f"fallback:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:48]}"


def required_product_tool_for_message(
    content: str,
    *,
    search_grounding: str | None = None,
) -> str | None:
    """Return the fresh evidence source required by an explicit catalog ask."""
    text = str(content or "").strip().casefold()
    if not text:
        return None
    if any(word in text for word in ("多少钱", "最低多少", "最低价", "成本价", "报价", "优惠", "砍价")):
        return None
    if any(word in text for word in ("详情", "详细信息", "规格参数")):
        return "product.get_product_detail"
    if ("分类" in text or "品类" in text) and any(
        word in text for word in ("哪些", "什么", "列出", "查询", "看看")
    ):
        return "product.list_categories"
    if any(word in text for word in (
        "有哪些", "有库存", "现货", "在售", "推荐", "比较", "对比",
        "搜索", "查找", "商品库里有", "商品库中有", "有没有", "有吗",
    )) or catalog_list_request_detected(text):
        return "product.search_products"
    # A buyer commonly supplies a model/specification as a separate message,
    # for example ``Head Boom`` followed by ``98s`` or ``Clash`` followed by
    # ``V3``.  Historical search results cannot prove that refinement, so this
    # short alphanumeric turn must obtain fresh catalog evidence.
    if search_grounding and len(text) <= 40:
        current_tokens = {
            token for token in re.findall(r"[a-z0-9]+", text) if len(token) >= 2
        }
        grounding_tokens = {
            token
            for token in re.findall(r"[a-z0-9]+", search_grounding.casefold())
            if len(token) >= 2
        }
        if current_tokens and grounding_tokens - current_tokens:
            return "product.search_products"
    return None


_GENERIC_CATALOG_TERM_RE = re.compile(
    r"网球拍|网球排|球拍|球排|拍子|系列|商品|产品|款式|款|型号|现货|库存"
)


def search_grounding_from_user_history(
    current_user_message: str,
    confirmed_user_messages: list[str] | tuple[str, ...],
    linked_item: dict[str, Any] | None = None,
) -> str:
    """Use the current and one preceding distinct buyer turn as search facts.

    This supports short follow-ups such as ``Head Boom`` -> ``98s`` without
    promoting an assistant answer or an old unrelated catalog topic into a
    trusted search argument. Re-run copies of the same buyer text collapse to
    one logical turn.
    """
    selected: list[str] = []
    seen: set[str] = set()
    for raw in reversed([*confirmed_user_messages, current_user_message]):
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        key = text.casefold()
        if not text or key in seen:
            continue
        selected.append(text)
        seen.add(key)
        if len(selected) == 2:
            break
    return linked_item_search_grounding("\n".join(reversed(selected)), linked_item)


def sanitize_product_search_query(query: object, grounding: str) -> str:
    """Drop unprovided catalog filler while preserving buyer identity terms."""
    if not isinstance(query, str):
        return ""
    grounded = str(grounding or "").casefold()

    def replace(match: re.Match[str]) -> str:
        return match.group(0) if match.group(0).casefold() in grounded else " "

    return re.sub(r"\s+", " ", _GENERIC_CATALOG_TERM_RE.sub(replace, query)).strip()


def search_query_is_grounded(query: object, current_user_message: str) -> bool:
    """Allow bounded catalog aliases while rejecting invented brands/models."""
    query = sanitize_product_search_query(query, current_user_message)
    if not query:
        return False
    message = str(current_user_message or "").casefold()
    normalized_query = query.casefold()
    latin_or_number_tokens = [
        token for token in re.findall(r"[a-z0-9]+", normalized_query) if len(token) >= 2
    ]
    grounded_latin_or_number_tokens = {
        token for token in re.findall(r"[a-z0-9]+", message) if len(token) >= 2
    }
    if any(token not in grounded_latin_or_number_tokens for token in latin_or_number_tokens):
        return False
    chinese_tokens = re.findall(r"[\u4e00-\u9fff]{2,}", normalized_query)
    meaningful_chinese = [
        part
        for token in chinese_tokens
        for part in _GENERIC_CATALOG_TERM_RE.split(token)
        if len(part) >= 2
    ]
    if any(token not in message for token in meaningful_chinese):
        return False
    if not latin_or_number_tokens and not meaningful_chinese:
        return any(cue in message for cue in ("拍", "商品", "产品", "现货", "库存"))
    if not latin_or_number_tokens and not chinese_tokens:
        return False
    return True


def search_query_covers_current_identifiers(query: object, current_user_message: str) -> bool:
    """Require the query to retain exact model tokens from the current turn."""
    if not isinstance(query, str):
        return False
    query_tokens = {
        token for token in re.findall(r"[a-z0-9]+", query.casefold()) if len(token) >= 2
    }
    current_tokens = {
        token
        for token in re.findall(r"[a-z0-9]+", str(current_user_message or "").casefold())
        if len(token) >= 2
    }
    return current_tokens.issubset(query_tokens)


def complete_product_search_query(query: object, current_user_message: str) -> str:
    """Append only exact buyer-supplied identifiers omitted by the Provider."""
    if not isinstance(query, str):
        return ""
    completed = query.strip()
    present = {
        token for token in re.findall(r"[a-z0-9]+", completed.casefold()) if len(token) >= 2
    }
    for token in re.findall(r"[A-Za-z0-9]+", str(current_user_message or "")):
        normalized = token.casefold()
        if len(normalized) < 2 or normalized in present:
            continue
        completed = f"{completed} {token}".strip()
        present.add(normalized)
    return completed


def deterministic_refinement_search_query(
    current_user_message: str,
    confirmed_user_messages: list[str] | tuple[str, ...],
) -> str:
    """Build a bounded query from the two adjacent buyer turns only."""
    grounding = search_grounding_from_user_history(
        current_user_message,
        confirmed_user_messages,
        None,
    )
    ordered_tokens: list[str] = []
    seen: set[str] = set()
    for token in re.findall(r"[A-Za-z0-9]+", grounding):
        normalized = token.casefold()
        if len(normalized) < 2 or normalized in seen:
            continue
        seen.add(normalized)
        ordered_tokens.append(token)
    return " ".join(ordered_tokens)[:200]


def linked_item_search_grounding(message: str, linked_item: dict[str, Any] | None) -> str:
    """Add only the selected item's safe public identity to search grounding."""
    if not linked_item:
        return message
    return "\n".join(filter(None, (
        message,
        str(linked_item.get("title") or "").strip(),
        str(linked_item.get("item_id") or "").strip(),
    )))


def answer_needs_human_review(status: str, final_reply: str | None) -> bool:
    """Deterministically route failures and honest deferrals to human learning."""
    if status not in {"generated", "draft_pending"}:
        return True
    text = str(final_reply or "")
    return any(
        phrase in text
        for phrase in (
            "还拿不准",
            "还看不到",
            "还没定",
            "这里还没有",
            "没找到",
            "没找到对应",
            "没找到能直接对上",
        )
    )


def unanswered_failure_stage(status: str, error_code: str | None) -> str:
    code = str(error_code or "")
    if status == "validation_failed" or "validation" in code:
        return "reply_validation"
    if status == "tool_failed" or code.startswith(("product_", "tool_", "source_")):
        return "tool_grounding"
    if status == "provider_failed" or code.startswith("provider_"):
        return "provider"
    return "answer_deferred"

class AgentConversationLock:
    def __init__(self, cookie_id:str, chat_id:str, item_id:str|None): self.key=f"agent:conversation-lock:{cookie_id}:{chat_id}:{item_id or ''}"; self.token=str(uuid.uuid4()); self.locked=False
    async def acquire(self) -> bool:
        client=await get_redis_client(); self.locked=bool(await client.set(self.key,self.token,nx=True,ex=120)); return self.locked
    async def acquire_wait(self, timeout_seconds: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        while True:
            if await self.acquire():
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.25)
    async def release(self):
        if not self.locked:return
        client=await get_redis_client(); await client.eval("if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end",1,self.key,self.token); self.locked=False

class AgentRuntime:
    def __init__(self, session: AsyncSession, product_service: ProductIntelligenceService|None=None, tool_registry: ProductToolRegistry | None = None):
        self.session=session
        self._product_service_explicit = product_service is not None
        # Retain a local default for direct tool-unit tests. Real runtime calls
        # replace it below with the resolved user's database configuration.
        self.product_service=product_service or ProductIntelligenceService()
        self.tool_registry = tool_registry or ProductToolRegistry.default()
        self.provider_client = AgentProviderClient()
        self.pricing_engine = PricingPolicyEngine(session)

    def _configure_product_service(self, config: ResolvedAgentConfig) -> None:
        if not self._product_service_explicit:
            # Explicitly supplying an empty key prevents a process environment
            # value from becoming this platform user's product configuration.
            self.product_service = ProductIntelligenceService(
                base_url=config.product_intelligence_base_url, api_key="",
                timeout_seconds=config.product_timeout_seconds,
                retry_policy=config.product_retry_policy,
                max_grounded_products=config.max_grounded_products,
            )
    async def _conversation(self,cookie_id,chat_id,buyer_id,item_id,source_canonical_conversation_id=None):
        key=conversation_key(cookie_id,chat_id,item_id); result=await self.session.execute(select(AgentConversation).where(AgentConversation.conversation_key==key)); conv=result.scalar_one_or_none()
        if not conv:
            conv=AgentConversation(conversation_key=key,cookie_id=cookie_id,chat_id=chat_id,buyer_id=buyer_id,item_id=item_id or "",source_canonical_conversation_id=source_canonical_conversation_id); self.session.add(conv); await self.session.flush()
        elif source_canonical_conversation_id is not None:
            if conv.source_canonical_conversation_id not in (None, source_canonical_conversation_id):
                raise ValueError("debug_source_conversation_conflict")
            conv.source_canonical_conversation_id = source_canonical_conversation_id
        return conv

    async def record_incoming_message(self, *, platform_user_id: int | None = None, cookie_id: str, chat_id: str, buyer_id: str | None, item_id: str | None, source_message_id: str, content: str, sent_at: datetime | None = None) -> AgentConversation:
        """保存真实买家消息，manual 模式只保存而不启动 Provider。"""
        conv = await self._conversation(cookie_id, chat_id, buyer_id, item_id)
        exists = (await self.session.execute(select(AgentConversationMessage.id).where(
            AgentConversationMessage.conversation_id == conv.id,
            AgentConversationMessage.source_message_id == source_message_id,
        ))).scalar_one_or_none()
        if exists is None:
            self.session.add(AgentConversationMessage(
                conversation_id=conv.id, source_message_id=source_message_id, role="user",
                content=content[:2000], message_type="text", sent_at=sent_at,
            ))
            observed_at = sent_at or utc_now()
            previous_at = conv.last_message_at
            if previous_at is not None and previous_at.tzinfo is None:
                previous_at = previous_at.replace(tzinfo=timezone.utc)
            if previous_at is None or previous_at < observed_at:
                conv.last_message_at = observed_at
            await self.session.flush()
        if platform_user_id is not None and source_message_id and not source_message_id.startswith("fallback:"):
            from common.services.conversation_sync import record_remote_incoming_observation
            await record_remote_incoming_observation(
                self.session,
                platform_user_id=platform_user_id,
                account_id=cookie_id,
                platform_conversation_id=chat_id,
                platform_message_id=source_message_id,
                sender_platform_id=buyer_id,
                content=content[:2000],
                observed_at=sent_at,
            )
        return conv

    async def _absorb_pending_user_messages(
        self,
        conversation_id: int,
        run_id: int,
        *,
        after_message_id: int,
        eligible_source_message_ids: set[str] | None,
        run_started_at: datetime,
    ) -> list[AgentConversationMessage]:
        """Claim committed buyer messages that arrived while this conversation was running."""
        # Lightweight unit-test sessions intentionally provide only the SQL
        # result order needed by their scenario.  Claiming is a transactional
        # production concern and therefore runs only on a real AsyncSession.
        if not isinstance(self.session, AsyncSession):
            return []
        filters = [
                AgentConversationMessage.conversation_id == conversation_id,
                AgentConversationMessage.role == "user",
                AgentConversationMessage.agent_run_id.is_(None),
                AgentConversationMessage.message_type != "debug_session_title",
                AgentConversationMessage.id > after_message_id,
        ]
        if eligible_source_message_ids is not None:
            filters.append(or_(
                AgentConversationMessage.source_message_id.in_(eligible_source_message_ids),
                AgentConversationMessage.created_at >= run_started_at,
            ))
        rows = list((await self.session.execute(
            select(AgentConversationMessage).where(*filters).order_by(
                AgentConversationMessage.sent_at.asc(),
                AgentConversationMessage.created_at.asc(),
                AgentConversationMessage.id.asc(),
            ).limit(20)
        )).scalars().all())
        for row in rows:
            row.agent_run_id = run_id
        if rows:
            await self.session.flush()
        return rows
    @staticmethod
    def _safe_product_matches(rows: list[Any]) -> list[dict[str, Any]]:
        """Runtime/Debug 共享 Registry 的安全商品 DTO 投影。"""
        safe = []
        for row in rows[:8]:
            item = {
                "product_id": row.product_id, "title": row.title, "brand": row.brand,
                "model_or_sku": row.model_or_sku, "category_path": row.category_path,
                "availability_state": row.availability_state,
                "image_available": row.image_available,
                "updated_at": row.updated_at,
            }
            safe.append(item)
        assert_safe_product_payload(safe)
        return safe
    @classmethod
    def _safe_grounding_summary(cls, summary: Any) -> dict[str, Any] | None:
        if not isinstance(summary, dict):
            return None
        safe: dict[str, Any] = {}
        if "result_count" in summary:
            try:
                safe["result_count"] = int(summary.get("result_count") or 0)
            except (TypeError, ValueError):
                safe["result_count"] = 0
        query = summary.get("query")
        if isinstance(query, str) and query.strip():
            safe["query"] = query[:100]
        matches = summary.get("products", summary.get("top_matches"))
        if isinstance(matches, list):
            safe["products"] = [
                safe_historical_product_projection(row, include_specification=True, include_description=True)
                for row in matches[:8] if isinstance(row, dict)
            ]
        categories = summary.get("categories")
        if isinstance(categories, list):
            safe["categories"] = [
                {
                    key: row.get(key)
                    for key in ("category_id", "category_name", "parent_id", "path", "child_count")
                    if row.get(key) is not None
                }
                for row in categories[:50]
                if isinstance(row, dict)
            ]
        if summary.get("quote_id"):
            return {key: summary.get(key) for key in ("quote_id", "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code") if summary.get(key) is not None}
        assert_safe_product_payload(safe)
        return safe or None

    @staticmethod
    def _safe_provider_tool_calls(calls: object, registry: ProductToolRegistry) -> list[dict[str, Any]]:
        """Return observable tool decisions without preserving Provider raw IO."""
        safe: list[dict[str, Any]] = []
        for call in calls if isinstance(calls, list) else []:
            function = call.get("function") if isinstance(call, dict) else None
            raw_name = (function or {}).get("name", "")
            name = _stable_tool_name(registry, raw_name)
            raw_arguments = (function or {}).get("arguments", "{}")
            try:
                arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
            except (TypeError, ValueError):
                arguments = {}
            allowed = {"query", "brand", "category_id", "include_children", "limit", "cursor", "product_id", "max_depth", "quantity", "negotiation_stage"}
            safe.append({"name": name, "arguments": {key: value for key, value in arguments.items() if key in allowed and isinstance(value, (str, int, float, bool))} if isinstance(arguments, dict) else {}})
        return safe

    @staticmethod
    def _safe_history_projection(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
        return [
            {
                "role": str(row.get("role") or "user"),
                "content": safe_historical_debug_message_content(
                    str(row.get("role") or "user"),
                    str(row.get("content") or ""),
                )[:1000],
            }
            for row in messages if row.get("role") in {"user", "assistant", "tool"}
        ][-12:]

    @staticmethod
    def _safe_assistant_observation(value: object) -> str:
        text = safe_historical_debug_message_content("assistant", str(value or ""))[:4000]
        folded = text.casefold()
        protected = (
            "reasoning_content", "authorization", "api_key", "cookie", "raw_response", "raw_json",
            "cost_price", "costprice", "reference_price", "recprice", "preprice", "批发价", "成本价", "毛利",
            "dsml", "tool_calls", "pricing_propose_quote",
        )
        if any(marker in folded for marker in protected):
            return "[候选回复包含受保护内部内容，正文未保存]"
        return text

    @staticmethod
    def _safe_business_prompt_observation(value: object) -> str:
        """Keep auditable business guidance while masking protected field names."""
        text = str(value or "")[:4000]
        protected = (
            r"reasoning_content", r"authorization", r"api[_ -]?key", r"cookie",
            r"raw[_ -]?(?:response|json)", r"cost[_ -]?price", r"reference[_ -]?price",
            r"recprice", r"preprice", r"成本价", r"批发价", r"毛利",
        )
        for pattern in protected:
            text = re.sub(pattern, "[受保护字段]", text, flags=re.IGNORECASE)
        return text

    @staticmethod
    def _linked_item_snapshot(row: XYCatalogItem | None) -> dict[str, Any] | None:
        if row is None:
            return None
        metadata = row.metadata_json if isinstance(row.metadata_json, dict) else {}
        image = next((metadata.get(key) for key in ("main_image", "image_url", "pic_url", "image") if isinstance(metadata.get(key), str) and metadata.get(key).strip()), None)
        category = str(metadata.get("category") or "").strip()[:200]
        # Some historical rows stored an opaque numeric category key in this
        # display field.  It remains internal metadata and must not be shown to
        # operators as if it were a meaningful category name.
        if category.isdigit():
            category = ""
        snapshot = {
            "catalog_id": row.id,
            "item_id": row.item_id,
            "title": str(row.title or "").strip()[:255],
            "status": str(metadata.get("status") or metadata.get("item_status") or "cataloged")[:32],
            "image_url": image[:1000] if isinstance(image, str) else None,
            "category": category or None,
            "linked_product_id": str(metadata.get("product_id") or "").strip()[:80] or None,
            "detail_path": f"/items?keyword={row.item_id}",
        }
        digest_source = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        snapshot["snapshot_hash"] = hashlib.sha256(digest_source.encode("utf-8")).hexdigest()
        return snapshot

    async def _owned_linked_item(self, platform_user_id: int, item_id: str | None) -> dict[str, Any] | None:
        value = str(item_id or "").strip()
        if not value:
            return None
        row = (await self.session.execute(select(XYCatalogItem).where(
            XYCatalogItem.owner_id == platform_user_id,
            XYCatalogItem.item_id == value,
        ).order_by(XYCatalogItem.updated_at.desc(), XYCatalogItem.id.desc()).limit(1))).scalar_one_or_none()
        return self._linked_item_snapshot(row)

    def _validation_checks(
        self,
        *,
        code: str | None,
        evidence: str | None,
        grounded_product_ids: set[str],
        price_intent: bool,
        quote_present: bool,
    ) -> list[dict[str, Any]]:
        rules = [
            ("grounded_product_claims", "候选回复商品事实", sorted(grounded_product_ids), True),
            ("quote_bound_prices", "公开报价", ["quote_present"] if quote_present else [], price_intent),
            ("private_pricing_redaction", "内部价格字段", [], True),
            ("internal_instruction_redaction", "内部指令与认证信息", [], True),
            ("policy_grounded_service_claims", "售后、发货、包邮和退货声明", [], True),
            ("plain_text_reply", "回复纯文本格式", [], True),
            ("markdown_forbidden", "Markdown 与结构化格式", [], True),
            ("reply_segment_count", "回复组片段数", [], True),
            ("reply_segment_length", "回复组片段长度", [], True),
            ("reply_total_length", "回复总长度", [], True),
            ("single_clarifying_question", "澄清问题数量", [], True),
            ("bounded_auto_correction", "自动修正次数", [], True),
            ("conservative_ungrounded_reply", "缺少依据时的回复", sorted(grounded_product_ids), True),
            ("technical_identity_forbidden", "技术与调试身份", [], True),
        ]
        registry = {rule["code"]: rule for rule in getattr(self, "_current_safety_rules", default_safety_policy_rules())}
        failed_rule_codes = set(safety_rule_codes_for_validation_code(code, evidence=evidence))
        output: list[dict[str, Any]] = []
        for rule_code, check_object, grounded, applicable in rules:
            definition = registry[rule_code]
            applicable = bool(
                (applicable or rule_code in failed_rule_codes)
                and (definition["hard_rule"] or definition.get("enabled"))
            )
            failed = bool(applicable and rule_code in failed_rule_codes)
            output.append({
                "name": definition["name"],
                "code": rule_code,
                "severity": definition["severity"],
                "status": "FAIL" if failed else "PASS" if applicable else "SKIPPED",
                "check_object": check_object,
                "safe_evidence_summary": grounded,
                "failure_fragment": evidence if failed else None,
                "error_code": code if failed else None,
                "allow_correction": failed and not definition["hard_rule"],
                "safety_policy_version": getattr(self, "_current_safety_policy_version", 0),
            })
        return output

    def _validation_check_results(self, results: tuple[CheckResult, ...]) -> list[dict[str, Any]]:
        """Project typed checker results into the persisted safe event contract."""
        registry = {rule["code"]: rule for rule in getattr(self, "_current_safety_rules", default_safety_policy_rules())}
        projected: list[dict[str, Any]] = []
        for result in results:
            definition = registry.get(result.rule_code, {})
            payload = result.to_dict()
            payload.update({
                "code": result.rule_code,
                "name": definition.get("name", result.rule_code),
                "severity": "error" if definition.get("hard_rule") else definition.get("severity", "error"),
                "failure_fragment": result.safe_failure_fragments[0] if result.safe_failure_fragments else None,
                "safe_evidence_summary": list(result.missing_fragments) or ([result.actual_summary] if result.actual_summary else []),
                "allow_correction": result.blocking,
                "safety_policy_version": getattr(self, "_current_safety_policy_version", 0),
            })
            projected.append(payload)
        return projected

    @staticmethod
    def _grounding_context_instruction(summaries: list[dict[str, Any]]) -> str | None:
        """将已持久化的白名单商品依据带入续轮，不透传上游原始响应。"""
        products: list[dict[str, Any]] = []
        known_ids: set[str] = set()
        for summary in summaries:
            for match in summary.get("products", []):
                if not isinstance(match, dict):
                    continue
                product_id = str(match.get("product_id") or "").strip()
                if not product_id or product_id in known_ids:
                    continue
                known_ids.add(product_id)
                products.append({
                    key: match.get(key) for key in (
                        "product_id", "title", "brand", "model_or_sku", "category_path",
                        "availability_state",
                        "image_available", "updated_at",
                    )
                })
                if len(products) >= 20:
                    break
            if len(products) >= 20:
                break
        categories: list[dict[str, Any]] = []
        known_categories: set[str] = set()
        for summary in summaries:
            for category in summary.get("categories", []):
                if not isinstance(category, dict):
                    continue
                category_id = str(category.get("category_id") or "").strip()
                if not category_id or category_id in known_categories:
                    continue
                known_categories.add(category_id)
                categories.append({
                    key: category.get(key)
                    for key in ("category_id", "category_name", "parent_id", "path", "child_count")
                    if category.get(key) is not None
                })
                if len(categories) >= 50:
                    break
            if len(categories) >= 50:
                break
        if not products and not categories:
            return None
        context = {"products": products, "categories": categories}
        return (
            "以下是当前会话中已验证的商品依据（安全摘要），仅用于本轮事实核验和工具参数选择："
            + json.dumps(context, ensure_ascii=False, separators=(",", ":"))
            + "。列出、搜索、推荐、筛选或确认当前商品时仍须在当前轮调用搜索工具。"
            + "如需调用 get_product_detail，product_id 必须逐字使用上述 products 中的 product_id；标题、型号或猜测文本都不是有效 product_id。"
        )
    async def _conversation_grounding(self, conversation_id: int, *, limit: int = 12) -> tuple[list[dict[str, Any]], set[str]]:
        rows = (await self.session.execute(
            select(AgentToolCall)
            .join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id)
            .where(
                AgentRun.conversation_id == conversation_id,
                AgentToolCall.success.is_(True),
                AgentToolCall.tool_name.in_(("product.list_categories", "product.search_products", "product.get_product_detail", "list_categories", "list_product_categories", "search_products", "search_products_by_category", "get_product_detail")),
            )
            .order_by(AgentToolCall.id.desc())
            .limit(limit)
        )).scalars().all()
        summaries: list[dict[str, Any]] = []
        known_product_ids: set[str] = set()
        for row in reversed(rows):
            summary = self._safe_grounding_summary(row.result_summary_json)
            if not summary:
                continue
            for match in summary.get("products", []):
                product_id = str(match.get("product_id") or "").strip()
                if product_id:
                    known_product_ids.add(product_id)
            summaries.append(summary)
        return summaries, known_product_ids

    def _tool_context(self, run: AgentRun, *, product_configured: bool = True) -> ProductToolContext:
        return ProductToolContext(
            product_service=self.product_service,
            product_configured=getattr(self, "_current_product_configured", product_configured),
            known_product_ids=getattr(self, "_current_known_product_ids", set()),
            timeout_seconds=getattr(self, "_current_product_timeout_seconds", 8),
            pricing_engine=self.pricing_engine,
            platform_user_id=getattr(self, "_current_platform_user_id", None),
            conversation_id=getattr(self, "_current_conversation_id", None),
            debug_session_id=getattr(self, "_current_debug_session_id", None),
            run_id=run.id,
            field_contracts=getattr(self, "_current_product_field_contracts", None),
        )

    async def _dispatch_tool(self, run: AgentRun, name: str, args: dict, allowed: set[str]):
        timer = time.perf_counter()
        if name.startswith("openapi.") and name in allowed:
            row = (await self.session.execute(select(AgentToolDefinition).where(AgentToolDefinition.stable_tool_name == name, AgentToolDefinition.enabled.is_(True)))).scalar_one_or_none()
            if row is not None:
                group = (await self.session.execute(select(AgentToolGroup).where(AgentToolGroup.id == row.group_id, AgentToolGroup.active.is_(True), AgentToolGroup.enabled.is_(True)))).scalar_one_or_none()
                source = (await self.session.execute(select(AgentProductSource).where(AgentProductSource.id == (group.provider_source_id if group else 0), AgentProductSource.platform_user_id == getattr(self, "_current_platform_user_id", 0), AgentProductSource.enabled.is_(True)))).scalar_one_or_none()
                if source is not None:
                    return await dispatch_openapi_tool(row, source, args), round((time.perf_counter() - timer) * 1000)
        outcome = await self.tool_registry.dispatch(
            name, args, allowed_tools=allowed, context=self._tool_context(run),
        )
        return outcome, round((time.perf_counter() - timer) * 1000)

    async def _persist_tool_outcome(self, run: AgentRun, sequence: int, name: str, outcome, latency_ms: int) -> None:
        self.session.add(AgentToolCall(
            agent_run_id=run.id, sequence_no=sequence, tool_name=name,
            arguments_json=outcome.arguments_summary, result_summary_json=outcome.result_summary,
            success=outcome.success, error_code=outcome.error_code, latency_ms=latency_ms,
        ))
        await self.session.flush()

    async def _tool(self, run:AgentRun, sequence:int,name:str,args:dict,allowed:set[str], *, product_configured: bool = True):
        del product_configured
        writer = getattr(self, "_event_writer", None)
        span_id = f"run-{run.id}:tool_execution:{sequence}:1"
        if writer:
            await writer.emit("tool_started", phase="tool", status="running", summary={"tool_name": name, "arguments": args, "attempt": 1, "operation_index": sequence, "span_id": span_id, "timeout_seconds": getattr(self, "_current_product_timeout_seconds", 8), "source_id": getattr(self, "_current_product_source_id", None), "source_version": getattr(self, "_current_product_source_version", None), "source_hash": getattr(self, "_current_product_source_hash", None)})
            if name == "pricing.propose_quote":
                await writer.emit("quote_started", phase="pricing", status="running", summary={"tool_name": name})
        outcome, latency_ms = await self._dispatch_tool(run, name, args, allowed)
        self._last_tool_result_summary = outcome.result_summary
        await self._persist_tool_outcome(run, sequence, name, outcome, latency_ms)
        if writer:
            await writer.emit("tool_completed" if outcome.success else "tool_failed", phase="tool", status="success" if outcome.success else "failed", summary={"tool_name": name, "arguments": outcome.arguments_summary, "result_count": outcome.result_summary.get("result_count", 0), "products": outcome.result_summary.get("products", []), "grounded_product_ids": [str(row.get("product_id")) for row in outcome.result_summary.get("products", []) if isinstance(row, dict) and row.get("product_id")], "attempt": 1, "operation_index": sequence, "span_id": span_id, "timeout_seconds": getattr(self, "_current_product_timeout_seconds", 8), "source_id": getattr(self, "_current_product_source_id", None), "source_version": getattr(self, "_current_product_source_version", None), "source_hash": getattr(self, "_current_product_source_hash", None)}, latency_ms=latency_ms, error_code=outcome.error_code)
            if name == "pricing.propose_quote":
                await writer.emit("quote_completed", phase="pricing", status="success" if outcome.success else "failed", summary=outcome.result_summary, latency_ms=latency_ms, error_code=outcome.error_code)
        return outcome.payload, outcome.success, outcome.error_code
    async def _call_provider(self,config: ResolvedAgentConfig,credential,messages, *, tools_enabled: bool = True, allowed_tools: set[str] | None = None):
        field_contracts = {}
        if tools_enabled and allowed_tools and hasattr(self.product_service, "field_contract"):
            for name in allowed_tools:
                if str(name).startswith("product."):
                    field_contracts[name] = await self.product_service.field_contract(name)
        self._current_product_field_contracts = field_contracts
        tools = self.tool_registry.provider_schemas(
            allowed_tools or set(),
            field_contracts=field_contracts,
        ) if tools_enabled else []
        if tools_enabled and allowed_tools:
            dynamic = (await self.session.execute(select(AgentToolDefinition).join(AgentToolGroup, AgentToolGroup.id == AgentToolDefinition.group_id).where(AgentToolDefinition.stable_tool_name.in_(allowed_tools), AgentToolDefinition.tool_kind == "openapi_http_get_v1", AgentToolDefinition.enabled.is_(True), AgentToolGroup.platform_user_id == config.platform_user_id, AgentToolGroup.active.is_(True), AgentToolGroup.enabled.is_(True)))).scalars()
            tools.extend(openapi_provider_schema(row) for row in dynamic)
        result = await self.provider_client.chat_completion(
            base_url=config.base_url, api_key=credential.api_key,
            timeout_seconds=config.request_timeout_seconds, model=config.model,
            messages=messages, temperature=config.temperature, max_tokens=config.max_tokens,
            tools=tools,
        )
        return result.message, result.usage, result.http_status, result.error_code, result.started_at, result.latency_ms

    @staticmethod
    def _provider_error_retryable(error: str | None) -> bool:
        return (error or "").casefold() in {"provider_timeout", "provider_network_failed", "provider_rate_limited", "provider_request_failed", "provider_upstream_5xx"}
    @staticmethod
    def _usage_breakdown(usage: dict[str, Any]) -> tuple[int, int, int, int, int]:
        prompt = max(0, int(usage.get("prompt_tokens") or 0))
        completion = max(0, int(usage.get("completion_tokens") or 0))
        details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
        cached = max(0, int(usage.get("prompt_cache_hit_tokens") or details.get("cached_tokens") or 0))
        cache_miss = max(0, int(usage.get("prompt_cache_miss_tokens") or max(0, prompt - cached)))
        total = max(0, int(usage.get("total_tokens") or prompt + completion))
        return prompt, completion, cached, cache_miss, total
    @staticmethod
    def _validate_reply(content:Any, *, confirmed_user_messages: list[str] | None = None, tool_summaries: list[dict[str, Any]] | None = None)->str|None:
        try:
            return validate_final_chat_reply(content, confirmed_user_messages=confirmed_user_messages or [], tool_summaries=tool_summaries or [])
        except ChatReplyValidationError:
            return None

    async def _finalize_interrupted_run(
        self,
        run_id: int,
        *,
        error_code: str,
        server_received_at: datetime,
        processing_started_at: datetime,
        debug_session_id: str | None,
    ) -> None:
        """Fail-close a persisted Run when its request task is interrupted.

        Debug accepts and commits the Run before the external Provider call so
        a reload can observe it.  Cancellation therefore needs its own durable
        terminal transition; releasing only the conversation lock leaves a
        permanently misleading ``running`` row.
        """
        rollback = getattr(self.session, "rollback", None)
        if callable(rollback):
            await rollback()
        persisted = await self.session.get(AgentRun, run_id)
        if persisted is None or persisted.status != "running":
            return
        completed_at = utc_now()
        persisted.status = "provider_failed"
        persisted.error_code = error_code
        persisted.error_message_summary = "Agent 请求在终态写入前中断。"
        persisted.finished_at = completed_at
        persisted.completed_at = completed_at
        persisted.processing_duration_ms = max(
            0, round((completed_at - processing_started_at).total_seconds() * 1000)
        )
        persisted.total_duration_ms = max(
            0, round((completed_at - server_received_at).total_seconds() * 1000)
        )
        writer = ExecutionEventWriter(
            self.session,
            platform_user_id=int(persisted.platform_user_id or 0),
            run_id=persisted.id,
            debug_session_id=debug_session_id,
            config_snapshot_hash=persisted.resolved_config_hash,
            context_hash=persisted.context_hash,
        )
        writer.sequence = int((await self.session.execute(
            select(func.max(AgentExecutionEvent.sequence)).where(
                AgentExecutionEvent.run_id == persisted.id
            )
        )).scalar_one_or_none() or 0)
        await writer.emit(
            "run_failed",
            status="failed",
            summary={"error": error_code, "retryable": True},
            error_code=error_code,
        )
        await self.session.commit()

    async def generate(self, *, platform_user_id:int|None=None, cookie_id:str, chat_id:str, buyer_id:str|None, item_id:str|None, source_message_id:str, content:str, force:bool=False, debug:bool=False, resolved_config: ResolvedAgentConfig|None=None, client_submitted_at:datetime|None=None, server_received_at:datetime|None=None, source_canonical_conversation_id:int|None=None, pending_source_message_ids:set[str]|None=None)->AgentRunResult:
        overall_timer=time.perf_counter()
        server_received_at = server_received_at or utc_now()
        run: AgentRun | None = None
        processing_started_at: datetime | None = None
        try:
            config = resolved_config or await AgentUserConfigResolver(self.session).resolve(
                platform_user_id, request_source="debug" if debug else "runtime", xy_account_id=cookie_id,
            )
        except AgentConfigResolutionError as exc:
            return AgentRunResult(None,"provider_failed",error_code=exc.code, elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        if platform_user_id is not None and config.platform_user_id != platform_user_id:
            return AgentRunResult(None,"provider_failed",error_code="agent_config_owner_mismatch", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        # Debug is an explicitly invoked, isolated inspection workflow.  It
        # must not require enabling the message-triggered Agent globally (and
        # never creates a draft), while every non-debug runtime invocation
        # remains fail-closed when the Agent is disabled.
        if not config.enabled and not debug:
            return AgentRunResult(None,"disabled",error_code="agent_disabled", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        credential = config.credential
        if credential is None:return AgentRunResult(None,"provider_failed",error_code="agent_no_active_credential", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        # Every enabled owner-scoped source participates in one Router view.
        # ``active_product_source_id`` is retained only as a legacy ordering
        # hint, never as an authorization or availability gate.
        has_source_field = hasattr(config, "active_product_source_id")
        router = ProductSourceRouter(self.session, config.platform_user_id)
        lock=AgentConversationLock(cookie_id,chat_id,item_id)
        try:
            wait_seconds = min(max(float(config.request_timeout_seconds) + 5.0, 10.0), 75.0)
            acquire_wait = getattr(lock, "acquire_wait", None)
            acquired = await acquire_wait(wait_seconds) if callable(acquire_wait) else await lock.acquire()
            if not acquired: return AgentRunResult(None,"pending",error_code="AGENT_CONVERSATION_BUSY", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        except Exception: return AgentRunResult(None,"pending",error_code="AGENT_LOCK_UNAVAILABLE", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        try:
            conv=await self._conversation(cookie_id,chat_id,buyer_id,item_id,source_canonical_conversation_id); conv.platform_user_id = config.platform_user_id; key=idempotency_key(cookie_id,chat_id,item_id,source_message_id)
            existing=(await self.session.execute(select(AgentRun).where(AgentRun.idempotency_key==key))).scalar_one_or_none()
            if existing and not force:return AgentRunResult(existing.id,existing.status,existing.final_reply,existing.provider_call_count,existing.tool_call_count,existing.prompt_tokens,existing.completion_tokens,existing.total_tokens,existing.error_code, elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
            absorbed_message = None
            if isinstance(self.session, AsyncSession):
                absorbed_message = (await self.session.execute(select(AgentConversationMessage).where(
                    AgentConversationMessage.conversation_id == conv.id,
                    AgentConversationMessage.source_message_id == source_message_id,
                    AgentConversationMessage.agent_run_id.is_not(None),
                ))).scalar_one_or_none()
            if absorbed_message is not None and not force:
                absorbed_run = await self.session.get(AgentRun, absorbed_message.agent_run_id) if hasattr(self.session, "get") else None
                if absorbed_run is not None:
                    return AgentRunResult(absorbed_run.id,absorbed_run.status,absorbed_run.final_reply,absorbed_run.provider_call_count,absorbed_run.tool_call_count,absorbed_run.prompt_tokens,absorbed_run.completion_tokens,absorbed_run.total_tokens,absorbed_run.error_code, elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
            processing_started_at = utc_now()
            run=AgentRun(conversation_id=conv.id,source_message_id=source_message_id,idempotency_key=key if not force else key+":"+uuid.uuid4().hex,status="running",run_source="debug_console" if debug else "message",model=config.model,platform_user_id=config.platform_user_id,agent_settings_id=config.settings_id,settings_version=config.settings_version,credential_id=config.credential_id,credential_version=credential.credential_version,effective_prompt_hash=config.effective_prompt_hash,resolved_config_hash=config.resolved_config_hash,started_at=processing_started_at,client_submitted_at=client_submitted_at,server_received_at=server_received_at,processing_started_at=processing_started_at,client_to_server_latency_ms=max(0, round((server_received_at-client_submitted_at).total_seconds()*1000)) if client_submitted_at else None,queue_duration_ms=max(0, round((processing_started_at-server_received_at).total_seconds()*1000))); self.session.add(run); await self.session.flush()
            source_snapshot = await router.snapshot() if hasattr(self.session, "get") else None
            if source_snapshot is not None:
                self.product_service = router
                async def resolve_protected_price(*, source, product_id):
                    del source
                    return await router.protected_price(product_id)
                self.pricing_engine.price_resolver = resolve_protected_price
            # Lightweight unit-test sessions intentionally implement only the
            # SQL methods needed by the legacy runtime.  Real AsyncSession has
            # ``get`` and therefore executes the owner-scoped snapshot path.
            linked_item = await self._owned_linked_item(config.platform_user_id, item_id) if hasattr(self.session, "get") else None
            self._current_product_source_id = source_snapshot.source_id if source_snapshot else None
            self._current_product_source_version = source_snapshot.version if source_snapshot else None
            self._current_product_source_hash = source_snapshot.config_hash if source_snapshot else None
            settings_row = await self.session.get(AgentUserSettings, config.settings_id) if hasattr(self.session, "get") else None
            safety_rules = [dict(rule) for rule in getattr(config, "safety_rules", ())]
            if not safety_rules:  # compatibility for narrow legacy test doubles only
                safety_rules = default_safety_policy_rules()
                safety_digest = safety_policy_hash(safety_rules)
            else:
                safety_digest = config.safety_policy_hash
            self._current_safety_rules = safety_rules
            self._current_safety_policy_version = int(getattr(config, "safety_policy_version", 0))
            correction_rule = next(rule for rule in safety_rules if rule["code"] == "bounded_auto_correction")
            max_corrections = int(correction_rule["value"]) if correction_rule.get("enabled") else 0
            run.sales_strategy_version = int(getattr(config, "sales_policy_version", 0))
            run.safety_policy_version = self._current_safety_policy_version
            run.safety_policy_hash = safety_digest
            public_sales = dict(getattr(config, "public_sales_policy", {}) or {})
            public_safety = {"version": self._current_safety_policy_version, "registry_version": SAFETY_REGISTRY_VERSION, "enabled_rule_codes": [rule["code"] for rule in safety_rules if rule.get("enabled")]}
            business_prompt = str(getattr(settings_row, "business_prompt", "") or "")[:4000]
            business_prompt_observation = self._safe_business_prompt_observation(business_prompt)
            prompt_version = int(getattr(settings_row, "prompt_version", 0) or 0)
            prompt_composition = safe_prompt_composition_projection(
                business_prompt_observation,
                safety_rules,
                public_sales,
                business_version=prompt_version,
                safety_version=self._current_safety_policy_version,
                safety_hash=safety_digest,
                sales_version=int(getattr(config, "sales_policy_version", 0)),
                sales_hash=str(getattr(config, "sales_policy_hash", "")),
            )
            self._event_writer = ExecutionEventWriter(self.session, platform_user_id=config.platform_user_id, run_id=run.id, debug_session_id=chat_id if debug else None, config_snapshot_hash=config.resolved_config_hash, context_hash=None)
            request_span_id = f"run-{run.id}:request:1:1"
            environment_span_id = f"run-{run.id}:environment_load:1:1"
            context_span_id = f"run-{run.id}:context_build:1:1"
            message_row=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id,AgentConversationMessage.source_message_id==source_message_id))).scalar_one_or_none()
            if message_row is None:
                message_row = AgentConversationMessage(conversation_id=conv.id,source_message_id=source_message_id,role="user",content=content[:2000],message_type="text",agent_run_id=run.id,sent_at=server_received_at,external_message_id=source_message_id); self.session.add(message_row); await self.session.flush()
            elif message_row.agent_run_id is None:
                message_row.agent_run_id=run.id; await self.session.flush()
            pending_batch = await self._absorb_pending_user_messages(
                conv.id,
                run.id,
                after_message_id=message_row.id,
                eligible_source_message_ids=pending_source_message_ids,
                run_started_at=processing_started_at,
            )
            last_claimed_message_id = max(
                [int(message_row.id or 0), *(int(row.id or 0) for row in pending_batch)],
            )
            current_turn_ids = {getattr(message_row, "id", None), *(getattr(row, "id", None) for row in pending_batch)} - {None}
            batch_parts = [str(message_row.content or "").strip(), *(str(row.content or "").strip() for row in pending_batch)]
            content = "\n".join(part for part in batch_parts if part)[:4000]
            await self._event_writer.emit("request_received", status="success", summary={"run_source": run.run_source, "user_message": content, "debug_mode": debug, "linked_item": linked_item, "linked_item_snapshot_hash": linked_item.get("snapshot_hash") if linked_item else None, "session_id": chat_id if debug else None, "request_id": source_message_id, "client_submitted_at": client_submitted_at.isoformat() if client_submitted_at else None, "server_received_at": server_received_at.isoformat(), "processing_started_at": processing_started_at.isoformat(), "client_timestamp_valid": client_submitted_at is not None, "client_to_server_latency_ms": run.client_to_server_latency_ms, "queue_duration_ms": run.queue_duration_ms, "span_id": request_span_id, "operation_kind": "request", "operation_index": 1}, started_at=server_received_at)
            await self._event_writer.emit("user_scope_resolved", status="success", summary={"settings_version": config.settings_version, "credential_version": config.credential_version, "credential_health": "healthy", "debug_mode": debug, "owner_isolation": f"platform_user:{config.platform_user_id}", "span_id": environment_span_id, "parent_span_id": request_span_id, "operation_kind": "environment_load", "operation_index": 1})
            prior=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id,AgentConversationMessage.message_type!="debug_session_title").order_by(AgentConversationMessage.created_at.desc()).limit(12))).scalars().all()
            history_rows = [
                x for x in reversed(prior)
                if getattr(x, "id", None) not in current_turn_ids
            ]
            canonical_history = CanonicalHistoryWindow(None, None, None, (), (), {}, 0, False, ())
            source_conversation = None
            history_account_id = cookie_id
            history_chat_id = chat_id
            source_conversation_id = getattr(conv, "source_canonical_conversation_id", None)
            if debug and source_conversation_id and hasattr(self.session, "get"):
                candidate_source = await self.session.get(
                    CanonicalConversation,
                    source_conversation_id,
                )
                if candidate_source and candidate_source.platform_user_id == config.platform_user_id:
                    source_conversation = candidate_source
                    history_account_id = candidate_source.account_id
                    history_chat_id = candidate_source.platform_conversation_id
            if (not debug or source_conversation is not None) and hasattr(self.session, "get"):
                canonical_history = await load_canonical_history(
                    self.session,
                    platform_user_id=config.platform_user_id,
                    account_id=history_account_id,
                    platform_conversation_id=history_chat_id,
                    current_question=content,
                    max_messages=ContextBuilder.MAX_MESSAGE_WINDOW,
                    token_budget=min(2400, max(600, config.max_tokens)),
                )
            external_history = [
                ContextHistoryMessage(
                    owner_id=config.platform_user_id,
                    role=row.role,
                    content=row.text,
                    sent_at=row.remote_created_at,
                    source="canonical",
                    external_message_id=row.external_message_id,
                    origin=row.origin,
                )
                for row in [*canonical_history.retrieved_messages, *canonical_history.recent_messages]
            ]
            session_history = [
                ContextHistoryMessage(
                    owner_id=config.platform_user_id,
                    role=row.role,
                    content=row.content,
                    sent_at=getattr(row, "sent_at", None) or getattr(row, "created_at", None) or processing_started_at,
                    source="debug_session",
                    external_message_id=getattr(row, "external_message_id", None),
                    reply_group_id=getattr(row, "reply_group_id", None),
                    origin="debug_simulation",
                )
                for row in history_rows
            ] if debug else []
            merged_history = merge_context_history(
                owner_id=config.platform_user_id,
                external_history=external_history,
                session_history=session_history,
                max_messages=ContextBuilder.MAX_MESSAGE_WINDOW,
            )
            messages=[
                {"role":"system","content":config.effective_prompt},
                {"role":"system","content":"【安全策略公开快照】" + json.dumps(public_safety, ensure_ascii=False, separators=(",", ":"))},
            ]
            if linked_item:
                messages.append({
                    "role": "system",
                    "content": (
                        "本轮咨询关联闲鱼商品安全快照："
                        + json.dumps(linked_item, ensure_ascii=False, separators=(",", ":"))
                        + "。其中 item_id 是闲鱼商品标识，不是库存数据源的 Product ID，"
                        "绝不能直接传给 product.get_product_detail。需要库存商品事实时，"
                        "先用安全标题调用 product.search_products，只能使用搜索结果返回的 product_id 查询详情；"
                        "搜索无结果时用卖家口吻直接说这次没找到能对上的；若必须定位具体商品，最多追加一个聚焦品牌、型号、图片或链接的问题。"
                    ),
                })
            if canonical_history.summary_text:
                messages.append({"role": "system", "content": "【历史滚动摘要】" + canonical_history.summary_text})
            messages.extend(
                {
                    "role": row.role,
                    "content": json.dumps(
                        {
                            "role": row.role,
                            "origin": row.origin or row.source,
                            "text": row.content,
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                }
                for row in merged_history.messages
            )
            if canonical_history.high_trust_commitment_message_ids:
                messages.append({
                    "role": "system",
                    "content": (
                        "历史中存在高可信人工承诺。最新明确人工承诺优先于旧自动回复；"
                        "如当前商品工具事实与该承诺冲突，不得复述冲突承诺；只用自然口语说明当前能确认的事实。"
                    ),
                })
            messages.append({"role": "user", "content": content[:2000]})
            history_message_count=len(merged_history.messages); legacy_compat = not has_source_field; product_configured = source_snapshot is not None or (legacy_compat and config.product_intelligence_enabled); allowed=self.tool_registry.authorized_names(config.allowed_tools, product_configured=product_configured)
            if hasattr(self.session, "get"):
                managed_allowed = await resolve_managed_tool_names(self.session, config.platform_user_id)
                if managed_allowed is not None:
                    non_product_tools = {name for name in config.allowed_tools if not str(name).startswith("product.")}
                    allowed = self.tool_registry.authorized_names(managed_allowed | non_product_tools, product_configured=product_configured)
                    allowed.update(name for name in managed_allowed if str(name).startswith("openapi."))
            self._current_product_configured=product_configured; self._current_product_timeout_seconds=(router.source.timeout_seconds if router.source else config.product_timeout_seconds); self._current_platform_user_id=config.platform_user_id; self._current_conversation_id=conv.id; self._current_debug_session_id=chat_id if debug else None; deadline=time.monotonic()+config.request_timeout_seconds
            # The current buyer turn is appended to the Provider message list
            # after history merging, but it is still first-party grounding for
            # names/models the buyer explicitly supplied.  Excluding it made a
            # conservative reply such as “V98 Pro 这次没找到” fail closed on
            # the buyer's own model text.
            confirmed_user_messages = [
                x.content for x in merged_history.messages if x.role == "user"
            ] + [content[:2000]]
            search_grounding = search_grounding_from_user_history(
                content[:2000], confirmed_user_messages, linked_item
            )
            pending_user_messages = [content[:2000]]
            price_intent = PriceIntentDetector.detect(content)
            required_product_tool = required_product_tool_for_message(
                content,
                search_grounding=search_grounding,
            )
            intent_details = {"product_intent": bool(required_product_tool or linked_item), "requested_capability": required_product_tool, "ambiguous_model": bool(re.search(r"(?i)(?:^|\s)(?:v\d+|pro|\d{2,3})(?:\s|$)", content.strip())), "price_intent": bool(price_intent), "quote_required": bool(price_intent), "next_action": required_product_tool or "generate_answer"}
            policy_intent = infer_policy_intent(content)
            selected_policies = await select_runtime_policies(
                self.session,
                platform_user_id=config.platform_user_id,
                account_id=history_account_id,
                intent=policy_intent,
                product_id=item_id,
                trigger_mode=config.trigger_mode,
            ) if hasattr(self.session, "get") else []
            reviewed_price_policy = any(
                str((policy.scope_json or {}).get("intent") or "") == "price"
                for policy in selected_policies
            )
            if selected_policies:
                messages.insert(-1, {
                    "role": "system",
                    "content": "【已审核回复策略】" + json.dumps(
                        [
                            {
                                "policy_id": policy.id,
                                "version": policy.version,
                                "instructions": policy.instructions[:4000],
                                "safety_constraints": _policy_safety_constraints(policy.safety_constraints_json),
                            }
                            for policy in selected_policies
                        ],
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ) + "。实时商品工具事实与硬安全规则优先；冲突时不得照搬旧策略，回复仍必须保持自然卖家口吻。",
                })
                await persist_policy_selections(
                    self.session,
                    platform_user_id=config.platform_user_id,
                    agent_run_id=run.id,
                    policies=selected_policies,
                    intent=policy_intent,
                )
            await self._event_writer.emit("price_intent_detected", phase="pricing", status="success", summary={"validation": "detected" if price_intent else "not_detected", "price_intent": bool(price_intent), "quote_requested": bool(price_intent), "intent_details": intent_details, "span_id": context_span_id, "parent_span_id": request_span_id, "operation_kind": "context_build", "operation_index": 1})
            historical_tool_summaries, known_product_ids = await self._conversation_grounding(conv.id)
            latest_quote_product_id = (await self.session.execute(
                select(PricingQuoteDecision.product_id)
                .where(
                    PricingQuoteDecision.platform_user_id == config.platform_user_id,
                    PricingQuoteDecision.conversation_id == conv.id,
                    PricingQuoteDecision.debug_session_id == (chat_id if debug else None),
                )
                .order_by(PricingQuoteDecision.id.desc())
                .limit(1)
            )).scalar_one_or_none()
            current_tool_summaries: list[dict[str, Any]] = []
            grounded_tool_summaries: list[dict[str, Any]] = list(historical_tool_summaries)
            self._current_known_product_ids = known_product_ids
            context = ContextBuilder.build(config=config, conversation_id=conv.id, account_id=history_account_id if not debug or source_conversation else None, item_id=item_id, debug_session_id=chat_id if debug else None, message_count=history_message_count, grounded_product_ids=known_product_ids, source=source_snapshot, history=canonical_history, selected_policy_ids=tuple(policy.id for policy in selected_policies), selected_policy_versions=tuple(policy.version for policy in selected_policies))
            run.context_hash = context.hash
            run.context_snapshot_json = {
                **context.snapshot(),
                "sales_policy_public": public_sales,
                "sales_strategy_version": run.sales_strategy_version,
                "safety_policy_version": run.safety_policy_version,
                "safety_policy_hash": run.safety_policy_hash,
                "external_history_count": merged_history.external_history_count,
                "session_history_count": merged_history.session_history_count,
                "deduplicated_count": merged_history.deduplicated_count,
                "reply_group_count": merged_history.reply_group_count,
                "history_watermark": merged_history.history_watermark.isoformat() if merged_history.history_watermark else None,
                "truncated": canonical_history.truncated or merged_history.truncated,
                "source_canonical_conversation_id": source_conversation.id if source_conversation else None,
                "source_conversation": ({
                    "buyer_name": source_conversation.counterparty_name,
                    "item_title": source_conversation.item_title,
                    "last_message_preview": source_conversation.last_message_preview,
                    "last_message_at": source_conversation.last_message_at.isoformat() if source_conversation.last_message_at else None,
                } if source_conversation else None),
                "selected_policy_ids": [policy.id for policy in selected_policies],
                "selected_policy_versions": [policy.version for policy in selected_policies],
                "linked_item": linked_item,
                "linked_item_snapshot_hash": linked_item.get("snapshot_hash") if linked_item else None,
            }
            self._event_writer.context_hash = context.hash
            await self._event_writer.emit("configuration_resolved", status="success", summary={"settings_version": config.settings_version, "prompt_version": prompt_version, "credential_version": config.credential_version, "credential_health": "healthy", "allowed_tool_count": len(allowed), "tool_names": sorted(allowed), "source_id": source_snapshot.source_id if source_snapshot else None, "source_version": source_snapshot.version if source_snapshot else None, "source_hash": source_snapshot.config_hash if source_snapshot else None, "business_prompt": business_prompt_observation, "sales_policy_public": public_sales, "selected_reply_policies": [{"policy_id": policy.id, "version": policy.version, "instructions": policy.instructions[:4000], "safety_constraints": _policy_safety_constraints(policy.safety_constraints_json)} for policy in selected_policies], "prompt_composition": prompt_composition, "safety_policy_version": self._current_safety_policy_version, "safety_policy_hash": safety_digest, "sales_policy_version": int(getattr(config, "sales_policy_version", 0)), "sales_policy_hash": str(getattr(config, "sales_policy_hash", "")), "system_prompt_hash": config.effective_prompt_hash, "platform_prompt_version": PLATFORM_PROMPT_VERSION, "provider_name": config.provider, "model": config.model, "temperature": config.temperature, "max_tokens": config.max_tokens, "max_tool_rounds": config.max_tool_rounds, "timeout_seconds": config.request_timeout_seconds, "pricing_status": "enabled" if "pricing.propose_quote" in allowed else "disabled", "span_id": environment_span_id, "parent_span_id": request_span_id, "operation_kind": "environment_load", "operation_index": 1})
            history_messages = [
                {
                    "message_id": x.external_message_id,
                    "role": x.role,
                    "origin": x.origin,
                    "source": x.source,
                    "content": safe_historical_debug_message_content(x.role, x.content)[:1000],
                    "content_hash": hashlib.sha256(x.content.encode("utf-8")).hexdigest(),
                    "content_length": len(x.content),
                    "created_at": x.sent_at.isoformat(),
                }
                for x in merged_history.messages
            ]
            role_counts = {role: sum(1 for row in history_messages if row.get("role") == role) for role in ("user", "assistant", "tool")}
            await self._event_writer.emit("context_built", status="success", summary={"user_message": content[:2000], "message_window_count": context.message_window_count, "history_messages": history_messages, "role_counts": role_counts, "token_budget": context.token_budget, "context_hash": context.hash, "grounded_product_ids": sorted(known_product_ids), "truncated": canonical_history.truncated or merged_history.truncated, "truncation_reason": "history_window_or_token_budget" if canonical_history.truncated or merged_history.truncated else None, "summary_until_message_id": canonical_history.summary_until_message_id, "recent_message_ids": [x.message_id for x in canonical_history.recent_messages], "retrieved_history_message_ids": [x.message_id for x in canonical_history.retrieved_messages], "message_origin_counts": canonical_history.origin_counts, "high_trust_commitment_message_ids": list(canonical_history.high_trust_commitment_message_ids), "external_history_count": merged_history.external_history_count, "session_history_count": merged_history.session_history_count, "deduplicated_count": merged_history.deduplicated_count, "reply_group_count": merged_history.reply_group_count, "source_conversation": run.context_snapshot_json.get("source_conversation"), "linked_item": linked_item, "price_intent": bool(price_intent), "quote_requested": bool(price_intent), "intent_details": intent_details, "span_id": context_span_id, "parent_span_id": request_span_id, "operation_kind": "context_build", "operation_index": 1})
            if debug:
                # Make the accepted Run and its initial audit events visible to
                # a reloaded Debug tab before the external Provider call ends.
                # The request continues to own the remaining deterministic
                # state transitions and commits its terminal result normally.
                commit = getattr(self.session, "commit", None)
                if callable(commit):
                    await commit()
            grounding_context = self._grounding_context_instruction(historical_tool_summaries)
            if grounding_context:
                messages.append({"role": "system", "content": grounding_context})
            messages.append({
                "role": "system",
                "content": (
                    "只回答对话中最后一条 user 消息。历史问题仅用于理解指代和选择已验证商品，"
                    "不得补答、合并或重复之前失败的问题。"
                ),
            })
            max_tool_rounds = config.max_tool_rounds
            final_reply_retry = False
            correction_count = 0
            tool_round_count = 0
            force_final_generation = False
            final_instruction_added = False
            called_tool_names: set[str] = set()
            previous_candidate: str | None = None
            correction_instruction: str | None = None
            last_validation_code: str | None = None
            active_reply_contract_kind = "general"
            active_reply_contract_hash: str | None = None
            active_reply_contract_title_count = 0
            forced_tool_decision = False
            forced_argument_decision = False
            forced_quote_decision = False
            async def absorb_inflight_buyer_turn() -> bool:
                nonlocal content, price_intent, required_product_tool, intent_details, search_grounding
                nonlocal forced_tool_decision, forced_argument_decision, forced_quote_decision
                nonlocal force_final_generation, final_instruction_added
                nonlocal active_reply_contract_kind, active_reply_contract_hash
                nonlocal active_reply_contract_title_count
                nonlocal last_claimed_message_id
                if tool_round_count >= max_tool_rounds or final_reply_retry or force_final_generation:
                    return False
                rows = await self._absorb_pending_user_messages(
                    conv.id,
                    run.id,
                    after_message_id=last_claimed_message_id,
                    eligible_source_message_ids=pending_source_message_ids,
                    run_started_at=processing_started_at,
                )
                if rows:
                    last_claimed_message_id = max(row.id for row in rows)
                extra = "\n".join(str(row.content or "").strip() for row in rows if str(row.content or "").strip())[:2000]
                if not extra:
                    return False
                content = "\n".join(part for part in (content, extra) if part)[:4000]
                messages.append({"role": "user", "content": extra})
                confirmed_user_messages.append(extra)
                pending_user_messages.append(extra)
                search_grounding = search_grounding_from_user_history(
                    content, confirmed_user_messages, linked_item
                )
                price_intent = PriceIntentDetector.detect(content)
                required_product_tool = required_product_tool_for_message(
                    content,
                    search_grounding=search_grounding,
                )
                intent_details = {
                    **intent_details,
                    "requested_capability": required_product_tool,
                    "price_intent": bool(price_intent),
                    "quote_required": bool(price_intent),
                    "next_action": required_product_tool or "generate_answer",
                    "inflight_message_count": len(rows),
                }
                forced_tool_decision = False
                forced_argument_decision = False
                forced_quote_decision = False
                force_final_generation = False
                final_instruction_added = False
                active_reply_contract_kind = "general"
                active_reply_contract_hash = None
                active_reply_contract_title_count = 0
                return True
            # 安全策略最多允许一次禁工具修正；校验不放宽，商品工具也不重跑。
            # Tool rounds, tool-choice corrections, final generation and one
            # output correction are distinct bounded operations. The tool
            # budget is enforced by ``tool_round_count`` below; the outer
            # budget must still leave room for a correction after the final
            # tool round.
            max_runtime_iterations = max_tool_rounds + max_corrections + 6
            for round_no in range(max_runtime_iterations):
                await absorb_inflight_buyer_turn()
                if time.monotonic()>deadline: run.status="provider_failed";run.error_code="provider_timeout";break
                message = {}; usage = {}; http_status = None; error = None; started = utc_now(); latency = 0
                policy_only_question = bool(
                    public_sales_policy_fallback(content, public_sales)
                    and not price_intent
                    and required_product_tool is None
                )
                catalog_contract = build_catalog_reply_contract(
                    content,
                    current_tool_summaries,
                )
                request_tools = (
                    bool(allowed)
                    and tool_round_count < max_tool_rounds
                    and not final_reply_retry
                    and not force_final_generation
                    and not policy_only_question
                    and not (
                        catalog_contract.required
                        and required_product_tool in called_tool_names
                    )
                )
                if not request_tools and not final_reply_retry and not final_instruction_added:
                    reply_instruction = final_reply_instruction(
                        current_tool_summaries,
                        grounded_tool_summaries=grounded_tool_summaries,
                        buyer_message=content,
                    )
                    messages.append({
                        "role": "system",
                        "content": reply_instruction,
                    })
                    final_instruction_added = True
                    active_reply_contract_kind = (
                        "catalog_list" if catalog_contract.required else "general"
                    )
                    active_reply_contract_hash = hashlib.sha256(
                        reply_instruction.encode("utf-8")
                    ).hexdigest()
                    active_reply_contract_title_count = len(
                        catalog_contract.output_titles
                    )
                # Phase is determined before the request.  A failed decision
                # must never be projected as a final generation just because
                # it naturally has no returned tool calls.
                phase = "output_correction" if final_reply_retry else ("decision" if request_tools else "final_generation")
                start_event = "provider_decision_started" if phase == "decision" else "provider_final_started"
                completed_event = "provider_decision_completed" if phase == "decision" else "provider_final_completed"
                failed_event = "provider_decision_failed" if phase == "decision" else "provider_final_failed"
                for provider_attempt in range(1, 3):
                    await self._event_writer.emit(start_event, phase=phase, status="running", summary={"provider_call_index": run.provider_call_count + 1, "operation_index": run.provider_call_count + 1, "attempt": provider_attempt, "provider_name": config.provider, "model": config.model, "request_schema": "openai_chat_with_tools" if request_tools else "openai_chat", "user_message": content[:2000], "search_grounding": search_grounding, "safe_history": self._safe_history_projection(messages), "linked_item": linked_item, "business_prompt": business_prompt_observation, "prompt_composition": prompt_composition, "system_prompt_hash": config.effective_prompt_hash, "platform_prompt_version": PLATFORM_PROMPT_VERSION, "reply_contract_kind": active_reply_contract_kind, "reply_contract_version": FINAL_REPLY_CONTRACT_VERSION, "reply_contract_hash": active_reply_contract_hash, "reply_contract_title_count": active_reply_contract_title_count, "tool_names": sorted(allowed) if request_tools else [], "tool_schema_summary": "受限商品工具 schema" if request_tools else "未启用工具", "temperature": config.temperature, "max_tokens": config.max_tokens, "tool_choice": "auto" if request_tools else "none", "timeout_seconds": config.request_timeout_seconds, "correction_reason": last_validation_code if phase == "output_correction" else None, "correction_instruction": correction_instruction if phase == "output_correction" else None, "previous_candidate": previous_candidate if phase == "output_correction" else None, "parent_span_id": environment_span_id}, started_at=utc_now())
                    provider_attempt_timer = time.monotonic()
                    remaining_seconds = deadline - provider_attempt_timer
                    if remaining_seconds <= 0:
                        message, usage, http_status, error = {}, {}, None, "provider_timeout"
                        started, latency = utc_now(), 0
                    else:
                        try:
                            message,usage,http_status,error,started,latency = await asyncio.wait_for(
                                self._call_provider(config,credential,messages,tools_enabled=request_tools,allowed_tools=allowed),
                                timeout=remaining_seconds,
                            )
                        except TimeoutError:
                            message, usage, http_status, error = {}, {}, None, "provider_timeout"
                            latency = max(0, round((time.monotonic() - provider_attempt_timer) * 1000))
                    prompt_tokens,completion_tokens,cached_prompt_tokens,cache_miss_prompt_tokens,total_tokens=self._usage_breakdown(usage); run.provider_call_count+=1; run.prompt_tokens+=prompt_tokens;run.completion_tokens+=completion_tokens;run.cached_prompt_tokens=(run.cached_prompt_tokens or 0)+cached_prompt_tokens;run.total_tokens+=total_tokens
                    returned_calls = message.get("tool_calls") or []
                    # Output correction is a text-only phase. Providers can
                    # still echo a tool call from the preceding tool-enabled
                    # turn even though no tool schema was supplied. Treat it
                    # as an invalid correction candidate and let the bounded
                    # validator/fallback path resolve it; never execute it or
                    # consume another tool round.
                    calls = [] if phase == "output_correction" else returned_calls
                    if phase == "output_correction" and returned_calls:
                        message["tool_calls"] = []
                    await AgentProviderCallRecorder(self.session).record(config,credential,request_type="debug_agent" if debug else "agent_completion",success=not error,started_at=started,finished_at=utc_now(),agent_run_id=run.id,http_status=http_status,error_code=error,latency_ms=latency,prompt_tokens=prompt_tokens,completion_tokens=completion_tokens,total_tokens=total_tokens,cached_prompt_tokens=cached_prompt_tokens,cache_miss_prompt_tokens=cache_miss_prompt_tokens,tool_call_count=len(calls),phase=phase,attempt=provider_attempt)
                    safe_assistant_content = self._safe_assistant_observation(message.get("content"))
                    safe_tool_calls = self._safe_provider_tool_calls(calls, self.tool_registry)
                    decision_type = "CORRECT_ANSWER" if phase == "output_correction" else "CALL_TOOL" if safe_tool_calls else "ANSWER" if safe_assistant_content else "CONTINUE"
                    await self._event_writer.emit(completed_event if not error else failed_event, phase=phase, status="success" if not error else "failed", summary={"provider_call_index": run.provider_call_count, "operation_index": run.provider_call_count, "attempt": provider_attempt, "provider_name": config.provider, "model": config.model, "request_schema": "openai_chat_with_tools" if request_tools else "openai_chat", "response_schema": "chat_message" if not error else "error", "assistant_content": safe_assistant_content, "corrected_candidate": safe_assistant_content if phase == "output_correction" else None, "previous_candidate": previous_candidate if phase == "output_correction" else None, "correction_reason": last_validation_code if phase == "output_correction" else None, "correction_instruction": correction_instruction if phase == "output_correction" else None, "reply_contract_kind": active_reply_contract_kind, "reply_contract_version": FINAL_REPLY_CONTRACT_VERSION, "reply_contract_hash": active_reply_contract_hash, "reply_contract_title_count": active_reply_contract_title_count, "tool_calls": safe_tool_calls, "decision_type": decision_type, "finish_reason": message.get("finish_reason"), "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "cached_prompt_tokens": cached_prompt_tokens, "total_tokens": total_tokens, "retryable": self._provider_error_retryable(error), "parent_span_id": context_span_id}, started_at=started, latency_ms=latency, error_code=error)
                    if not self._provider_error_retryable(error) or provider_attempt == 2 or time.monotonic() > deadline:
                        break
                if error:
                    deterministic_reply = unmatched_product_identifier_fallback(
                        content,
                        current_tool_summaries,
                    )
                    if deterministic_reply:
                        message = {"content": deterministic_reply, "tool_calls": []}
                        calls = []
                        error = None
                    else:
                        run.status="provider_failed";run.error_code=error;break
                calls=message.get("tool_calls") or []
                called_stable_tools = {
                    _stable_tool_name(self.tool_registry, (call.get("function") or {}).get("name", ""))
                    for call in calls
                    if isinstance(call, dict)
                }
                if not price_intent and "pricing.propose_quote" in called_stable_tools:
                    calls = [
                        call for call in calls
                        if _stable_tool_name(
                            self.tool_registry,
                            ((call.get("function") or {}).get("name", "") if isinstance(call, dict) else ""),
                        ) != "pricing.propose_quote"
                    ]
                    message["tool_calls"] = calls
                    messages.append({
                        "role": "system",
                        "content": (
                            "买家最后一条消息没有询问价格，不得调用报价工具或重复历史报价。"
                            "只回答最后一条消息明确询问的内容。"
                        ),
                    })
                    if not calls:
                        force_final_generation = True
                        continue
                if (
                    calls
                    and required_product_tool in {"product.list_categories", "product.search_products"}
                    and required_product_tool not in called_tool_names
                    and required_product_tool not in called_stable_tools
                    and not forced_tool_decision
                ):
                    forced_tool_decision = True
                    messages.append({
                        "role": "system",
                        "content": (
                            "当前工具选择不能为本轮问题提供所需的新证据。"
                            f"请改为调用 {required_product_tool}；不要复述历史回答，也不要调用其他商品工具。"
                        ),
                    })
                    continue
                ungrounded_search = False
                for call in calls:
                    function = call.get("function") if isinstance(call, dict) else None
                    stable_name = _stable_tool_name(self.tool_registry,
                        (function or {}).get("name", "")
                    )
                    if stable_name != "product.search_products":
                        continue
                    raw_arguments = (function or {}).get("arguments", "")
                    try:
                        parsed_arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
                    except (TypeError, ValueError):
                        parsed_arguments = {}
                    if isinstance(parsed_arguments, dict):
                        sanitized_query = sanitize_product_search_query(
                            parsed_arguments.get("query"), search_grounding
                        )
                        sanitized_query = complete_product_search_query(
                            sanitized_query,
                            content,
                        )
                        if sanitized_query:
                            parsed_arguments["query"] = sanitized_query
                            function["arguments"] = json.dumps(
                                parsed_arguments, ensure_ascii=False, separators=(",", ":")
                            )
                    if (
                        not isinstance(parsed_arguments, dict)
                        or not search_query_is_grounded(
                            parsed_arguments.get("query"),
                            search_grounding,
                        )
                        or not search_query_covers_current_identifiers(
                            parsed_arguments.get("query"),
                            content,
                        )
                    ):
                        ungrounded_search = True
                        break
                if ungrounded_search:
                    if not forced_argument_decision:
                        forced_argument_decision = True
                        messages.append({
                            "role": "system",
                            "content": (
                                "搜索参数包含当前买家消息、紧邻上一条买家商品上下文和关联商品标题都没有提供的品牌、型号或关键词。"
                                "不要使用 assistant 曾经猜测的实体，也不要添加买家未提供的‘网球拍’‘系列’等泛词；"
                                "请保留当前买家消息里的完整型号 token，并只用已确认的核心商品词重新调用 product.search_products。"
                            ),
                        })
                        continue
                    run.status = "tool_failed"
                    run.error_code = "tool_search_argument_grounding_failed"
                    await self._event_writer.emit(
                        "tool_argument_validation_failed",
                        phase="tool_validation",
                        status="failed",
                        summary={
                            "operation_kind": "tool_argument_validation",
                            "tool_name": "product.search_products",
                            "validation": "search_query_not_grounded",
                            "retryable": False,
                        },
                        error_code=run.error_code,
                    )
                    break
                ungrounded_detail = False
                for call in calls:
                    function = call.get("function") if isinstance(call, dict) else None
                    stable_name = _stable_tool_name(self.tool_registry,
                        (function or {}).get("name", "")
                    )
                    if stable_name != "product.get_product_detail":
                        continue
                    raw_arguments = (function or {}).get("arguments", "")
                    try:
                        parsed_arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
                    except (TypeError, ValueError):
                        parsed_arguments = {}
                    product_id = str((parsed_arguments or {}).get("product_id") or "")
                    if product_id not in known_product_ids:
                        ungrounded_detail = True
                        break
                if ungrounded_detail and not forced_argument_decision:
                    forced_argument_decision = True
                    messages.append({
                        "role": "system",
                        "content": (
                            "详情查询参数不是当前会话中商品搜索返回的 Product ID。"
                            "闲鱼 item_id 不能作为库存 Product ID；先按关联商品标题搜索，"
                            "只可查询搜索结果中的 product_id。若搜索无结果，只用卖家口吻说明这次没找到；"
                            "若必须定位具体商品，最多追加一个聚焦品牌、型号、图片或链接的问题。"
                        ),
                    })
                    continue
                if (
                    not calls
                    and request_tools
                    and required_product_tool == "product.search_products"
                    and forced_tool_decision
                    and bool(re.search(r"[A-Za-z0-9]{2,}", content))
                ):
                    deterministic_query = deterministic_refinement_search_query(
                        content,
                        confirmed_user_messages,
                    )
                    if deterministic_query and search_query_covers_current_identifiers(
                        deterministic_query,
                        content,
                    ):
                        calls = [{
                            "id": f"server-search-{run.id}-{round_no}",
                            "function": {
                                "name": "product.search_products",
                                "arguments": json.dumps(
                                    {"query": deterministic_query, "limit": 8},
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                            },
                        }]
                        message["tool_calls"] = calls
                if not calls:
                    if await absorb_inflight_buyer_turn():
                        continue
                    if (
                        request_tools
                        and price_intent
                        and not known_product_ids
                        and "product.search_products" in allowed
                        and "product.search_products" not in called_tool_names
                        and not forced_tool_decision
                    ):
                        forced_tool_decision = True
                        messages.append({
                            "role": "system",
                            "content": (
                                "当前价格问题还没有本轮商品证据。"
                                "请先调用 product.search_products，query 使用买家提供的完整商品名，limit=8；不要直接报价。"
                            ),
                        })
                        continue
                    if request_tools and required_product_tool in allowed and required_product_tool not in called_tool_names and not forced_tool_decision:
                        forced_tool_decision = True
                        messages.append({
                            "role": "system",
                            "content": (
                                "当前问题明确要求新的商品事实，但本轮尚无对应工具证据。"
                                f"请调用 {required_product_tool} 获取当前安全结果后再回答；不要直接复述历史回答。"
                            ),
                        })
                        continue
                    quote_present_before_validation = any(
                        item.get("quote_id")
                        for item in current_tool_summaries
                        if isinstance(item, dict)
                    )
                    quote_target_product_id = (
                        str(latest_quote_product_id)
                        if latest_quote_product_id and str(latest_quote_product_id) in known_product_ids
                        else next(iter(known_product_ids)) if len(known_product_ids) == 1
                        else None
                    )
                    if (
                        request_tools
                        and price_intent
                        and not quote_present_before_validation
                        and "pricing.propose_quote" in allowed
                        and quote_target_product_id
                        and not forced_quote_decision
                    ):
                        forced_quote_decision = True
                        negotiation_stage = (
                            "final" if any(term in content for term in ("成本价", "一分钱", "底价", "最后"))
                            else "counter" if any(term in content for term in ("便宜", "优惠", "还价", "砍价"))
                            else "initial"
                        )
                        amounts = extract_price_amounts(content)
                        buyer_offer_fen = amounts[0] if len(amounts) == 1 else None
                        self._last_tool_result_summary = None
                        quote_result, quote_ok, quote_code = await self._tool(
                            run,
                            run.tool_call_count + 1,
                            "pricing.propose_quote",
                            {
                                "product_id": quote_target_product_id,
                                "buyer_offer_fen": buyer_offer_fen,
                                "quantity": requested_quantity(content),
                                "negotiation_stage": negotiation_stage,
                            },
                            allowed,
                        )
                        run.tool_call_count += 1
                        if not quote_ok:
                            run.status = "tool_failed"
                            run.error_code = quote_code
                            break
                        called_tool_names.add("pricing.propose_quote")
                        quote_summary = self._safe_grounding_summary(getattr(self, "_last_tool_result_summary", None))
                        if quote_summary:
                            current_tool_summaries.append(quote_summary)
                            grounded_tool_summaries.append(quote_summary)
                        messages.append({
                            "role": "system",
                            "content": (
                                "服务端已完成本轮报价校验。只能依据以下公开 Quote DTO 回复，不得推断内部金额、成本或公式："
                                + json.dumps(quote_result, ensure_ascii=False, separators=(",", ":"))
                            ),
                        })
                        tool_round_count += 1
                        continue
                    if request_tools:
                        # An ANSWER returned by a tool-enabled decision request
                        # is already a complete user-visible candidate.  It
                        # proceeds directly to the server-side validator; only
                        # a content-less CONTINUE needs another Provider call.
                        if not message.get("content"):
                            force_final_generation = True
                            continue
                    candidate_answer = str(message.get("content") or "")[:4000]
                    safe_candidate = self._safe_assistant_observation(candidate_answer)
                    validation_attempt = correction_count + 1
                    validation_phase = "output_revalidation" if final_reply_retry else "output_validation"
                    validation_operation = "output_revalidation" if final_reply_retry else "output_validation"
                    quote_present = any(item.get("quote_id") for item in current_tool_summaries if isinstance(item, dict))
                    validation_timer = time.perf_counter()
                    await self._event_writer.emit("output_validation_started", phase=validation_phase, status="running", summary={"attempt": validation_attempt, "operation_index": validation_attempt, "operation_kind": validation_operation, "candidate_answer": safe_candidate, "grounded_product_ids": sorted(known_product_ids), "parent_span_id": environment_span_id}, started_at=utc_now())
                    try:
                        validation_report = evaluate_final_chat_reply(
                            message.get("content"),
                            confirmed_user_messages=confirmed_user_messages,
                            policy_question_messages=pending_user_messages,
                            grounded_context_texts=(
                                [str(linked_item.get("title") or "")]
                                if linked_item
                                else []
                            ),
                            tool_summaries=current_tool_summaries,
                            grounded_tool_summaries=grounded_tool_summaries,
                            price_intent=price_intent,
                            pricing_quote=next((item for item in reversed(current_tool_summaries) if item.get("quote_id")), None),
                            allow_reviewed_price_policy=reviewed_price_policy,
                            public_sales_policy=public_sales,
                            safety_rules=safety_rules,
                        )
                        validation_report.raise_for_blocking()
                        text = validation_report.text
                    except ChatReplyValidationError as exc:
                        correction_catalog_contract = build_catalog_reply_contract(
                            content,
                            current_tool_summaries,
                        )
                        if correction_catalog_contract.required:
                            correction_fact_scope = (
                                "本轮目录回复必须遵守以下精确结构，不得添加其他商品事实：\n"
                                + correction_catalog_contract.prompt_instruction()
                            )
                        else:
                            correction_products = []
                            for summary in current_tool_summaries:
                                products = summary.get("products") if isinstance(summary, dict) else None
                                if not isinstance(products, list):
                                    continue
                                for product in products[:8]:
                                    if not isinstance(product, dict):
                                        continue
                                    correction_products.append({
                                        key: product.get(key)
                                        for key in ("title", "model_or_sku", "availability_state", "specification")
                                        if product.get(key) not in (None, "")
                                    })
                            correction_fact_scope = (
                                "本轮允许逐字复述的公开商品事实仅限："
                                + json.dumps(correction_products, ensure_ascii=False, separators=(",", ":"))
                                + "。列表中没有 specification 就只能说具体规格现在还看不到；"
                                "不得解释 100L、型号或商品名称的含义。"
                                if correction_products
                                else ""
                            )
                        failed_report = ValidationReport(text=safe_candidate, results=exc.results)
                        extra_correction_context = correction_fact_scope
                        if reviewed_price_policy and price_intent:
                            extra_correction_context += (
                                "本轮已命中人工审核的议价策略：直接说明当前价格暂不支持直接降低；"
                                "不得承诺联系卖家，不得引入未经 Quote 批准的金额。"
                            )
                        public_correction = compile_correction_prompt(
                            failed_report,
                            candidate_reply=safe_candidate,
                            safe_context=extra_correction_context,
                        )
                        validation_checks = self._validation_check_results(exc.results)
                        await self._event_writer.emit(
                            "output_validation_failed", phase=validation_phase, status="failed",
                            summary={"validation": "failed", "attempt": validation_attempt, "operation_index": validation_attempt, "operation_kind": validation_operation, "validation_code": exc.code, "validation_codes": sorted({item.error_code for item in exc.results if item.blocking and item.error_code}), "candidate_answer": safe_candidate, "validation_rules": validation_checks, "validation_checks": validation_checks, "failure_fragment": exc.evidence, "failure_evidence": exc.check_object, "allow_correction": correction_count < max_corrections and public_correction is not None, "correction_reason": "multiple_validation_failures" if len(failed_report.blocking_results) > 1 else exc.code, "correction_instruction": public_correction if correction_count < max_corrections else None, "grounded_product_ids": sorted(known_product_ids), "parent_span_id": environment_span_id},
                            latency_ms=round((time.perf_counter() - validation_timer) * 1000),
                            error_code="output_validation_failed",
                        )
                        if correction_count >= max_corrections or public_correction is None:
                            quote_summary = next(
                                (
                                    item
                                    for item in reversed(current_tool_summaries)
                                    if isinstance(item, dict) and item.get("quote_id")
                                ),
                                None,
                            )
                            quote_has_public_amount = bool(
                                quote_summary
                                and quote_summary.get("decision") in {"approved", "counter"}
                                and quote_summary.get("approved_price_fen") is not None
                            )
                            catalog_reply_fallback = (
                                correction_catalog_contract.fallback_text()
                                if correction_catalog_contract.required
                                else None
                            )
                            fallback = (
                                public_quote_reply(content, quote_summary)
                                if price_intent and quote_has_public_amount
                                else price_confirmation_fallback(
                                    content,
                                    public_sales_policy=public_sales,
                                    reviewed_bargain_policy=reviewed_price_policy,
                                )
                                if price_intent
                                else public_sales_policy_fallback(content, public_sales)
                                or unmatched_product_identifier_fallback(
                                    content, current_tool_summaries
                                )
                                or grounded_comparison_fallback(content, current_tool_summaries)
                                or catalog_reply_fallback
                                or linked_item_fact_fallback(linked_item, content)
                                or grounded_product_list_fallback(
                                    content, current_tool_summaries
                                )
                            )
                            if fallback is None:
                                run.status="validation_failed";run.error_code="output_validation_failed";break
                            validation_attempt += 1
                            validation_phase = "output_revalidation"
                            validation_operation = (
                                "price_confirmation_fallback_validation"
                                if price_intent and not quote_has_public_amount
                                else "grounded_fallback_validation"
                            )
                            validation_timer = time.perf_counter()
                            await self._event_writer.emit(
                                "output_validation_started",
                                phase=validation_phase,
                                status="running",
                                summary={
                                    "attempt": validation_attempt,
                                    "operation_index": validation_attempt,
                                    "operation_kind": validation_operation,
                                    "candidate_answer": self._safe_assistant_observation(fallback),
                                    "grounded_product_ids": sorted(known_product_ids),
                                    "parent_span_id": environment_span_id,
                                },
                                started_at=utc_now(),
                            )
                            try:
                                validation_report = evaluate_final_chat_reply(
                                    fallback,
                                    confirmed_user_messages=confirmed_user_messages,
                                    policy_question_messages=pending_user_messages,
                                    grounded_context_texts=(
                                        [str(linked_item.get("title") or "")]
                                        if linked_item
                                        else []
                                    ),
                                    tool_summaries=current_tool_summaries,
                                    grounded_tool_summaries=grounded_tool_summaries,
                                    price_intent=price_intent,
                                    pricing_quote=next((item for item in reversed(current_tool_summaries) if item.get("quote_id")), None),
                                    allow_reviewed_price_policy=reviewed_price_policy,
                                    public_sales_policy=public_sales,
                                    safety_rules=safety_rules,
                                )
                                validation_report.raise_for_blocking()
                                text = validation_report.text
                            except ChatReplyValidationError as fallback_exc:
                                fallback_checks = self._validation_check_results(fallback_exc.results)
                                await self._event_writer.emit(
                                    "output_validation_failed",
                                    phase=validation_phase,
                                    status="failed",
                                    summary={
                                        "validation": "failed",
                                        "attempt": validation_attempt,
                                        "operation_index": validation_attempt,
                                        "operation_kind": validation_operation,
                                        "validation_code": fallback_exc.code,
                                        "candidate_answer": self._safe_assistant_observation(fallback),
                                        "validation_rules": fallback_checks,
                                        "validation_checks": fallback_checks,
                                        "failure_fragment": fallback_exc.evidence,
                                        "failure_evidence": fallback_exc.check_object,
                                        "allow_correction": False,
                                        "grounded_product_ids": sorted(known_product_ids),
                                        "parent_span_id": environment_span_id,
                                    },
                                    latency_ms=round((time.perf_counter() - validation_timer) * 1000),
                                    error_code="output_validation_failed",
                                )
                                run.status="validation_failed";run.error_code="output_validation_failed";break
                        else:
                            correction_count += 1
                            final_reply_retry = True
                            previous_candidate = safe_candidate
                            last_validation_code = exc.code
                            correction_instruction = public_correction
                            messages.append({"role": "system", "content": public_correction})
                            continue
                    try:
                        reply_group = normalize_reply_group(text, source_run_id=run.id, safety_rules=safety_rules)
                        text = reply_group.canonical_text
                    except ReplyGroupError as exc:
                        reply_group_catalog_contract = build_catalog_reply_contract(
                            content,
                            current_tool_summaries,
                        )
                        fallback = (
                            public_quote_reply(
                                content,
                                next(
                                    item for item in reversed(current_tool_summaries)
                                    if isinstance(item, dict)
                                    and item.get("quote_id")
                                    and item.get("decision") in {"approved", "counter"}
                                    and item.get("approved_price_fen") is not None
                                ),
                            )
                            if price_intent and any(
                                isinstance(item, dict)
                                and item.get("quote_id")
                                and item.get("decision") in {"approved", "counter"}
                                and item.get("approved_price_fen") is not None
                                for item in current_tool_summaries
                            )
                            else price_confirmation_fallback(
                                content,
                                public_sales_policy=public_sales,
                                reviewed_bargain_policy=reviewed_price_policy,
                            )
                            if price_intent
                            else public_sales_policy_fallback(content, public_sales)
                            or unmatched_product_identifier_fallback(
                                content, current_tool_summaries
                            )
                            or grounded_comparison_fallback(
                                content, current_tool_summaries
                            )
                            or (
                                reply_group_catalog_contract.fallback_text()
                                if reply_group_catalog_contract.required
                                else None
                            )
                            or linked_item_fact_fallback(linked_item, content)
                            or grounded_product_list_fallback(
                                content, current_tool_summaries
                            )
                        )
                        if fallback is None:
                            run.status="validation_failed";run.error_code="output_validation_failed"
                            await self._event_writer.emit("output_validation_failed", phase=validation_phase, status="failed", summary={"validation":"failed","validation_code":"CHAT_REPLY_GROUP_INVALID","failure_fragment":str(exc),"validation_rules":self._validation_checks(code="CHAT_REPLY_GROUP_INVALID", evidence=str(exc), grounded_product_ids=known_product_ids, price_intent=price_intent, quote_present=quote_present),"safety_policy_version":run.safety_policy_version}, error_code="output_validation_failed")
                            break
                        try:
                            validation_report = evaluate_final_chat_reply(
                                fallback,
                                confirmed_user_messages=confirmed_user_messages,
                                policy_question_messages=pending_user_messages,
                                grounded_context_texts=([str(linked_item.get("title") or "")] if linked_item else []),
                                tool_summaries=current_tool_summaries,
                                grounded_tool_summaries=grounded_tool_summaries,
                                price_intent=price_intent,
                                pricing_quote=None,
                                allow_reviewed_price_policy=reviewed_price_policy,
                                public_sales_policy=public_sales,
                                safety_rules=safety_rules,
                            )
                            validation_report.raise_for_blocking()
                            text = validation_report.text
                            reply_group = normalize_reply_group(text, source_run_id=run.id, safety_rules=safety_rules)
                            text = reply_group.canonical_text
                        except (ChatReplyValidationError, ReplyGroupError):
                            run.status="validation_failed";run.error_code="output_validation_failed"
                            await self._event_writer.emit("output_validation_failed", phase=validation_phase, status="failed", summary={"validation":"failed","validation_code":"CHAT_REPLY_GROUP_INVALID","failure_fragment":str(exc),"validation_rules":self._validation_checks(code="CHAT_REPLY_GROUP_INVALID", evidence=str(exc), grounded_product_ids=known_product_ids, price_intent=price_intent, quote_present=quote_present),"safety_policy_version":run.safety_policy_version}, error_code="output_validation_failed")
                            break
                    quote_summary = next((item for item in reversed(current_tool_summaries) if item.get("quote_id")), None)
                    quote_row = None
                    if quote_summary:
                        quote_row = (await self.session.execute(select(PricingQuoteDecision).where(PricingQuoteDecision.quote_id == quote_summary.get("quote_id"), PricingQuoteDecision.platform_user_id == config.platform_user_id))).scalar_one_or_none()
                        if quote_row:
                            run.pricing_policy_version = quote_row.policy_version
                            run.pricing_source_version = quote_row.product_source_version
                    run.status="generated" if debug else "draft_pending";run.final_reply=text
                    validation_checks = self._validation_check_results(validation_report.results)
                    await self._event_writer.emit("output_validation_completed", phase=validation_phase, status="success", summary={"validation": "passed", "attempt": validation_attempt, "operation_index": validation_attempt, "operation_kind": validation_operation, "candidate_answer": self._safe_assistant_observation(text), "validation_rules": validation_checks, "validation_checks": validation_checks, "grounded_product_ids": sorted(known_product_ids), "parent_span_id": environment_span_id}, latency_ms=round((time.perf_counter() - validation_timer) * 1000))
                    await self._event_writer.emit("output_price_validation", phase="pricing", status="success", summary={"validation": "passed"})
                    ready_at = utc_now()
                    processing_duration_ms = max(0, round((ready_at-processing_started_at).total_seconds()*1000))
                    total_duration_ms = max(0, round((ready_at-server_received_at).total_seconds()*1000))
                    await self._event_writer.emit("final_answer_ready", status="success", summary={"final_answer_length": len(text), "assistant_content": text, "validation": "passed", "client_submitted_at": client_submitted_at.isoformat() if client_submitted_at else None, "server_received_at": server_received_at.isoformat(), "processing_started_at": processing_started_at.isoformat(), "completed_at": ready_at.isoformat(), "client_to_server_latency_ms": run.client_to_server_latency_ms, "queue_duration_ms": run.queue_duration_ms, "processing_duration_ms": processing_duration_ms, "total_duration_ms": total_duration_ms}, completed_at=ready_at, latency_ms=total_duration_ms)
                    if not debug: self.session.add(AgentReplyDraft(agent_run_id=run.id,conversation_id=conv.id,content=text,status="pending",quote_id=quote_row.quote_id if quote_row else None,pricing_policy_version=quote_row.policy_version if quote_row else None,pricing_snapshot_hash=quote_row.policy_snapshot_hash if quote_row else None,price_validation_status="valid" if quote_row else "non_price"))
                    assistant_message = AgentConversationMessage(conversation_id=conv.id,source_message_id=f"assistant:{run.id}",role="assistant",content=text,message_type="text",agent_run_id=run.id,reply_group_id=reply_group.reply_group_id,sent_at=ready_at)
                    self.session.add(assistant_message)
                    await self.session.flush()
                    self.session.add(AgentReplyGroup(reply_group_id=reply_group.reply_group_id,platform_user_id=config.platform_user_id,conversation_id=conv.id,assistant_message_id=assistant_message.id,canonical_text=reply_group.canonical_text,segments_json=list(reply_group.segments),segment_count=reply_group.segment_count,delimiter_version=reply_group.delimiter_version,source_run_id=run.id));break
                # Provider may need one bounded correction to choose the
                # required tool or grounded arguments.  Only executed tool
                # rounds consume the tool budget; decision corrections must
                # not make a later valid call fail as loop exhaustion.
                if tool_round_count >= max_tool_rounds:
                    run.status="tool_failed";run.error_code="tool_loop_limit_reached";break
                messages.append({"role":"assistant","content":message.get("content") or "","tool_calls":calls})
                prepared_calls: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
                for call in calls:
                    function = call.get("function") if isinstance(call, dict) else None
                    name = _stable_tool_name(self.tool_registry, (function or {}).get("name", ""))
                    raw = (function or {}).get("arguments", "")
                    try:
                        args = json.loads(raw) if isinstance(raw, str) else raw
                    except (TypeError, ValueError):
                        args = {}
                    prepared_calls.append((call, name, args if isinstance(args, dict) else {}))
                parallel = len(prepared_calls) > 1 and all(
                    name.startswith("product.") and name in allowed
                    for _, name, _ in prepared_calls
                )
                if parallel:
                    group_index = run.tool_call_count + 1
                    group_span_id = f"run-{run.id}:tool_parallel_group:{group_index}:1"
                    group_started_at = utc_now()
                    group_timer = time.perf_counter()
                    tool_names = [name for _, name, _ in prepared_calls]
                    await self._event_writer.emit(
                        "tool_group_started", phase="tool", status="running",
                        summary={
                            "parallel": True,
                            "parallel_group_id": group_span_id,
                            "parallel_call_count": len(prepared_calls),
                            "tool_names": tool_names,
                            "span_id": group_span_id,
                            "parent_span_id": context_span_id,
                            "parent_operation": "provider_call",
                            "operation_kind": "tool_execution",
                            "operation_index": group_index,
                        },
                        started_at=group_started_at,
                    )
                    dispatched = await asyncio.gather(*(
                        self._dispatch_tool(run, name, args, allowed)
                        for _, name, args in prepared_calls
                    ))
                    child_calls: list[dict[str, Any]] = []
                    failure_codes: list[str] = []
                    for child_index, ((call, name, _), (outcome, latency_ms)) in enumerate(zip(prepared_calls, dispatched), 1):
                        sequence = run.tool_call_count + child_index
                        await self._persist_tool_outcome(run, sequence, name, outcome, latency_ms)
                        child_calls.append({
                            "tool_call_id": str(call.get("id") or f"tool-{sequence}"),
                            "tool_name": name,
                            "arguments": outcome.arguments_summary,
                            "output": outcome.result_summary,
                            "latency_ms": latency_ms,
                            "status": "success" if outcome.success else "failed",
                            "error_code": outcome.error_code,
                            "span_id": f"{group_span_id}:child:{child_index}",
                            "parent_span_id": group_span_id,
                        })
                        messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": json.dumps(outcome.payload, ensure_ascii=False)[:8192]})
                        safe_summary = self._safe_grounding_summary(outcome.result_summary)
                        if outcome.success:
                            called_tool_names.add(name)
                            if isinstance(outcome.payload, dict) and isinstance(outcome.payload.get("items"), list):
                                known_product_ids.update(str(row.get("product_id")) for row in outcome.payload["items"] if isinstance(row, dict) and row.get("product_id"))
                            elif isinstance(outcome.payload, dict) and isinstance(outcome.payload.get("item"), dict) and outcome.payload["item"].get("product_id"):
                                known_product_ids.add(str(outcome.payload["item"]["product_id"]))
                            if safe_summary:
                                current_tool_summaries.append(safe_summary)
                                grounded_tool_summaries.append(safe_summary)
                        else:
                            failure_codes.append(outcome.error_code or "tool_failed")
                    run.tool_call_count += len(prepared_calls)
                    group_latency_ms = round((time.perf_counter() - group_timer) * 1000)
                    success_count = len(prepared_calls) - len(failure_codes)
                    group_status = "success" if not failure_codes else "partial" if success_count else "failed"
                    await self._event_writer.emit(
                        "tool_group_completed" if group_status != "failed" else "tool_group_failed",
                        phase="tool", status=group_status,
                        summary={
                            "parallel": True,
                            "parallel_group_id": group_span_id,
                            "parallel_call_count": len(prepared_calls),
                            "tool_names": tool_names,
                            "child_calls": child_calls,
                            "result_count": sum(int(child.get("output", {}).get("result_count") or 0) for child in child_calls),
                            "span_id": group_span_id,
                            "parent_span_id": context_span_id,
                            "parent_operation": "provider_call",
                            "operation_kind": "tool_execution",
                            "operation_index": group_index,
                        },
                        started_at=group_started_at,
                        latency_ms=group_latency_ms,
                        error_code=failure_codes[0] if failure_codes else None,
                    )
                    if failure_codes:
                        run.status = "tool_failed"
                        run.error_code = failure_codes[0]
                        break
                    tool_round_count += 1
                    if required_product_tool and required_product_tool not in called_tool_names:
                        forced_tool_decision = False
                    continue
                for call in calls:
                    provider_name=(call.get("function") or {}).get("name","")
                    name=_stable_tool_name(self.tool_registry, provider_name)
                    raw=(call.get("function") or {}).get("arguments","")
                    try: args=json.loads(raw) if isinstance(raw,str) else raw
                    except Exception: args={}; result,ok,code,summary=({"error_code":"tool_argument_invalid"},False,"tool_argument_invalid",{"result_count":0,"error_code":"tool_argument_invalid"})
                    else:
                        self._last_tool_result_summary = None
                        result,ok,code=await self._tool(run,run.tool_call_count+1,name,args,allowed)
                        summary = getattr(self, "_last_tool_result_summary", None)
                        if not isinstance(summary, dict):
                            rows = result.get("items") if isinstance(result, dict) else None
                            item = result.get("item") if isinstance(result, dict) else None
                            summary = self._safe_grounding_summary({
                                "result_count": len(rows) if isinstance(rows, list) else 1 if isinstance(item, dict) else 0,
                                "products": rows if isinstance(rows, list) else [item] if isinstance(item, dict) else [],
                            }) or ({"result_count": 0, "error_code": code} if code else {"result_count": 0})
                    run.tool_call_count+=1; messages.append({"role":"tool","tool_call_id":call.get("id",""),"content":json.dumps(result,ensure_ascii=False)[:8192]})
                    if ok:
                        called_tool_names.add(name)
                        safe_summary = self._safe_grounding_summary(summary)
                        if isinstance(result, dict) and isinstance(result.get("items"), list):
                            known_product_ids.update(str(row.get("product_id")) for row in result["items"] if isinstance(row, dict) and row.get("product_id"))
                        elif isinstance(result, dict) and isinstance(result.get("item"), dict):
                            known_product_ids.add(str(result["item"].get("product_id")))
                        if safe_summary:
                            current_tool_summaries.append(safe_summary)
                            grounded_tool_summaries.append(safe_summary)
                    if not ok:
                        run.status="tool_failed";run.error_code=code;break
                if run.status == "tool_failed": break
                tool_round_count += 1
                if required_product_tool and required_product_tool not in called_tool_names:
                    forced_tool_decision = False
            else: run.status="tool_failed";run.error_code="tool_loop_limit_reached"
            if run.status=="running":run.status="tool_failed";run.error_code="tool_loop_limit_reached"
            if isinstance(self.session, AsyncSession) and answer_needs_human_review(run.status, run.final_reply):
                review_context = [
                    {
                        "role": row.role,
                        "content": row.content[:1000],
                        "sent_at": row.sent_at.isoformat(),
                        "origin": row.origin or row.source,
                        "external_message_id": row.external_message_id,
                    }
                    for row in merged_history.messages[-19:]
                ]
                review_context.append({
                    "role": "user",
                    "content": content[:4000],
                    "sent_at": server_received_at.isoformat(),
                    "origin": "current_buyer_turn",
                    "external_message_id": source_message_id,
                })
                product_evidence = [
                    self._safe_grounding_summary(item)
                    for item in grounded_tool_summaries[-8:]
                    if isinstance(item, dict)
                ]
                product_evidence = [item for item in product_evidence if item]
                run_snapshot = run.context_snapshot_json or {}
                self.session.add(AgentUnansweredReview(
                    platform_user_id=config.platform_user_id,
                    agent_run_id=run.id,
                    agent_conversation_id=conv.id,
                    canonical_conversation_id=getattr(conv, "source_canonical_conversation_id", None),
                    run_source=run.run_source,
                    source_message_id=source_message_id,
                    buyer_message=content[:4000],
                    context_messages_json=review_context,
                    product_evidence_json=product_evidence,
                    context_snapshot_json={
                        "context_hash": run.context_hash,
                        "history_message_count": history_message_count,
                        "selected_policy_ids": run_snapshot.get("selected_policy_ids", []),
                        "selected_policy_versions": run_snapshot.get("selected_policy_versions", []),
                        "linked_item": run_snapshot.get("linked_item"),
                        "sales_strategy_version": run.sales_strategy_version,
                        "safety_policy_version": run.safety_policy_version,
                    },
                    failure_code=run.error_code or "answer_deferred",
                    failure_stage=unanswered_failure_stage(run.status, run.error_code),
                    status="open",
                ))
            if run.status not in {"generated", "draft_pending"}:
                await self._event_writer.emit("run_failed", status="failed", summary={"error": run.error_code or "run_failed"}, error_code=run.error_code)
            completed_at=utc_now(); run.finished_at=completed_at; run.completed_at=completed_at; run.processing_duration_ms=max(0,round((completed_at-processing_started_at).total_seconds()*1000)); run.total_duration_ms=max(0,round((completed_at-server_received_at).total_seconds()*1000)); await self.session.flush()
            # Persist terminal state and claimed incoming messages before the
            # Redis lock is released. A waiting request can then safely decide
            # whether its message was absorbed or needs a new Run.
            commit = getattr(self.session, "commit", None)
            if callable(commit):
                await commit()
            return AgentRunResult(run.id,run.status,run.final_reply,run.provider_call_count,run.tool_call_count,run.prompt_tokens,run.completion_tokens,run.total_tokens,run.error_code,history_message_count,len(allowed),run.total_duration_ms,bool(item_id),run.cached_prompt_tokens)
        except asyncio.CancelledError:
            if run is not None and processing_started_at is not None:
                await asyncio.shield(self._finalize_interrupted_run(
                    run.id,
                    error_code="agent_run_interrupted",
                    server_received_at=server_received_at,
                    processing_started_at=processing_started_at,
                    debug_session_id=chat_id if debug else None,
                ))
            raise
        except Exception:
            if run is not None and processing_started_at is not None:
                await asyncio.shield(self._finalize_interrupted_run(
                    run.id,
                    error_code="agent_run_interrupted",
                    server_received_at=server_received_at,
                    processing_started_at=processing_started_at,
                    debug_session_id=chat_id if debug else None,
                ))
            raise
        finally:
            await lock.release()

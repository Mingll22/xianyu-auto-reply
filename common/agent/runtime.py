from __future__ import annotations
import asyncio, hashlib, json, re, time, uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from common.db.redis_client import get_redis_client
from common.models import AgentConversation, AgentConversationMessage, AgentReplyDraft, AgentRun, AgentToolCall, AgentUserSettings, PricingQuoteDecision
from common.models.xy_catalog_item import XYCatalogItem
from common.services.agent_global_service import AgentProviderCallRecorder, utc_now
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver, ResolvedAgentConfig
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService, normalize_product_intelligence_error_code, product_intelligence_error_summary
from common.agent.output_policy import ChatReplyValidationError, final_reply_instruction, validate_final_chat_reply
from common.agent.pricing import PriceIntentDetector, PricingError, PricingPolicyEngine, QuoteBoundOutputValidator
from common.agent.product_tools import ProductToolContext, ProductToolRegistry, assert_safe_product_payload, safe_historical_debug_message_content, safe_historical_product_projection
from common.agent.context_builder import ContextBuilder
from common.services.agent_execution_events import ExecutionEventWriter
from common.services.product_source_router import ProductSourceRouter, ProductSourceError
from common.services.agent_provider_client import AgentProviderClient


@dataclass
class AgentRunResult:
    run_id: int|None; status: str; reply_text: str|None=None; provider_call_count:int=0; tool_call_count:int=0; prompt_tokens:int=0; completion_tokens:int=0; total_tokens:int=0; error_code:str|None=None; history_message_count:int=0; allowed_tool_count:int=0; elapsed_ms:int=0; item_attached:bool=False

def conversation_key(cookie_id: str, chat_id: str, item_id: str|None) -> str: return f"{cookie_id}:{chat_id}:{item_id or ''}"
def idempotency_key(cookie_id: str, chat_id: str, item_id: str|None, source_message_id: str) -> str: return f"agent:{conversation_key(cookie_id, chat_id, item_id)}:{source_message_id}"

def stable_source_message_id(*, cookie_id: str, chat_id: str, item_id: str | None, sender_id: str, message_time: str | None, content: str) -> str:
    """没有平台消息 ID 时的稳定兜底键，绝不使用当前时间制造重复 Run。"""
    raw = "\x1f".join((cookie_id, chat_id, item_id or "", sender_id, message_time or "", content.strip()))
    return f"fallback:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:48]}"


def required_product_tool_for_message(content: str) -> str | None:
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
        "搜索", "查找", "商品库里有", "商品库中有", "有没有",
    )):
        return "product.search_products"
    return None


def search_query_is_grounded(query: object, current_user_message: str) -> bool:
    """Fail closed when a Provider backfills a prior search into this turn."""
    if not isinstance(query, str) or not query.strip():
        return False
    message = str(current_user_message or "").casefold()
    tokens = re.findall(r"[a-z][a-z0-9-]{1,}|\d{2,}|[\u4e00-\u9fff]{2,}", query.casefold())
    if not tokens:
        return False
    return all(token in message for token in tokens)


def linked_item_search_grounding(message: str, linked_item: dict[str, Any] | None) -> str:
    """Add only the selected item's safe public identity to search grounding."""
    if not linked_item:
        return message
    return "\n".join(filter(None, (
        message,
        str(linked_item.get("title") or "").strip(),
        str(linked_item.get("item_id") or "").strip(),
    )))

class AgentConversationLock:
    def __init__(self, cookie_id:str, chat_id:str, item_id:str|None): self.key=f"agent:conversation-lock:{cookie_id}:{chat_id}:{item_id or ''}"; self.token=str(uuid.uuid4()); self.locked=False
    async def acquire(self) -> bool:
        client=await get_redis_client(); self.locked=bool(await client.set(self.key,self.token,nx=True,ex=60)); return self.locked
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
    async def _conversation(self,cookie_id,chat_id,buyer_id,item_id):
        key=conversation_key(cookie_id,chat_id,item_id); result=await self.session.execute(select(AgentConversation).where(AgentConversation.conversation_key==key)); conv=result.scalar_one_or_none()
        if not conv:
            conv=AgentConversation(conversation_key=key,cookie_id=cookie_id,chat_id=chat_id,buyer_id=buyer_id,item_id=item_id or ""); self.session.add(conv); await self.session.flush()
        return conv

    async def record_incoming_message(self, *, cookie_id: str, chat_id: str, buyer_id: str | None, item_id: str | None, source_message_id: str, content: str) -> AgentConversation:
        """保存真实买家消息，manual 模式只保存而不启动 Provider。"""
        conv = await self._conversation(cookie_id, chat_id, buyer_id, item_id)
        exists = (await self.session.execute(select(AgentConversationMessage.id).where(
            AgentConversationMessage.conversation_id == conv.id,
            AgentConversationMessage.source_message_id == source_message_id,
        ))).scalar_one_or_none()
        if exists is None:
            self.session.add(AgentConversationMessage(
                conversation_id=conv.id, source_message_id=source_message_id, role="user",
                content=content[:2000], message_type="text",
            ))
            conv.last_message_at = utc_now()
            await self.session.flush()
        return conv
    @staticmethod
    def _safe_product_matches(rows: list[Any]) -> list[dict[str, Any]]:
        """Runtime/Debug 共享 Registry 的安全商品 DTO 投影。"""
        safe = [{
            "product_id": row.product_id, "title": row.title, "brand": row.brand,
            "model_or_sku": row.model_or_sku, "category_path": row.category_path,
            "availability_state": row.availability_state, "image_available": row.image_available,
            "updated_at": row.updated_at,
        } for row in rows[:10]]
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
                for row in matches[:5] if isinstance(row, dict)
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
            name = registry.stable_name_from_provider(raw_name)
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
            {"role": str(row.get("role") or "user"), "content": str(row.get("content") or "")[:1000]}
            for row in messages if row.get("role") in {"user", "assistant", "tool"}
        ][-12:]

    @staticmethod
    def _safe_assistant_observation(value: object) -> str:
        text = safe_historical_debug_message_content("assistant", str(value or ""))[:4000]
        folded = text.casefold()
        protected = (
            "reasoning_content", "authorization", "api_key", "cookie", "raw_response", "raw_json",
            "cost_price", "costprice", "reference_price", "recprice", "preprice", "批发价", "成本价", "毛利",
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
        snapshot = {
            "catalog_id": row.id,
            "item_id": row.item_id,
            "title": str(row.title or "").strip()[:255],
            "status": str(metadata.get("status") or metadata.get("item_status") or "cataloged")[:32],
            "image_url": image[:1000] if isinstance(image, str) else None,
            "category": str(metadata.get("category") or "").strip()[:200] or None,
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

    @staticmethod
    def _validation_checks(
        *,
        code: str | None,
        evidence: str | None,
        grounded_product_ids: set[str],
        price_intent: bool,
        quote_present: bool,
    ) -> list[dict[str, Any]]:
        rules = [
            ("商品事实工具证据", {"CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM", "CHAT_REPLY_UNGROUNDED_ENTITY"}, "候选回复商品事实", sorted(grounded_product_ids)),
            ("品牌事实证据", {"CHAT_REPLY_UNGROUNDED_ENTITY"}, "品牌声明", sorted(grounded_product_ids)),
            ("型号与 SKU 事实证据", {"CHAT_REPLY_UNGROUNDED_ENTITY"}, "型号或 SKU 声明", sorted(grounded_product_ids)),
            ("库存事实证据", {"CHAT_REPLY_UNSUPPORTED_AVAILABILITY"}, "库存声明", sorted(grounded_product_ids)),
            ("Product ID grounding", {"CHAT_REPLY_UNGROUNDED_ENTITY"}, "Product ID", sorted(grounded_product_ids)),
            ("未支持商品声明", {"CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM"}, "手感、打法、适用人群或推荐理由", sorted(grounded_product_ids)),
            ("价格意图与 Quote 要求", {"PRICE_CONFIRMATION_REQUIRED", "QUOTE_REQUIRED"}, "价格意图", ["quote_present"] if quote_present else []),
            ("Quote 绑定", {"QUOTE_REQUIRED", "QUOTE_MISMATCH", "QUOTE_EXPIRED"}, "公开报价", ["quote_present"] if quote_present else []),
            ("成本或内部价格", {"CHAT_REPLY_INTERNAL_CONTENT"}, "内部字段", []),
            ("Prompt 与内部字段泄漏", {"CHAT_REPLY_INTERNAL_CONTENT"}, "内部实现内容", []),
            ("禁止承诺", {"CHAT_REPLY_UNSAFE_PROMISE"}, "承诺语句", []),
        ]
        output: list[dict[str, Any]] = []
        for name, failures, check_object, grounded in rules:
            applicable = not (name.startswith("价格") or name.startswith("Quote")) or price_intent
            failed = bool(code and code in failures)
            output.append({
                "name": name,
                "status": "FAIL" if failed else "PASS" if applicable else "NOT_APPLICABLE",
                "check_object": check_object,
                "grounded_evidence": grounded,
                "failure_fragment": evidence if failed else None,
                "error_code": code if failed else None,
                "allow_correction": failed,
            })
        return output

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
                        "product_id", "title", "brand", "model_or_sku", "category_path", "availability_state", "image_available", "updated_at",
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

    async def _tool(self, run:AgentRun, sequence:int,name:str,args:dict,allowed:set[str], *, product_configured: bool = True):
        started = time.perf_counter()
        writer = getattr(self, "_event_writer", None)
        if writer:
            await writer.emit("tool_started", phase="tool", status="running", summary={"tool_name": name, "arguments": args, "attempt": 1, "operation_index": sequence, "timeout_seconds": getattr(self, "_current_product_timeout_seconds", 8), "source_id": getattr(self, "_current_product_source_id", None), "source_version": getattr(self, "_current_product_source_version", None), "source_hash": getattr(self, "_current_product_source_hash", None)})
            if name == "pricing.propose_quote":
                await writer.emit("quote_started", phase="pricing", status="running", summary={"tool_name": name})
        outcome = await self.tool_registry.dispatch(name, args, allowed_tools=allowed, context=ProductToolContext(product_service=self.product_service, product_configured=getattr(self, "_current_product_configured", product_configured), known_product_ids=getattr(self, "_current_known_product_ids", set()), timeout_seconds=getattr(self, "_current_product_timeout_seconds", 8), pricing_engine=self.pricing_engine, platform_user_id=getattr(self, "_current_platform_user_id", None), conversation_id=getattr(self, "_current_conversation_id", None), debug_session_id=getattr(self, "_current_debug_session_id", None), run_id=run.id))
        self._last_tool_result_summary = outcome.result_summary
        self.session.add(AgentToolCall(agent_run_id=run.id, sequence_no=sequence, tool_name=name, arguments_json=outcome.arguments_summary, result_summary_json=outcome.result_summary, success=outcome.success, error_code=outcome.error_code, latency_ms=round((time.perf_counter()-started)*1000)))
        await self.session.flush()
        if writer:
            await writer.emit("tool_completed" if outcome.success else "tool_failed", phase="tool", status="success" if outcome.success else "failed", summary={"tool_name": name, "arguments": outcome.arguments_summary, "result_count": outcome.result_summary.get("result_count", 0), "products": outcome.result_summary.get("products", []), "grounded_product_ids": [str(row.get("product_id")) for row in outcome.result_summary.get("products", []) if isinstance(row, dict) and row.get("product_id")], "attempt": 1, "operation_index": sequence, "timeout_seconds": getattr(self, "_current_product_timeout_seconds", 8), "source_id": getattr(self, "_current_product_source_id", None), "source_version": getattr(self, "_current_product_source_version", None), "source_hash": getattr(self, "_current_product_source_hash", None)}, latency_ms=round((time.perf_counter()-started)*1000), error_code=outcome.error_code)
            if name == "pricing.propose_quote":
                await writer.emit("quote_completed", phase="pricing", status="success" if outcome.success else "failed", summary=outcome.result_summary, latency_ms=round((time.perf_counter()-started)*1000), error_code=outcome.error_code)
        return outcome.payload, outcome.success, outcome.error_code
    async def _call_provider(self,config: ResolvedAgentConfig,credential,messages, *, tools_enabled: bool = True, allowed_tools: set[str] | None = None):
        tools = self.tool_registry.provider_schemas(allowed_tools or set()) if tools_enabled else []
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
    def _validate_reply(content:Any, *, confirmed_user_messages: list[str] | None = None, tool_summaries: list[dict[str, Any]] | None = None)->str|None:
        try:
            return validate_final_chat_reply(content, confirmed_user_messages=confirmed_user_messages or [], tool_summaries=tool_summaries or [])
        except ChatReplyValidationError:
            return None
    async def generate(self, *, platform_user_id:int|None=None, cookie_id:str, chat_id:str, buyer_id:str|None, item_id:str|None, source_message_id:str, content:str, force:bool=False, debug:bool=False, resolved_config: ResolvedAgentConfig|None=None)->AgentRunResult:
        overall_timer=time.perf_counter()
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
        # New managed sources always go through the Router.  The narrow branch
        # below exists only for pre-7B callers whose value object predates the
        # explicit source field; persisted modern settings never take it.
        has_source_field = hasattr(config, "active_product_source_id")
        active_source_id = getattr(config, "active_product_source_id", None)
        router = ProductSourceRouter(self.session, config.platform_user_id)
        if active_source_id is not None:
            self.product_service = router
            async def resolve_protected_price(*, source, product_id):
                del source
                return await router.protected_price(product_id)
            self.pricing_engine.price_resolver = resolve_protected_price
        lock=AgentConversationLock(cookie_id,chat_id,item_id)
        try:
            if not await lock.acquire(): return AgentRunResult(None,"pending",error_code="AGENT_CONVERSATION_BUSY", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        except Exception: return AgentRunResult(None,"pending",error_code="AGENT_LOCK_UNAVAILABLE", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        try:
            conv=await self._conversation(cookie_id,chat_id,buyer_id,item_id); key=idempotency_key(cookie_id,chat_id,item_id,source_message_id)
            existing=(await self.session.execute(select(AgentRun).where(AgentRun.idempotency_key==key))).scalar_one_or_none()
            if existing and not force:return AgentRunResult(existing.id,existing.status,existing.final_reply,existing.provider_call_count,existing.tool_call_count,existing.prompt_tokens,existing.completion_tokens,existing.total_tokens,existing.error_code, elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
            run=AgentRun(conversation_id=conv.id,source_message_id=source_message_id,idempotency_key=key if not force else key+":"+uuid.uuid4().hex,status="running",run_source="debug_console" if debug else "message",model=config.model,platform_user_id=config.platform_user_id,agent_settings_id=config.settings_id,settings_version=config.settings_version,credential_id=config.credential_id,credential_version=credential.credential_version,effective_prompt_hash=config.effective_prompt_hash,resolved_config_hash=config.resolved_config_hash,started_at=utc_now()); self.session.add(run); await self.session.flush()
            source_snapshot = await router.snapshot() if active_source_id is not None else None
            # Lightweight unit-test sessions intentionally implement only the
            # SQL methods needed by the legacy runtime.  Real AsyncSession has
            # ``get`` and therefore executes the owner-scoped snapshot path.
            linked_item = await self._owned_linked_item(config.platform_user_id, item_id) if hasattr(self.session, "get") else None
            self._current_product_source_id = source_snapshot.source_id if source_snapshot else None
            self._current_product_source_version = source_snapshot.version if source_snapshot else None
            self._current_product_source_hash = source_snapshot.config_hash if source_snapshot else None
            settings_row = await self.session.get(AgentUserSettings, config.settings_id) if hasattr(self.session, "get") else None
            business_prompt = str(getattr(settings_row, "business_prompt", "") or "")[:4000]
            business_prompt_observation = self._safe_business_prompt_observation(business_prompt)
            prompt_version = int(getattr(settings_row, "prompt_version", 0) or 0)
            self._event_writer = ExecutionEventWriter(self.session, platform_user_id=config.platform_user_id, run_id=run.id, debug_session_id=chat_id if debug else None, config_snapshot_hash=config.resolved_config_hash, context_hash=None)
            request_span_id = f"run-{run.id}:request:1:1"
            environment_span_id = f"run-{run.id}:environment_load:1:1"
            await self._event_writer.emit("request_received", status="success", summary={"run_source": run.run_source, "user_message": content[:2000], "debug_mode": debug, "linked_item": linked_item, "linked_item_snapshot_hash": linked_item.get("snapshot_hash") if linked_item else None, "session_id": chat_id if debug else None, "request_id": source_message_id, "span_id": request_span_id, "operation_kind": "request", "operation_index": 1})
            await self._event_writer.emit("user_scope_resolved", status="success", summary={"settings_version": config.settings_version, "credential_version": config.credential_version, "credential_health": "healthy", "debug_mode": debug, "owner_isolation": f"platform_user:{config.platform_user_id}", "span_id": environment_span_id, "parent_span_id": request_span_id, "operation_kind": "environment_load", "operation_index": 1})
            message_row=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id,AgentConversationMessage.source_message_id==source_message_id))).scalar_one_or_none()
            if message_row is None:
                self.session.add(AgentConversationMessage(conversation_id=conv.id,source_message_id=source_message_id,role="user",content=content[:2000],message_type="text",agent_run_id=run.id)); await self.session.flush()
            elif message_row.agent_run_id is None:
                message_row.agent_run_id=run.id; await self.session.flush()
            prior=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id,AgentConversationMessage.message_type!="debug_session_title").order_by(AgentConversationMessage.created_at.desc()).limit(12))).scalars().all()
            messages=[{"role":"system","content":config.effective_prompt}] + [{"role":x.role if x.role in {"user","assistant","tool"} else "user","content":x.content} for x in reversed(prior)]
            if linked_item:
                messages.append({"role": "system", "content": "本轮咨询关联闲鱼商品安全快照：" + json.dumps(linked_item, ensure_ascii=False, separators=(",", ":"))})
            history_message_count=len(prior); source_selected = active_source_id is not None; legacy_compat = not has_source_field; product_configured = source_selected or (legacy_compat and config.product_intelligence_enabled); allowed=self.tool_registry.authorized_names(config.allowed_tools, product_configured=product_configured); self._current_product_configured=product_configured; self._current_product_timeout_seconds=(router.source.timeout_seconds if router.source else config.product_timeout_seconds); self._current_platform_user_id=config.platform_user_id; self._current_conversation_id=conv.id; self._current_debug_session_id=chat_id if debug else None; deadline=time.monotonic()+config.request_timeout_seconds
            confirmed_user_messages=[x.content for x in prior if x.role == "user"]
            price_intent = PriceIntentDetector.detect(content)
            required_product_tool = required_product_tool_for_message(content)
            intent_details = {"product_intent": bool(required_product_tool or linked_item), "requested_capability": required_product_tool, "ambiguous_model": bool(re.search(r"(?i)(?:^|\s)(?:v\d+|pro|\d{2,3})(?:\s|$)", content.strip())), "price_intent": bool(price_intent), "quote_required": bool(price_intent), "next_action": required_product_tool or "generate_answer"}
            await self._event_writer.emit("price_intent_detected", phase="pricing", status="success", summary={"validation": "detected" if price_intent else "not_detected", "price_intent": bool(price_intent), "quote_requested": bool(price_intent), "intent_details": intent_details, "span_id": environment_span_id, "parent_span_id": request_span_id, "operation_kind": "environment_load", "operation_index": 1})
            historical_tool_summaries, known_product_ids = await self._conversation_grounding(conv.id)
            current_tool_summaries: list[dict[str, Any]] = []
            grounded_tool_summaries: list[dict[str, Any]] = list(historical_tool_summaries)
            self._current_known_product_ids = known_product_ids
            context = ContextBuilder.build(config=config, conversation_id=conv.id, account_id=cookie_id if not debug else None, item_id=item_id, debug_session_id=chat_id if debug else None, message_count=history_message_count, grounded_product_ids=known_product_ids, source=source_snapshot)
            run.context_hash = context.hash
            run.context_snapshot_json = {
                **context.snapshot(),
                "linked_item": linked_item,
                "linked_item_snapshot_hash": linked_item.get("snapshot_hash") if linked_item else None,
            }
            self._event_writer.context_hash = context.hash
            await self._event_writer.emit("configuration_resolved", status="success", summary={"settings_version": config.settings_version, "prompt_version": prompt_version, "credential_version": config.credential_version, "credential_health": "healthy", "allowed_tool_count": len(allowed), "tool_names": sorted(allowed), "source_id": source_snapshot.source_id if source_snapshot else None, "source_version": source_snapshot.version if source_snapshot else None, "source_hash": source_snapshot.config_hash if source_snapshot else None, "system_prompt_hash": config.effective_prompt_hash, "platform_prompt_version": "pricing-safe-v1", "business_prompt": business_prompt_observation, "provider_name": config.provider, "model": config.model, "temperature": config.temperature, "max_tokens": config.max_tokens, "max_tool_rounds": config.max_tool_rounds, "timeout_seconds": config.request_timeout_seconds, "pricing_status": "quote_required" if price_intent else "not_applicable", "linked_item": linked_item, "span_id": environment_span_id, "parent_span_id": request_span_id, "operation_kind": "environment_load", "operation_index": 1})
            history_messages = [{"role": x.role, "content": safe_historical_debug_message_content(x.role, x.content), "created_at": getattr(x, "created_at", None).isoformat() if getattr(x, "created_at", None) else None} for x in reversed(prior)]
            role_counts = {role: sum(1 for row in history_messages if row.get("role") == role) for role in ("user", "assistant", "tool")}
            await self._event_writer.emit("context_built", status="success", summary={"message_window_count": context.message_window_count, "history_messages": history_messages, "role_counts": role_counts, "token_budget": context.token_budget, "allowed_tool_count": len(allowed), "source_id": source_snapshot.source_id if source_snapshot else None, "context_hash": context.hash, "grounded_product_ids": sorted(known_product_ids), "truncated": history_message_count > 12, "truncation_reason": "history_window_limit" if history_message_count > 12 else None, "linked_item": linked_item, "span_id": environment_span_id, "parent_span_id": request_span_id, "operation_kind": "environment_load", "operation_index": 1})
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
            tool_round_count = 0
            force_final_generation = False
            final_instruction_added = False
            called_tool_names: set[str] = set()
            previous_candidate: str | None = None
            correction_instruction: str | None = None
            last_validation_code: str | None = None
            forced_tool_decision = False
            forced_argument_decision = False
            # 预留一次禁工具的输出纠正机会；模型候选不合规时不应靠放宽
            # 校验来“修复”，也不应再次执行商品工具。
            for round_no in range(max_tool_rounds + 2):
                if time.monotonic()>deadline: run.status="provider_failed";run.error_code="provider_timeout";break
                message = {}; usage = {}; http_status = None; error = None; started = utc_now(); latency = 0
                request_tools = bool(allowed) and tool_round_count < max_tool_rounds and not final_reply_retry and not force_final_generation
                if not request_tools and not final_reply_retry and not final_instruction_added:
                    messages.append({"role": "system", "content": final_reply_instruction(current_tool_summaries, grounded_tool_summaries=grounded_tool_summaries)})
                    final_instruction_added = True
                # Phase is determined before the request.  A failed decision
                # must never be projected as a final generation just because
                # it naturally has no returned tool calls.
                phase = "output_correction" if final_reply_retry else ("decision" if request_tools else "final_generation")
                start_event = "provider_decision_started" if phase == "decision" else "provider_final_started"
                completed_event = "provider_decision_completed" if phase == "decision" else "provider_final_completed"
                failed_event = "provider_decision_failed" if phase == "decision" else "provider_final_failed"
                for provider_attempt in range(1, 3):
                    await self._event_writer.emit(start_event, phase=phase, status="running", summary={"provider_call_index": run.provider_call_count + 1, "operation_index": run.provider_call_count + 1, "attempt": provider_attempt, "provider_name": config.provider, "model": config.model, "request_schema": "openai_chat_with_tools" if request_tools else "openai_chat", "user_message": content[:2000], "safe_history": self._safe_history_projection(messages), "linked_item": linked_item, "business_prompt": business_prompt_observation, "system_prompt_hash": config.effective_prompt_hash, "platform_prompt_version": "pricing-safe-v1", "tool_names": sorted(allowed) if request_tools else [], "tool_schema_summary": "受限商品工具 schema" if request_tools else "未启用工具", "temperature": config.temperature, "max_tokens": config.max_tokens, "tool_choice": "auto" if request_tools else "none", "timeout_seconds": config.request_timeout_seconds, "correction_reason": last_validation_code if phase == "output_correction" else None, "correction_instruction": correction_instruction if phase == "output_correction" else None, "previous_candidate": previous_candidate if phase == "output_correction" else None, "parent_span_id": environment_span_id}, started_at=utc_now())
                    message,usage,http_status,error,started,latency=await self._call_provider(config,credential,messages,tools_enabled=request_tools,allowed_tools=allowed); run.provider_call_count+=1; run.prompt_tokens+=int(usage.get("prompt_tokens") or 0);run.completion_tokens+=int(usage.get("completion_tokens") or 0);run.total_tokens+=int(usage.get("total_tokens") or 0)
                    calls = message.get("tool_calls") or []
                    await AgentProviderCallRecorder(self.session).record(config,credential,request_type="debug_agent" if debug else "agent_completion",success=not error,started_at=started,finished_at=utc_now(),agent_run_id=run.id,http_status=http_status,error_code=error,latency_ms=latency,prompt_tokens=int(usage.get("prompt_tokens") or 0),completion_tokens=int(usage.get("completion_tokens") or 0),total_tokens=int(usage.get("total_tokens") or 0),tool_call_count=len(calls),phase=phase,attempt=provider_attempt)
                    safe_assistant_content = self._safe_assistant_observation(message.get("content"))
                    safe_tool_calls = self._safe_provider_tool_calls(calls, self.tool_registry)
                    decision_type = "CORRECT_ANSWER" if phase == "output_correction" else "CALL_TOOL" if safe_tool_calls else "ANSWER" if safe_assistant_content else "CONTINUE"
                    await self._event_writer.emit(completed_event if not error else failed_event, phase=phase, status="success" if not error else "failed", summary={"provider_call_index": run.provider_call_count, "operation_index": run.provider_call_count, "attempt": provider_attempt, "provider_name": config.provider, "model": config.model, "request_schema": "openai_chat_with_tools" if request_tools else "openai_chat", "response_schema": "chat_message" if not error else "error", "assistant_content": safe_assistant_content, "corrected_candidate": safe_assistant_content if phase == "output_correction" else None, "previous_candidate": previous_candidate if phase == "output_correction" else None, "correction_reason": last_validation_code if phase == "output_correction" else None, "correction_instruction": correction_instruction if phase == "output_correction" else None, "tool_calls": safe_tool_calls, "decision_type": decision_type, "finish_reason": message.get("finish_reason"), "prompt_tokens": int(usage.get("prompt_tokens") or 0), "completion_tokens": int(usage.get("completion_tokens") or 0), "total_tokens": int(usage.get("total_tokens") or 0), "retryable": self._provider_error_retryable(error), "parent_span_id": environment_span_id}, started_at=started, latency_ms=latency, error_code=error)
                    if not self._provider_error_retryable(error) or provider_attempt == 2 or time.monotonic() > deadline:
                        break
                if error: run.status="provider_failed";run.error_code=error;break
                calls=message.get("tool_calls") or []
                called_stable_tools = {
                    self.tool_registry.stable_name_from_provider((call.get("function") or {}).get("name", ""))
                    for call in calls
                    if isinstance(call, dict)
                }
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
                    stable_name = self.tool_registry.stable_name_from_provider(
                        (function or {}).get("name", "")
                    )
                    if stable_name != "product.search_products":
                        continue
                    raw_arguments = (function or {}).get("arguments", "")
                    try:
                        parsed_arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
                    except (TypeError, ValueError):
                        parsed_arguments = {}
                    if not isinstance(parsed_arguments, dict) or not search_query_is_grounded(
                        parsed_arguments.get("query"),
                        linked_item_search_grounding(content, linked_item),
                    ):
                        ungrounded_search = True
                        break
                if ungrounded_search and not forced_argument_decision:
                    forced_argument_decision = True
                    messages.append({
                        "role": "system",
                        "content": (
                            "搜索参数包含当前最后一条 user 消息没有提供的品牌、型号或关键词。"
                            "不要补答历史问题；请只用当前最后一条 user 消息中的核心商品词重新调用 product.search_products。"
                        ),
                    })
                    continue
                if not calls:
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
                    if request_tools:
                        # A decision turn that answers directly is still not a
                        # final-generation span. Preserve its safe output as
                        # context and perform one explicit no-tools generation
                        # so the trace reflects the real serial operation.
                        if message.get("content"):
                            messages.append({"role": "assistant", "content": str(message.get("content"))[:4000]})
                        force_final_generation = True
                        continue
                    candidate_answer = str(message.get("content") or "")[:4000]
                    safe_candidate = self._safe_assistant_observation(candidate_answer)
                    validation_attempt = 2 if final_reply_retry else 1
                    validation_phase = "output_revalidation" if final_reply_retry else "output_validation"
                    validation_operation = "output_revalidation" if final_reply_retry else "output_validation"
                    quote_present = any(item.get("quote_id") for item in current_tool_summaries if isinstance(item, dict))
                    validation_timer = time.perf_counter()
                    await self._event_writer.emit("output_validation_started", phase=validation_phase, status="running", summary={"attempt": validation_attempt, "operation_index": validation_attempt, "operation_kind": validation_operation, "candidate_answer": safe_candidate, "grounded_product_ids": sorted(known_product_ids), "parent_span_id": environment_span_id}, started_at=utc_now())
                    try:
                        text = validate_final_chat_reply(
                            message.get("content"),
                            confirmed_user_messages=confirmed_user_messages,
                            tool_summaries=current_tool_summaries,
                            grounded_tool_summaries=grounded_tool_summaries,
                            price_intent=price_intent,
                            pricing_quote=next((item for item in reversed(current_tool_summaries) if item.get("quote_id")), None),
                        )
                    except ChatReplyValidationError as exc:
                        correction_focus = {
                            "CHAT_REPLY_INTERNAL_CONTENT": (
                                "不要出现商品 ID、英文技术字段名、工具、接口、系统或实现，也不要解释哪些价格、成本、原始数据或内部字段没有提供；"
                                "只陈述安全结果中非空的商品名称、型号或 SKU、分类、规格和库存状态。"
                            ),
                            "CHAT_REPLY_UNGROUNDED_ENTITY": (
                                "所有英文品牌、系列、型号、SKU 和规格片段必须逐字来自本轮安全工具结果；不要补充历史分类中的其他品牌。"
                            ),
                            "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM": (
                                "删除手感、打法、旋转、力量、控球、适用人群和推荐理由等推断；只比较可逐字核对的字段。"
                            ),
                            "CHAT_REPLY_UNSUPPORTED_AVAILABILITY": (
                                "当前安全结果没有 in_stock 依据时，不得说有货、现货或在售；请改为库存状态需要人工确认。"
                            ),
                        }.get(exc.code, "按服务端错误码删除不受支持的声明，只保留有证据的公开事实。")
                        public_correction = (
                            "上一条候选回复未通过安全输出校验。只输出自然中文纯文本；"
                            "不得承诺库存、价格或发货，不得提及内部字段或实现说明。"
                            + correction_focus
                            + "不得调用工具。"
                        )
                        validation_checks = self._validation_checks(
                            code=exc.code,
                            evidence=exc.evidence,
                            grounded_product_ids=known_product_ids,
                            price_intent=price_intent,
                            quote_present=quote_present,
                        )
                        await self._event_writer.emit(
                            "output_validation_failed", phase=validation_phase, status="failed",
                            summary={"validation": "failed", "attempt": validation_attempt, "operation_index": validation_attempt, "operation_kind": validation_operation, "validation_code": exc.code, "candidate_answer": safe_candidate, "validation_rules": validation_checks, "validation_checks": validation_checks, "failure_fragment": exc.evidence, "failure_evidence": exc.check_object, "allow_correction": not final_reply_retry, "correction_reason": exc.code, "correction_instruction": public_correction if not final_reply_retry else None, "grounded_product_ids": sorted(known_product_ids), "parent_span_id": environment_span_id},
                            latency_ms=round((time.perf_counter() - validation_timer) * 1000),
                            error_code="output_validation_failed",
                        )
                        if final_reply_retry:
                            run.status="validation_failed";run.error_code="output_validation_failed";break
                        final_reply_retry = True
                        previous_candidate = safe_candidate
                        last_validation_code = exc.code
                        correction_instruction = public_correction
                        messages.append({"role": "system", "content": (
                            "上一条候选回复未通过安全输出校验。请重新只输出自然中文纯文本："
                            "不得承诺实时库存、一定有货、保证有货、未由报价工具产生的价格、库存数字或发货；不得提及商品 ID、内部字段或实现说明；"
                            "不得从名称、重量、线床或规格推断手感、旋转、力量、控球、适用人群或推荐理由；"
                            "查询结果有上限时不得声称只有这些商品；可用性和发货均需人工确认；最多展示 3 个已验证商品，每个商品最多两行。"
                            + correction_focus
                            + "不得调用工具。"
                        )})
                        continue
                    quote_summary = next((item for item in reversed(current_tool_summaries) if item.get("quote_id")), None)
                    quote_row = None
                    if quote_summary:
                        quote_row = (await self.session.execute(select(PricingQuoteDecision).where(PricingQuoteDecision.quote_id == quote_summary.get("quote_id"), PricingQuoteDecision.platform_user_id == config.platform_user_id))).scalar_one_or_none()
                        if quote_row:
                            run.pricing_policy_version = quote_row.policy_version
                            run.pricing_source_version = quote_row.product_source_version
                    run.status="generated" if debug else "draft_pending";run.final_reply=text
                    validation_checks = self._validation_checks(code=None, evidence=None, grounded_product_ids=known_product_ids, price_intent=price_intent, quote_present=quote_present)
                    await self._event_writer.emit("output_validation_completed", phase=validation_phase, status="success", summary={"validation": "passed", "attempt": validation_attempt, "operation_index": validation_attempt, "operation_kind": validation_operation, "candidate_answer": self._safe_assistant_observation(text), "validation_rules": validation_checks, "validation_checks": validation_checks, "grounded_product_ids": sorted(known_product_ids), "parent_span_id": environment_span_id}, latency_ms=round((time.perf_counter() - validation_timer) * 1000))
                    await self._event_writer.emit("output_price_validation", phase="pricing", status="success", summary={"validation": "passed"})
                    await self._event_writer.emit("final_answer_ready", status="success", summary={"final_answer_length": len(text), "assistant_content": text, "validation": "passed"})
                    if not debug: self.session.add(AgentReplyDraft(agent_run_id=run.id,conversation_id=conv.id,content=text,status="pending",quote_id=quote_row.quote_id if quote_row else None,pricing_policy_version=quote_row.policy_version if quote_row else None,pricing_snapshot_hash=quote_row.policy_snapshot_hash if quote_row else None,price_validation_status="valid" if quote_row else "non_price"))
                    self.session.add(AgentConversationMessage(conversation_id=conv.id,source_message_id=f"assistant:{run.id}",role="assistant",content=text,message_type="text",agent_run_id=run.id));break
                # 工具轮次耗尽时保留最后一次 Provider 调用用于最终回复，绝不再执行超限工具。
                if round_no >= max_tool_rounds:
                    run.status="tool_failed";run.error_code="tool_loop_limit_reached";break
                messages.append({"role":"assistant","content":message.get("content") or "","tool_calls":calls})
                for call in calls:
                    provider_name=(call.get("function") or {}).get("name","")
                    name=self.tool_registry.stable_name_from_provider(provider_name)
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
            else: run.status="tool_failed";run.error_code="tool_loop_limit_reached"
            if run.status=="running":run.status="tool_failed";run.error_code="tool_loop_limit_reached"
            if run.status not in {"generated", "draft_pending"}:
                await self._event_writer.emit("run_failed", status="failed", summary={"error": run.error_code or "run_failed"}, error_code=run.error_code)
            run.finished_at=utc_now(); await self.session.flush(); return AgentRunResult(run.id,run.status,run.final_reply,run.provider_call_count,run.tool_call_count,run.prompt_tokens,run.completion_tokens,run.total_tokens,run.error_code,history_message_count,len(allowed),round((time.perf_counter()-overall_timer)*1000),bool(item_id))
        finally: await lock.release()

from __future__ import annotations
import asyncio, hashlib, json, time, uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from common.db.redis_client import get_redis_client
from common.models import AgentConversation, AgentConversationMessage, AgentReplyDraft, AgentRun, AgentToolCall, PricingQuoteDecision
from common.services.agent_global_service import AgentProviderCallRecorder, utc_now
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver, ResolvedAgentConfig
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService, normalize_product_intelligence_error_code, product_intelligence_error_summary
from common.agent.output_policy import ChatReplyValidationError, final_reply_instruction, validate_final_chat_reply
from common.agent.pricing import PriceIntentDetector, PricingError, PricingPolicyEngine, QuoteBoundOutputValidator
from common.agent.product_tools import ProductToolContext, ProductToolRegistry, assert_safe_product_payload, safe_historical_product_projection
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
                safe_historical_product_projection(row, include_specification=False)
                for row in matches[:5] if isinstance(row, dict)
            ]
        if summary.get("quote_id"):
            return {key: summary.get(key) for key in ("quote_id", "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code") if summary.get(key) is not None}
        assert_safe_product_payload(safe)
        return safe or None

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
        if not products:
            return None
        return (
            "以下是当前会话中已验证的商品依据，仅用于本轮事实核验和工具参数选择："
            + json.dumps(products, ensure_ascii=False, separators=(",", ":"))
            + "。如需调用 get_product_detail，product_id 必须逐字使用上述 product_id；标题、型号或猜测文本都不是有效 product_id。"
        )
    async def _conversation_grounding(self, conversation_id: int, *, limit: int = 12) -> tuple[list[dict[str, Any]], set[str]]:
        rows = (await self.session.execute(
            select(AgentToolCall)
            .join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id)
            .where(
                AgentRun.conversation_id == conversation_id,
                AgentToolCall.success.is_(True),
                AgentToolCall.tool_name.in_(("product.search_products", "product.get_product_detail", "search_products", "search_products_by_category", "get_product_detail")),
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
            await writer.emit("tool_started", phase="tool", status="running", summary={"tool_name": name, "arguments": args, "attempt": 1})
            if name == "pricing.propose_quote":
                await writer.emit("quote_started", phase="pricing", status="running", summary={"tool_name": name})
        outcome = await self.tool_registry.dispatch(name, args, allowed_tools=allowed, context=ProductToolContext(product_service=self.product_service, product_configured=getattr(self, "_current_product_configured", product_configured), known_product_ids=getattr(self, "_current_known_product_ids", set()), timeout_seconds=getattr(self, "_current_product_timeout_seconds", 8), pricing_engine=self.pricing_engine, platform_user_id=getattr(self, "_current_platform_user_id", None), conversation_id=getattr(self, "_current_conversation_id", None), debug_session_id=getattr(self, "_current_debug_session_id", None), run_id=run.id))
        self._last_tool_result_summary = outcome.result_summary
        self.session.add(AgentToolCall(agent_run_id=run.id, sequence_no=sequence, tool_name=name, arguments_json=outcome.arguments_summary, result_summary_json=outcome.result_summary, success=outcome.success, error_code=outcome.error_code, latency_ms=round((time.perf_counter()-started)*1000)))
        await self.session.flush()
        if writer:
            await writer.emit("tool_completed" if outcome.success else "tool_failed", phase="tool", status="success" if outcome.success else "failed", summary={"tool_name": name, "arguments": outcome.arguments_summary, "result_count": outcome.result_summary.get("result_count", 0), "products": outcome.result_summary.get("products", []), "attempt": 1}, latency_ms=round((time.perf_counter()-started)*1000), error_code=outcome.error_code)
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
            self._event_writer = ExecutionEventWriter(self.session, platform_user_id=config.platform_user_id, run_id=run.id, debug_session_id=chat_id if debug else None, config_snapshot_hash=config.resolved_config_hash, context_hash=None)
            await self._event_writer.emit("request_received", status="success", summary={"run_source": run.run_source})
            await self._event_writer.emit("user_scope_resolved", status="success", summary={"settings_version": config.settings_version, "credential_version": config.credential_version})
            message_row=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id,AgentConversationMessage.source_message_id==source_message_id))).scalar_one_or_none()
            if message_row is None:
                self.session.add(AgentConversationMessage(conversation_id=conv.id,source_message_id=source_message_id,role="user",content=content[:2000],message_type="text",agent_run_id=run.id)); await self.session.flush()
            elif message_row.agent_run_id is None:
                message_row.agent_run_id=run.id; await self.session.flush()
            prior=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id,AgentConversationMessage.message_type!="debug_session_title").order_by(AgentConversationMessage.created_at.desc()).limit(12))).scalars().all()
            messages=[{"role":"system","content":config.effective_prompt}] + [{"role":x.role if x.role in {"user","assistant","tool"} else "user","content":x.content} for x in reversed(prior)]
            history_message_count=len(prior); source_selected = active_source_id is not None; legacy_compat = not has_source_field; product_configured = source_selected or (legacy_compat and config.product_intelligence_enabled); allowed=self.tool_registry.authorized_names(config.allowed_tools, product_configured=product_configured); self._current_product_configured=product_configured; self._current_product_timeout_seconds=(router.source.timeout_seconds if router.source else config.product_timeout_seconds); self._current_platform_user_id=config.platform_user_id; self._current_conversation_id=conv.id; self._current_debug_session_id=chat_id if debug else None; deadline=time.monotonic()+config.request_timeout_seconds
            confirmed_user_messages=[x.content for x in prior if x.role == "user"]
            price_intent = PriceIntentDetector.detect(content)
            await self._event_writer.emit("price_intent_detected", phase="pricing", status="success", summary={"validation": "detected" if price_intent else "not_detected"})
            historical_tool_summaries, known_product_ids = await self._conversation_grounding(conv.id)
            current_tool_summaries: list[dict[str, Any]] = []
            grounded_tool_summaries: list[dict[str, Any]] = list(historical_tool_summaries)
            self._current_known_product_ids = known_product_ids
            context = ContextBuilder.build(config=config, conversation_id=conv.id, account_id=cookie_id if not debug else None, item_id=item_id, debug_session_id=chat_id if debug else None, message_count=history_message_count, grounded_product_ids=known_product_ids, source=source_snapshot)
            run.context_hash = context.hash
            run.context_snapshot_json = context.snapshot()
            self._event_writer.context_hash = context.hash
            await self._event_writer.emit("configuration_resolved", status="success", summary={"settings_version": config.settings_version, "credential_version": config.credential_version, "allowed_tool_count": len(allowed), "source_id": source_snapshot.source_id if source_snapshot else None, "source_version": source_snapshot.version if source_snapshot else None, "source_hash": source_snapshot.config_hash if source_snapshot else None})
            await self._event_writer.emit("context_built", status="success", summary={"message_window_count": context.message_window_count, "token_budget": context.token_budget, "allowed_tool_count": len(allowed), "source_id": source_snapshot.source_id if source_snapshot else None})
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
            max_tool_rounds = config.max_tool_rounds
            final_reply_retry = False
            tool_round_completed = False
            # 预留一次禁工具的输出纠正机会；模型候选不合规时不应靠放宽
            # 校验来“修复”，也不应再次执行商品工具。
            for round_no in range(max_tool_rounds + 2):
                if time.monotonic()>deadline: run.status="provider_failed";run.error_code="provider_timeout";break
                message = {}; usage = {}; http_status = None; error = None; started = utc_now(); latency = 0
                request_tools = bool(allowed) and round_no < max_tool_rounds and not final_reply_retry and not tool_round_completed
                # Phase is determined before the request.  A failed decision
                # must never be projected as a final generation just because
                # it naturally has no returned tool calls.
                phase = "output_correction" if final_reply_retry else ("decision" if request_tools else "final_generation")
                start_event = "provider_decision_started" if phase == "decision" else "provider_final_started"
                completed_event = "provider_decision_completed" if phase == "decision" else "provider_final_completed"
                failed_event = "provider_decision_failed" if phase == "decision" else "provider_final_failed"
                for provider_attempt in range(1, 3):
                    await self._event_writer.emit(start_event, phase=phase, status="running", summary={"provider_call_index": run.provider_call_count + 1, "attempt": provider_attempt, "model": config.model, "request_schema": "openai_chat_with_tools" if request_tools else "openai_chat"}, started_at=utc_now())
                    message,usage,http_status,error,started,latency=await self._call_provider(config,credential,messages,tools_enabled=request_tools,allowed_tools=allowed); run.provider_call_count+=1; run.prompt_tokens+=int(usage.get("prompt_tokens") or 0);run.completion_tokens+=int(usage.get("completion_tokens") or 0);run.total_tokens+=int(usage.get("total_tokens") or 0)
                    calls = message.get("tool_calls") or []
                    await AgentProviderCallRecorder(self.session).record(config,credential,request_type="debug_agent" if debug else "agent_completion",success=not error,started_at=started,finished_at=utc_now(),agent_run_id=run.id,http_status=http_status,error_code=error,latency_ms=latency,prompt_tokens=int(usage.get("prompt_tokens") or 0),completion_tokens=int(usage.get("completion_tokens") or 0),total_tokens=int(usage.get("total_tokens") or 0),tool_call_count=len(calls),phase=phase,attempt=provider_attempt)
                    await self._event_writer.emit(completed_event if not error else failed_event, phase=phase, status="success" if not error else "failed", summary={"provider_call_index": run.provider_call_count, "attempt": provider_attempt, "provider_name": config.provider, "model": config.model, "request_schema": "openai_chat_with_tools" if request_tools else "openai_chat", "response_schema": "chat_message" if not error else "error", "prompt_tokens": int(usage.get("prompt_tokens") or 0), "completion_tokens": int(usage.get("completion_tokens") or 0), "total_tokens": int(usage.get("total_tokens") or 0), "retryable": self._provider_error_retryable(error)}, started_at=started, latency_ms=latency, error_code=error)
                    if not self._provider_error_retryable(error) or provider_attempt == 2 or time.monotonic() > deadline:
                        break
                if error: run.status="provider_failed";run.error_code=error;break
                calls=message.get("tool_calls") or []
                if not calls:
                    await self._event_writer.emit("output_validation_started", phase="output_validation", status="running", summary={"attempt": 2 if final_reply_retry else 1})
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
                        await self._event_writer.emit(
                            "output_validation_failed", phase="output_validation", status="failed",
                            summary={"validation": "failed", "validation_code": exc.code},
                            error_code="output_validation_failed",
                        )
                        if final_reply_retry:
                            run.status="validation_failed";run.error_code="output_validation_failed";break
                        final_reply_retry = True
                        messages.append({"role": "system", "content": (
                            "上一条候选回复未通过安全输出校验。请重新只输出自然中文纯文本："
                            "不得承诺实时库存、一定有货、保证有货、未由报价工具产生的价格、库存数字或发货；不得提及商品 ID、内部字段或实现说明；"
                            "可用性和发货均需人工确认；最多展示 3 个已验证商品，每个商品最多两行。不得调用工具。"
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
                    await self._event_writer.emit("output_validation_completed", phase="output_validation", status="success", summary={"validation": "passed", "attempt": 2 if final_reply_retry else 1})
                    await self._event_writer.emit("output_price_validation", phase="pricing", status="success", summary={"validation": "passed"})
                    await self._event_writer.emit("final_answer_ready", status="success", summary={"final_answer_length": len(text)})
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
                tool_round_completed = True
                messages.append({"role":"system","content":final_reply_instruction(current_tool_summaries, grounded_tool_summaries=grounded_tool_summaries)})
            else: run.status="tool_failed";run.error_code="tool_loop_limit_reached"
            if run.status=="running":run.status="tool_failed";run.error_code="tool_loop_limit_reached"
            if run.status not in {"generated", "draft_pending"}:
                await self._event_writer.emit("run_failed", status="failed", summary={"error": run.error_code or "run_failed"}, error_code=run.error_code)
            run.finished_at=utc_now(); await self.session.flush(); return AgentRunResult(run.id,run.status,run.final_reply,run.provider_call_count,run.tool_call_count,run.prompt_tokens,run.completion_tokens,run.total_tokens,run.error_code,history_message_count,len(allowed),round((time.perf_counter()-overall_timer)*1000),bool(item_id))
        finally: await lock.release()

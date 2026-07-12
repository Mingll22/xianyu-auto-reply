from __future__ import annotations
import asyncio, hashlib, json, time, uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
import aiohttp
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from common.db.redis_client import get_redis_client
from common.models import AgentConversation, AgentConversationMessage, AgentReplyDraft, AgentRun, AgentToolCall
from common.schemas.agent import ALLOWED_TOOL_NAMES
from common.schemas.product_intelligence import ProductSearchInput
from common.services.agent_global_service import AgentProviderCallRecorder, utc_now
from common.services.agent_user_config_resolver import AgentConfigResolutionError, AgentUserConfigResolver, ResolvedAgentConfig
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService, normalize_product_intelligence_error_code, product_intelligence_error_summary
from common.agent.output_policy import ChatReplyValidationError, final_reply_instruction, validate_final_chat_reply


class ToolBase(BaseModel): model_config = ConfigDict(extra="forbid")
class SearchProducts(ToolBase): query: str = Field(min_length=1,max_length=100,description="商品核心词；不要包含价格、库存等自然语言问句，也不要猜测品牌或系列"); brand: str|None=Field(None,max_length=100,description="仅在用户或已确认上下文明确提供品牌时填写"); category_id: str|None=Field(None,max_length=64); include_children: bool=True; page_size:int=Field(5,ge=1,le=10)
class ProductDetail(ToolBase): product_id: str = Field(min_length=1,max_length=64,description="必须是当前会话中已被商品工具验证过的 product_id，不能填写标题、型号或猜测文本")
class Categories(ToolBase): query: str|None=Field(None,max_length=100); max_depth:int=Field(3,ge=1,le=4)
class CategorySearch(ToolBase): category_id:str=Field(min_length=1,max_length=64); query:str|None=Field(None,max_length=100); include_children:bool=True; page_size:int=Field(5,ge=1,le=10)
TOOL_MODELS = {"search_products": SearchProducts, "get_product_detail": ProductDetail, "list_product_categories": Categories, "search_products_by_category": CategorySearch}
TOOL_DESCRIPTIONS = {
    "search_products": "固定只读商品检索。弱实体（如 V3）没有品牌/系列上下文时只检索该弱实体，不得推断具体系列。结果为零时必须向客户澄清，不得编造例子。",
    "get_product_detail": "固定只读商品详情。仅可查询当前会话内商品工具已验证过的 product_id；不得以标题、型号、自然语言或猜测内容代替 ID。",
    "list_product_categories": "固定只读商品分类查询。",
    "search_products_by_category": "固定只读商品分类内检索。",
}
TOOL_SCHEMAS = [{"type":"function","function":{"name":name,"description":TOOL_DESCRIPTIONS[name],"parameters":model.model_json_schema()}} for name, model in TOOL_MODELS.items()]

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
    def __init__(self, session: AsyncSession, product_service: ProductIntelligenceService|None=None):
        self.session=session
        self._product_service_explicit = product_service is not None
        # Retain a local default for direct tool-unit tests. Real runtime calls
        # replace it below with the resolved user's database configuration.
        self.product_service=product_service or ProductIntelligenceService()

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
        """仅保留管理员调试可见的商品依据白名单，绝不保存上游原文。"""
        return [{
            "product_id": row.id, "title": row.title, "brand": row.brand,
            "category_path": row.category_path, "reference_price": row.reference_price,
            "reported_quantity": row.reported_quantity,
        } for row in rows[:5]]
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
        matches = summary.get("top_matches")
        if isinstance(matches, list):
            safe["top_matches"] = [{
                key: row.get(key) for key in (
                    "product_id", "title", "brand", "category_path", "reference_price", "reported_quantity",
                )
            } for row in matches[:5] if isinstance(row, dict)]
        return safe or None

    @staticmethod
    def _grounding_context_instruction(summaries: list[dict[str, Any]]) -> str | None:
        """将已持久化的白名单商品依据带入续轮，不透传上游原始响应。"""
        products: list[dict[str, Any]] = []
        known_ids: set[str] = set()
        for summary in summaries:
            for match in summary.get("top_matches", []):
                if not isinstance(match, dict):
                    continue
                product_id = str(match.get("product_id") or "").strip()
                if not product_id or product_id in known_ids:
                    continue
                known_ids.add(product_id)
                products.append({
                    key: match.get(key) for key in (
                        "product_id", "title", "brand", "category_path", "reference_price", "reported_quantity",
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
                AgentToolCall.tool_name.in_(("search_products", "search_products_by_category", "get_product_detail")),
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
            for match in summary.get("top_matches", []):
                product_id = str(match.get("product_id") or "").strip()
                if product_id:
                    known_product_ids.add(product_id)
            summaries.append(summary)
        return summaries, known_product_ids

    async def _tool(self, run:AgentRun, sequence:int,name:str,args:dict,allowed:set[str]):
        started=time.perf_counter(); success=False; code=None; summary:dict[str,Any]={}
        try:
            if name not in ALLOWED_TOOL_NAMES or name not in allowed: raise ValueError("tool_not_allowed")
            data=TOOL_MODELS[name].model_validate(args)
            if name=="get_product_detail":
                if data.product_id not in getattr(self, "_current_known_product_ids", set()):
                    raise ValueError("tool_argument_grounding_failed")
                if self.product_service is None: raise ProductIntelligenceError("product_intelligence_not_configured")
                product = await self.product_service.product(data.product_id)
                payload = {"item": self._safe_product_matches([product])[0]}
                summary = {"result_count": 1, "top_matches": self._safe_product_matches([product])}
            elif name=="list_product_categories":
                if self.product_service is None: raise ProductIntelligenceError("product_intelligence_not_configured")
                rows=await self.product_service.category_tree(); payload={"categories":[x.model_dump() for x in rows[:20]]}
            else:
                if self.product_service is None: raise ProductIntelligenceError("product_intelligence_not_configured")
                query=data.query or "商品"; rows=await self.product_service.search(ProductSearchInput(query=query,brand=getattr(data,"brand",None),category_id=getattr(data,"category_id",None),include_children=getattr(data,"include_children",True),page_size=min(getattr(data,"page_size",5),5))); payload={"items":self._safe_product_matches(rows)}
                summary={"result_count": len(payload["items"]), "query": query[:100], "top_matches": self._safe_product_matches(rows)}
            if not summary:
                summary={"result_count":len(payload.get("items",payload.get("categories",[]))) if isinstance(payload,dict) else 1}
            success=True
        except ValidationError: payload={"error":"工具参数不合法"}; code="tool_argument_validation_failed"
        except ValueError as exc:
            code=normalize_product_intelligence_error_code(str(exc)) or "tool_execution_failed"; payload={"error":"工具参数缺少已确认依据","code":code}
        except ProductIntelligenceError as exc:
            code=exc.code; payload={"error":"商品服务暂不可用","code":code}
        except Exception: payload={"error":"工具执行失败"}; code="tool_execution_failed"
        if not success:
            summary = summary or {"result_count": 0, "error_code": code, "error_category": product_intelligence_error_summary(code)}
        self.session.add(AgentToolCall(agent_run_id=run.id,sequence_no=sequence,tool_name=name,arguments_json=args,result_summary_json=summary,success=success,error_code=code,latency_ms=round((time.perf_counter()-started)*1000)))
        await self.session.flush(); return payload,success,code
    async def _call_provider(self,config: ResolvedAgentConfig,credential,messages, *, tools_enabled: bool = True):
        timeout=aiohttp.ClientTimeout(total=config.request_timeout_seconds); started=utc_now(); timer=time.perf_counter(); status=None
        try:
            payload={"model":config.model,"messages":messages,"stream":False,"temperature":config.temperature,"max_tokens":config.max_tokens}
            if tools_enabled:
                payload.update({"tools":TOOL_SCHEMAS,"tool_choice":"auto"})
            async with aiohttp.ClientSession(timeout=timeout) as client:
                async with client.post(config.base_url.rstrip('/')+"/chat/completions",json=payload,headers={"Authorization":f"Bearer {credential.api_key}","Content-Type":"application/json"}) as response:
                    status=response.status; body=await response.json(content_type=None)
                    if status<200 or status>=300: raise RuntimeError("PROVIDER_HTTP_ERROR")
            choice=(body.get("choices") or [{}])[0]; usage=body.get("usage") or {}; return choice.get("message") or {}, usage, status, None, started, round((time.perf_counter()-timer)*1000)
        except asyncio.TimeoutError: return {},{},status,"PROVIDER_TIMEOUT",started,round((time.perf_counter()-timer)*1000)
        except Exception: return {},{},status,"PROVIDER_REQUEST_FAILED",started,round((time.perf_counter()-timer)*1000)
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
        if not config.enabled:return AgentRunResult(None,"disabled",error_code="agent_disabled", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        credential = config.credential
        if credential is None:return AgentRunResult(None,"provider_failed",error_code="agent_no_active_credential", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        self._configure_product_service(config)
        lock=AgentConversationLock(cookie_id,chat_id,item_id)
        try:
            if not await lock.acquire(): return AgentRunResult(None,"pending",error_code="AGENT_CONVERSATION_BUSY", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        except Exception: return AgentRunResult(None,"pending",error_code="AGENT_LOCK_UNAVAILABLE", elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
        try:
            conv=await self._conversation(cookie_id,chat_id,buyer_id,item_id); key=idempotency_key(cookie_id,chat_id,item_id,source_message_id)
            existing=(await self.session.execute(select(AgentRun).where(AgentRun.idempotency_key==key))).scalar_one_or_none()
            if existing and not force:return AgentRunResult(existing.id,existing.status,existing.final_reply,existing.provider_call_count,existing.tool_call_count,existing.prompt_tokens,existing.completion_tokens,existing.total_tokens,existing.error_code, elapsed_ms=round((time.perf_counter()-overall_timer)*1000))
            run=AgentRun(conversation_id=conv.id,source_message_id=source_message_id,idempotency_key=key if not force else key+":"+uuid.uuid4().hex,status="running",run_source="debug_console" if debug else "message",model=config.model,platform_user_id=config.platform_user_id,agent_settings_id=config.settings_id,settings_version=config.settings_version,credential_id=config.credential_id,credential_version=credential.credential_version,effective_prompt_hash=config.effective_prompt_hash,resolved_config_hash=config.resolved_config_hash,started_at=utc_now()); self.session.add(run); await self.session.flush()
            message_row=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id,AgentConversationMessage.source_message_id==source_message_id))).scalar_one_or_none()
            if message_row is None:
                self.session.add(AgentConversationMessage(conversation_id=conv.id,source_message_id=source_message_id,role="user",content=content[:2000],message_type="text",agent_run_id=run.id)); await self.session.flush()
            elif message_row.agent_run_id is None:
                message_row.agent_run_id=run.id; await self.session.flush()
            prior=(await self.session.execute(select(AgentConversationMessage).where(AgentConversationMessage.conversation_id==conv.id).order_by(AgentConversationMessage.created_at.desc()).limit(12))).scalars().all()
            messages=[{"role":"system","content":config.effective_prompt}] + [{"role":x.role if x.role in {"user","assistant","tool"} else "user","content":x.content} for x in reversed(prior)]
            history_message_count=len(prior); allowed=set(config.allowed_tools if config.product_intelligence_enabled else ()); deadline=time.monotonic()+config.request_timeout_seconds
            confirmed_user_messages=[x.content for x in prior if x.role == "user"]
            historical_tool_summaries, known_product_ids = await self._conversation_grounding(conv.id)
            current_tool_summaries: list[dict[str, Any]] = []
            grounded_tool_summaries: list[dict[str, Any]] = list(historical_tool_summaries)
            self._current_known_product_ids = known_product_ids
            grounding_context = self._grounding_context_instruction(historical_tool_summaries)
            if grounding_context:
                messages.append({"role": "system", "content": grounding_context})
            max_tool_rounds = config.max_tool_rounds
            final_reply_retry = False
            # 预留一次禁工具的输出纠正机会；模型候选不合规时不应靠放宽
            # 校验来“修复”，也不应再次执行商品工具。
            for round_no in range(max_tool_rounds + 2):
                if time.monotonic()>deadline: run.status="timeout";run.error_code="AGENT_TIMEOUT";break
                message = {}; usage = {}; http_status = None; error = None; started = utc_now(); latency = 0
                for provider_attempt in range(2):
                    message,usage,http_status,error,started,latency=await self._call_provider(config,credential,messages,tools_enabled=round_no < max_tool_rounds and not final_reply_retry); run.provider_call_count+=1; run.prompt_tokens+=int(usage.get("prompt_tokens") or 0);run.completion_tokens+=int(usage.get("completion_tokens") or 0);run.total_tokens+=int(usage.get("total_tokens") or 0)
                    calls = message.get("tool_calls") or []
                    # phase describes the business step only. request_type and run_source
                    # retain the debug/manual invocation context separately.
                    phase = "retry" if provider_attempt else ("output_correction" if final_reply_retry else ("decision" if calls else "final_generation"))
                    await AgentProviderCallRecorder(self.session).record(config,credential,request_type="debug_agent" if debug else "agent_completion",success=not error,started_at=started,finished_at=utc_now(),agent_run_id=run.id,http_status=http_status,error_code=error,latency_ms=latency,prompt_tokens=int(usage.get("prompt_tokens") or 0),completion_tokens=int(usage.get("completion_tokens") or 0),total_tokens=int(usage.get("total_tokens") or 0),tool_call_count=len(calls),phase=phase)
                    if error not in {"PROVIDER_TIMEOUT", "PROVIDER_REQUEST_FAILED"} or provider_attempt or time.monotonic() > deadline:
                        break
                if error: run.status="timeout" if error == "PROVIDER_TIMEOUT" else "provider_failed";run.error_code=error;break
                calls=message.get("tool_calls") or []
                if not calls:
                    try:
                        text = validate_final_chat_reply(
                            message.get("content"),
                            confirmed_user_messages=confirmed_user_messages,
                            tool_summaries=current_tool_summaries,
                            grounded_tool_summaries=grounded_tool_summaries,
                        )
                    except ChatReplyValidationError as exc:
                        if final_reply_retry:
                            run.status="validation_failed";run.error_code="output_validation_failed";break
                        final_reply_retry = True
                        messages.append({"role": "system", "content": (
                            "上一条候选回复未通过安全输出校验。请重新只输出自然中文纯文本："
                            "不得承诺实时库存、一定有货、保证有货、价格或发货；价格仅称参考价格，"
                            "数量仅称系统记录数量，均需人工确认；最多展示 3 个已验证商品，每个商品最多两行。不得调用工具。"
                        )})
                        continue
                    run.status="generated" if debug else "draft_pending";run.final_reply=text
                    if not debug: self.session.add(AgentReplyDraft(agent_run_id=run.id,conversation_id=conv.id,content=text,status="pending"))
                    self.session.add(AgentConversationMessage(conversation_id=conv.id,source_message_id=f"assistant:{run.id}",role="assistant",content=text,message_type="text",agent_run_id=run.id));break
                # 工具轮次耗尽时保留最后一次 Provider 调用用于最终回复，绝不再执行超限工具。
                if round_no >= max_tool_rounds:
                    run.status="validation_failed";run.error_code="max_rounds_exceeded";break
                messages.append({"role":"assistant","content":message.get("content") or "","tool_calls":calls})
                for call in calls:
                    name=(call.get("function") or {}).get("name",""); raw=(call.get("function") or {}).get("arguments","")
                    try: args=json.loads(raw) if isinstance(raw,str) else raw
                    except Exception: args={}; result,ok,code=({"error":"工具参数不合法"},False,"tool_argument_validation_failed")
                    else: result,ok,code=await self._tool(run,run.tool_call_count+1,name,args,allowed)
                    run.tool_call_count+=1; messages.append({"role":"tool","tool_call_id":call.get("id",""),"content":json.dumps(result,ensure_ascii=False)[:8192]})
                    if ok:
                        summary = {"result_count": len(result.get("items", [])) if isinstance(result, dict) else 0}
                        if isinstance(result, dict) and isinstance(result.get("items"), list):
                            summary["top_matches"] = result["items"]
                            summary["query"] = str(args.get("query") or "")[:100]
                            known_product_ids.update(str(row.get("product_id")) for row in result["items"] if isinstance(row, dict) and row.get("product_id"))
                        elif isinstance(result, dict) and isinstance(result.get("item"), dict):
                            summary = {"result_count": 1, "top_matches": [result["item"]]}
                            known_product_ids.add(str(result["item"].get("product_id")))
                        safe_summary = self._safe_grounding_summary(summary)
                        if safe_summary:
                            current_tool_summaries.append(safe_summary)
                            grounded_tool_summaries.append(safe_summary)
                    if not ok:
                        run.status="tool_failed";run.error_code=code;break
                if run.status == "tool_failed": break
                messages.append({"role":"system","content":final_reply_instruction(current_tool_summaries, grounded_tool_summaries=grounded_tool_summaries)})
            else: run.status="validation_failed";run.error_code="max_rounds_exceeded"
            if run.status=="running":run.status="validation_failed";run.error_code="max_rounds_exceeded"
            run.finished_at=utc_now(); await self.session.flush(); return AgentRunResult(run.id,run.status,run.final_reply,run.provider_call_count,run.tool_call_count,run.prompt_tokens,run.completion_tokens,run.total_tokens,run.error_code,history_message_count,len(allowed),round((time.perf_counter()-overall_timer)*1000),bool(item_id))
        finally: await lock.release()

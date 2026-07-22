"""Read-only Product Intelligence adapter with a strict server-side boundary."""
from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from common.core.config import get_settings
from common.schemas.product_intelligence import CategoryOut, InternalProductFacts, ProductOut, ProductSearchInput


@dataclass(frozen=True)
class ProductIntelligenceErrorInfo:
    code: str; message: str; stage: str; retryable: bool; action: str; safe_detail: str


_ERRORS = {
    "product_not_configured": ProductIntelligenceErrorInfo("product_not_configured", "商品查询服务未配置", "tool_execution", False, "请在当前用户配置商品查询服务。", "当前用户未配置或未启用商品服务。"),
    "product_unavailable": ProductIntelligenceErrorInfo("product_unavailable", "商品查询服务暂时不可用", "tool_execution", True, "请稍后重试。", "商品服务连接或服务端响应失败。"),
    "product_timeout": ProductIntelligenceErrorInfo("product_timeout", "商品查询服务响应超时", "tool_execution", True, "请稍后重试。", "商品服务未在安全时限内响应。"),
    "product_schema_invalid": ProductIntelligenceErrorInfo("product_schema_invalid", "商品查询服务返回的数据格式异常", "tool_execution", False, "请检查商品服务版本。", "上游响应不符合安全契约。"),
    "product_not_found": ProductIntelligenceErrorInfo("product_not_found", "未找到商品", "tool_execution", False, "请补充商品信息后重试。", "商品服务未返回该商品。"),
    "product_stale": ProductIntelligenceErrorInfo("product_stale", "商品依据已过期", "tool_execution", False, "请重新搜索商品。", "详情查询依据不再有效。"),
    "invalid_cursor": ProductIntelligenceErrorInfo("invalid_cursor", "分页游标无效", "tool_execution", False, "请从第一页重新查询。", "游标不符合当前工具契约。"),
    "tool_argument_invalid": ProductIntelligenceErrorInfo("tool_argument_invalid", "工具参数不合法", "tool_execution", False, "请按工具 Schema 提供参数。", "工具参数未通过 Schema 校验。"),
    "tool_search_argument_grounding_failed": ProductIntelligenceErrorInfo("tool_search_argument_grounding_failed", "商品搜索词缺少买家依据", "tool_execution", False, "请只使用买家本轮明确说出的商品词。", "模型连续两次补入买家没有提供的搜索词，工具未执行。"),
    "tool_argument_grounding_failed": ProductIntelligenceErrorInfo("tool_argument_grounding_failed", "商品查询参数缺少已确认依据", "tool_execution", False, "请先搜索后再查询详情。", "详情商品 ID 未通过当前会话依据校验。"),
    "tool_not_allowed": ProductIntelligenceErrorInfo("tool_not_allowed", "当前工具未获授权", "tool_execution", False, "请检查当前用户的工具授权。", "工具未在当前用户允许列表中。"),
}

_LEGACY_ERROR_CODES = {
    "PRODUCT_INTELLIGENCE_NOT_CONFIGURED": "product_not_configured", "product_intelligence_not_configured": "product_not_configured",
    "PRODUCT_INTELLIGENCE_TIMEOUT": "product_timeout", "product_intelligence_timeout": "product_timeout",
    "PRODUCT_INTELLIGENCE_NOT_FOUND": "product_not_found", "product_intelligence_empty_result": "product_not_found",
    "PRODUCT_INTELLIGENCE_INVALID_RESPONSE": "product_schema_invalid", "product_intelligence_schema_error": "product_schema_invalid",
    "PRODUCT_INTELLIGENCE_RESPONSE_TOO_LARGE": "product_schema_invalid",
    "PRODUCT_INTELLIGENCE_UNAVAILABLE": "product_unavailable", "PRODUCT_INTELLIGENCE_UPSTREAM_ERROR": "product_unavailable",
    "product_intelligence_unreachable": "product_unavailable", "product_intelligence_upstream_server_error": "product_unavailable",
    "product_intelligence_upstream_client_error": "product_unavailable", "product_intelligence_invalid_configuration": "product_not_configured",
    "TOOL_ARGUMENT_GROUNDING_FAILED": "tool_argument_grounding_failed",
}


def normalize_product_intelligence_error_code(code: str | None) -> str | None:
    if not code:
        return None
    normalized = _LEGACY_ERROR_CODES.get(code, code.strip().lower())
    return re.sub(r"[^a-z0-9_]+", "_", normalized).strip("_") or None


def product_intelligence_error_contract(code: str | None) -> dict[str, Any] | None:
    normalized = normalize_product_intelligence_error_code(code)
    if not normalized:
        return None
    return asdict(_ERRORS.get(normalized, ProductIntelligenceErrorInfo(normalized, "商品查询失败", "tool_execution", False, "请查看安全诊断信息。", "系统未识别具体失败类型。")))


class ProductIntelligenceError(Exception):
    def __init__(self, code: str):
        self.code = normalize_product_intelligence_error_code(code) or "product_unavailable"
        super().__init__(self.code)


def product_intelligence_error_summary(code: str | None) -> str:
    return {"product_timeout": "upstream_timeout", "product_unavailable": "upstream_unavailable", "product_schema_invalid": "invalid_upstream_payload"}.get(normalize_product_intelligence_error_code(code) or "", "product_tool_error")


PRODUCT_BRAND_ALIASES = {"wilson": "威尔胜", "威尔胜": "Wilson"}


def normalize_product_query(query: str) -> str:
    text = unicodedata.normalize("NFKC", query or "").strip()
    return re.sub(r"\s+", " ", re.sub(r"[-_/]+", " ", text)).strip()


def build_product_search_candidates(query: str) -> list[str]:
    original, normalized = (query or "").strip(), normalize_product_query(query)
    candidates: list[str] = []
    for value in (original, normalized):
        if value and value.casefold() not in {item.casefold() for item in candidates}: candidates.append(value)
    tokens = normalized.split()
    for index, token in enumerate(tokens):
        alias = PRODUCT_BRAND_ALIASES.get(token.casefold())
        if alias:
            value = " ".join([*tokens[:index], alias, *tokens[index + 1:]])
            if value.casefold() not in {item.casefold() for item in candidates}: candidates.append(value)
    core = [token for token in tokens if token.casefold() not in PRODUCT_BRAND_ALIASES]
    if len(core) >= 2 and " ".join(core).casefold() not in {item.casefold() for item in candidates}: candidates.append(" ".join(core))
    return candidates[:4]


def _tokens(value: str) -> list[str]: return [token for token in re.findall(r"[\w\u4e00-\u9fff]+", normalize_product_query(value).casefold()) if token]


def _match_score(product: ProductOut, query: str) -> int:
    title, sku = product.title.casefold(), (product.sku or "").casefold()
    context = " ".join(filter(None, (product.title, product.brand, product.category_path, product.sku))).casefold()
    normalized, tokens = normalize_product_query(query).casefold(), _tokens(query)
    score = 1000 if normalized and normalized in title else 0
    score += 700 if tokens and all(token in title for token in tokens) else sum(40 for token in tokens if token in title)
    score += sum(80 for token in tokens if token in sku)
    score += sum(100 for token in tokens if token in {"wilson", "威尔胜"} and token in context)
    return score


def rank_product_matches(products: list[ProductOut], query: str) -> list[ProductOut]:
    return [product for _, product in sorted(enumerate(products), key=lambda item: (-_match_score(item[1], query), item[1].id, item[0]))]


def _safe_text(value: Any, limit: int) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = "".join(char for char in str(value) if char >= " " or char in "\n\t").replace("\n", " ").replace("\t", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] or None


class ProductIntelligenceService:
    def __init__(self, base_url: str | None = None, api_key: str | None = None, trust_env: bool | None = None, *, timeout_seconds: int | None = None, retry_policy: str | None = None, max_grounded_products: int | None = None):
        settings = get_settings()
        self.base_url = (base_url if base_url is not None else settings.product_intelligence_base_url).strip().rstrip("/")
        self.api_key, self.trust_env = api_key if api_key is not None else settings.product_intelligence_api_key, settings.product_intelligence_trust_env if trust_env is None else trust_env
        self.timeout_seconds = min(max(int(timeout_seconds or 8), 1), 120)
        self.retry_policy, self.max_grounded_products = retry_policy or "transient_once", min(max(int(max_grounded_products or 8), 1), 8)

    def _require_url(self) -> None:
        try:
            parsed = urlsplit(self.base_url); _ = parsed.port
            valid = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password
        except ValueError:
            valid = False
        if not self.base_url or not valid: raise ProductIntelligenceError("product_not_configured")

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self._require_url()
        timeout = aiohttp.ClientTimeout(sock_connect=min(3, self.timeout_seconds), sock_read=self.timeout_seconds, total=self.timeout_seconds)
        headers = {"X-API-Key": self.api_key} if self.api_key else None
        for attempt in range(2 if self.retry_policy == "transient_once" else 1):
            try:
                async with aiohttp.ClientSession(timeout=timeout, trust_env=self.trust_env) as client:
                    async with client.get(f"{self.base_url}{path}", params={k: v for k, v in (params or {}).items() if v is not None}, headers=headers, allow_redirects=False) as response:
                        if response.status >= 400:
                            if response.status == 404: raise ProductIntelligenceError("product_not_found")
                            if response.status >= 500 and attempt == 0 and self.retry_policy == "transient_once": await asyncio.sleep(0.1); continue
                            raise ProductIntelligenceError("product_unavailable")
                        body = await response.content.read(2 * 1024 * 1024 + 1)
                        if len(body) > 2 * 1024 * 1024: raise ProductIntelligenceError("product_schema_invalid")
                        try: return json.loads(body)
                        except (TypeError, ValueError, json.JSONDecodeError): raise ProductIntelligenceError("product_schema_invalid")
            except ProductIntelligenceError: raise
            except asyncio.TimeoutError:
                if attempt == 0 and self.retry_policy == "transient_once": await asyncio.sleep(0.1); continue
                raise ProductIntelligenceError("product_timeout")
            except aiohttp.ClientError:
                if attempt == 0 and self.retry_policy == "transient_once": await asyncio.sleep(0.1); continue
                raise ProductIntelligenceError("product_unavailable")
        raise ProductIntelligenceError("product_unavailable")

    @classmethod
    def _product(cls, raw: dict[str, Any]) -> InternalProductFacts:
        product_id = _safe_text(raw.get("id") or raw.get("product_id") or raw.get("pid"), 64)
        title = _safe_text(raw.get("fullname") or raw.get("pname") or raw.get("name"), 500)
        if not product_id or not title: raise ProductIntelligenceError("product_schema_invalid")
        sku = _safe_text(raw.get("usercode") or raw.get("sku") or raw.get("model_or_sku"), 200)
        return InternalProductFacts(product_id=product_id, title=title, brand=_safe_text(raw.get("brandname"), 200), sku=sku, model_or_sku=sku, category_id=_safe_text(raw.get("typeid"), 64), category_path=_safe_text(raw.get("matched_category_path") or raw.get("category_path"), 500), specification=_safe_text(raw.get("standard") or raw.get("specification"), 500), image_available=bool(_safe_text(raw.get("pic_url") or raw.get("image_url") or raw.get("image"), 2048)), availability_state="recorded" if raw.get("qty") is not None else "unknown", updated_at=_safe_text(raw.get("updated_at") or raw.get("collected_at"), 100))

    @classmethod
    def _category(cls, raw: dict[str, Any]) -> CategoryOut:
        children = raw.get("children") if isinstance(raw.get("children"), list) else []
        identifier, name = _safe_text(raw.get("id") or raw.get("data_id") or raw.get("typeid"), 64), _safe_text(raw.get("name") or raw.get("typename") or raw.get("fullname") or raw.get("text"), 200)
        if not identifier or not name: raise ProductIntelligenceError("product_schema_invalid")
        return CategoryOut(id=identifier, type_id=_safe_text(raw.get("typeid"), 64), name=name, path=_safe_text(raw.get("path"), 500), parent_id=_safe_text(raw.get("parent_id") or raw.get("parid"), 64), level=raw.get("level") if isinstance(raw.get("level"), int) else None, direct_product_count=raw.get("direct_product_count") if isinstance(raw.get("direct_product_count"), int) else None, subtree_product_count=raw.get("subtree_product_count") if isinstance(raw.get("subtree_product_count"), int) else None, children=[cls._category(row) for row in children if isinstance(row, dict)], updated_at=_safe_text(raw.get("updated_at") or raw.get("collected_at"), 100))

    async def health(self): return await self._get("/api/health")
    async def category_tree(self) -> list[CategoryOut]:
        raw = await self._get("/api/categories/tree"); rows = raw.get("items", raw.get("data", raw)) if isinstance(raw, dict) else raw
        if not isinstance(rows, list): raise ProductIntelligenceError("product_schema_invalid")
        return [self._category(row) for row in rows if isinstance(row, dict)]

    async def category(self, category_id: str) -> CategoryOut:
        raw = await self._get(f"/api/categories/{category_id}")
        if not isinstance(raw, dict): raise ProductIntelligenceError("product_schema_invalid")
        return self._category(raw.get("data", raw))

    async def search_page(self, payload: ProductSearchInput) -> tuple[list[InternalProductFacts], str]:
        raw = await self._get("/api/products", {"q": payload.query, "brand": payload.brand, "category_typeid": payload.category_id, "include_children": str(payload.include_children).lower(), "limit": payload.limit, "offset": payload.offset})
        rows = raw.get("items", raw.get("data", raw)) if isinstance(raw, dict) else raw
        if not isinstance(rows, list): raise ProductIntelligenceError("product_schema_invalid")
        relation = "exact" if isinstance(raw, dict) and isinstance(raw.get("total"), int) else "unknown"
        return [self._product(row) for row in rows if isinstance(row, dict)][:payload.limit], relation

    async def _search_candidate(self, payload: ProductSearchInput, query: str) -> list[InternalProductFacts]:
        rows, _ = await self.search_page(ProductSearchInput(query=query, brand=payload.brand, category_id=payload.category_id, include_children=payload.include_children, limit=payload.limit, offset=payload.offset))
        return rows

    async def search(self, payload: ProductSearchInput) -> list[InternalProductFacts]:
        # Direct runtime uses search_page; this bounded helper remains for existing
        # deterministic ranking tests and never expands the accepted page size.
        rows, _ = await self.search_page(payload)
        return rank_product_matches(rows, payload.query)[:self.max_grounded_products]

    async def product(self, product_id: str) -> InternalProductFacts:
        raw = await self._get(f"/api/products/{product_id}")
        if not isinstance(raw, dict): raise ProductIntelligenceError("product_schema_invalid")
        return self._product(raw.get("data", raw))

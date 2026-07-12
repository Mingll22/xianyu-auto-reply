"""固定上游地址的只读商品 BFF 核心，可由 API 与 Agent 直接复用。"""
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
from common.schemas.product_intelligence import CategoryOut, ProductOut, ProductSearchInput

@dataclass(frozen=True)
class ProductIntelligenceErrorInfo:
    code: str
    message: str
    stage: str
    retryable: bool
    action: str
    safe_detail: str


_ERRORS: dict[str, ProductIntelligenceErrorInfo] = {
    "product_intelligence_not_configured": ProductIntelligenceErrorInfo("product_intelligence_not_configured", "商品查询服务未配置", "tool_execution", False, "请检查 backend-web 与 websocket 的商品服务配置是否一致。", "当前运行环境未加载有效的商品服务配置。"),
    "product_intelligence_invalid_configuration": ProductIntelligenceErrorInfo("product_intelligence_invalid_configuration", "商品查询服务配置无效", "tool_execution", False, "请检查商品服务地址的协议、主机和端口配置。", "商品服务配置格式不符合安全连接要求。"),
    "product_intelligence_unreachable": ProductIntelligenceErrorInfo("product_intelligence_unreachable", "商品查询服务暂时无法连接", "tool_execution", True, "请确认商品服务已启动且网络可达后重试。", "连接商品服务时发生网络错误。"),
    "product_intelligence_timeout": ProductIntelligenceErrorInfo("product_intelligence_timeout", "商品查询服务响应超时", "tool_execution", True, "请稍后重试；如持续发生，请检查商品服务负载和网络。", "商品服务在限定时间内未完成响应。"),
    "product_intelligence_upstream_client_error": ProductIntelligenceErrorInfo("product_intelligence_upstream_client_error", "商品查询请求未被服务接受", "tool_execution", False, "请检查商品查询参数或服务端鉴权配置。", "商品服务返回了客户端错误状态。"),
    "product_intelligence_upstream_server_error": ProductIntelligenceErrorInfo("product_intelligence_upstream_server_error", "商品查询服务暂时异常", "tool_execution", True, "请稍后重试；如持续发生，请检查商品服务状态。", "商品服务返回了服务器错误状态。"),
    "product_intelligence_schema_error": ProductIntelligenceErrorInfo("product_intelligence_schema_error", "商品查询服务返回的数据格式异常", "tool_execution", False, "请检查商品服务版本及返回结构。", "商品服务响应不符合当前接口约定。"),
    "product_intelligence_empty_result": ProductIntelligenceErrorInfo("product_intelligence_empty_result", "未找到匹配的商品", "tool_execution", False, "请补充品牌、型号或商品关键词后再查询。", "商品服务已成功响应，但没有匹配结果。"),
    "tool_argument_grounding_failed": ProductIntelligenceErrorInfo("tool_argument_grounding_failed", "商品查询参数缺少已确认依据", "tool_execution", False, "请补充明确的商品信息后重新查询。", "工具参数未通过已验证商品依据校验。"),
    "output_validation_failed": ProductIntelligenceErrorInfo("output_validation_failed", "回复未通过安全输出校验", "output_validation", False, "请调整回复内容后重新运行。", "候选回复不符合安全输出约束。"),
}

_LEGACY_ERROR_CODES = {
    "PRODUCT_INTELLIGENCE_NOT_CONFIGURED": "product_intelligence_not_configured",
    "PRODUCT_INTELLIGENCE_TIMEOUT": "product_intelligence_timeout",
    "PRODUCT_INTELLIGENCE_UNAVAILABLE": "product_intelligence_unreachable",
    "PRODUCT_INTELLIGENCE_UPSTREAM_ERROR": "product_intelligence_unreachable",
    "PRODUCT_INTELLIGENCE_UPSTREAM_BAD_GATEWAY": "product_intelligence_upstream_server_error",
    "PRODUCT_INTELLIGENCE_INVALID_RESPONSE": "product_intelligence_schema_error",
    "PRODUCT_INTELLIGENCE_RESPONSE_TOO_LARGE": "product_intelligence_schema_error",
    "PRODUCT_INTELLIGENCE_UPSTREAM_BAD_REQUEST": "product_intelligence_upstream_client_error",
    "PRODUCT_INTELLIGENCE_UPSTREAM_AUTH_FAILED": "product_intelligence_upstream_client_error",
    "PRODUCT_INTELLIGENCE_NOT_FOUND": "product_intelligence_upstream_client_error",
    "PRODUCT_INTELLIGENCE_UPSTREAM_CLIENT_ERROR": "product_intelligence_upstream_client_error",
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
    info = _ERRORS.get(normalized)
    if info:
        return asdict(info)
    return asdict(ProductIntelligenceErrorInfo(
        normalized, "商品查询失败", "tool_execution", False,
        "请查看本次运行的安全诊断信息。", "系统未能识别具体失败类型。",
    ))


class ProductIntelligenceError(Exception):
    """对 Agent/Trace 安全公开的商品服务故障分类。"""

    def __init__(self, code: str):
        self.code = normalize_product_intelligence_error_code(code) or "product_intelligence_unreachable"
        super().__init__(self.code)


_RETRYABLE_STATUS_CODES = frozenset({502, 503, 504})


def product_intelligence_error_summary(code: str | None) -> str:
    """Trace 使用的短分类，绝不携带 URL、响应正文或异常文本。"""
    mapping = {
        "product_intelligence_timeout": "upstream_timeout",
        "product_intelligence_unreachable": "upstream_unavailable",
        "product_intelligence_upstream_server_error": "upstream_server_error",
        "product_intelligence_schema_error": "invalid_upstream_payload",
        "product_intelligence_upstream_client_error": "upstream_client_error",
    }
    return mapping.get(normalize_product_intelligence_error_code(code) or "", "product_intelligence_error")


def _status_error_code(status: int) -> str:
    if status in {400, 422}:
        return "product_intelligence_upstream_client_error"
    if status in {401, 403}:
        return "product_intelligence_upstream_client_error"
    if status == 404:
        return "product_intelligence_upstream_client_error"
    if status in _RETRYABLE_STATUS_CODES:
        return "product_intelligence_upstream_server_error"
    if 400 <= status < 500:
        return "product_intelligence_upstream_client_error"
    return "product_intelligence_upstream_server_error"


# 仅保留已由当前商品库调查验证过的别名，集中在此处以避免业务代码散落硬编码。
PRODUCT_BRAND_ALIASES = {"wilson": "威尔胜", "威尔胜": "Wilson"}


def normalize_product_query(query: str) -> str:
    """规范化用户检索文本，但候选列表始终保留原始查询。"""
    text = unicodedata.normalize("NFKC", query or "").strip()
    text = re.sub(r"[-_/]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def build_product_search_candidates(query: str) -> list[str]:
    """最多四个有限只读候选；不把 V3 解释为任意特定系列。"""
    original = (query or "").strip()
    normalized = normalize_product_query(original)
    candidates: list[str] = []
    for value in (original, normalized):
        if value and value.casefold() not in {x.casefold() for x in candidates}:
            candidates.append(value)
    tokens = normalized.split()
    for index, token in enumerate(tokens):
        alias = PRODUCT_BRAND_ALIASES.get(token.casefold())
        if alias:
            variant = " ".join([*tokens[:index], alias, *tokens[index + 1:]])
            if variant.casefold() not in {x.casefold() for x in candidates}:
                candidates.append(variant)
    # 去除品牌后的系列/版本候选可兼容上游多词语义；单独 V3 不会走此路径。
    core = [token for token in tokens if token.casefold() not in PRODUCT_BRAND_ALIASES]
    if len(core) >= 2:
        variant = " ".join(core)
        if variant.casefold() not in {x.casefold() for x in candidates}:
            candidates.append(variant)
    return candidates[:4]


def _tokens(value: str) -> list[str]:
    return [token for token in re.findall(r"[\w\u4e00-\u9fff]+", normalize_product_query(value).casefold()) if token]


def _match_score(product: ProductOut, query: str) -> int:
    title = (product.title or "").casefold()
    sku = (product.sku or "").casefold()
    context = " ".join(filter(None, (product.title, product.brand, product.category_path, product.sku))).casefold()
    normalized = normalize_product_query(query).casefold()
    tokens = _tokens(query)
    score = 0
    if normalized and normalized in title:
        score += 1000
    if tokens and all(token in title for token in tokens):
        score += 700
    elif tokens:
        score += sum(40 for token in tokens if token in title)
    if any(token.startswith("v") and token[1:].isdigit() for token in tokens) and "clash" in tokens and "clash" in title and any(token in title for token in tokens if token.startswith("v")):
        score += 250
    if any(token in {"wilson", "威尔胜"} and token in context for token in tokens):
        score += 100
    score += sum(80 for token in tokens if token and token in sku)
    return score


def rank_product_matches(products: list[ProductOut], query: str) -> list[ProductOut]:
    """确定性相关性排序；不以价格、数量影响排序。"""
    indexed = list(enumerate(products))
    return [product for _, product in sorted(indexed, key=lambda item: (-_match_score(item[1], query), item[1].id or "", item[0]))]

class ProductIntelligenceService:
    def __init__(self, base_url: str | None = None, api_key: str | None = None, trust_env: bool | None = None, *, timeout_seconds: int | None = None, retry_policy: str | None = None, max_grounded_products: int | None = None):
        settings = get_settings()
        self.base_url = (base_url if base_url is not None else settings.product_intelligence_base_url).strip().rstrip("/")
        self.api_key = api_key if api_key is not None else settings.product_intelligence_api_key
        self.trust_env = settings.product_intelligence_trust_env if trust_env is None else trust_env
        self.timeout_seconds = min(max(int(timeout_seconds or 8), 1), 120)
        self.sock_read_seconds = min(5, self.timeout_seconds) if timeout_seconds is None else self.timeout_seconds
        self.retry_policy = retry_policy or "transient_once"
        self.max_grounded_products = min(max(int(max_grounded_products or 5), 1), 20)
    def _require_url(self):
        if not self.base_url:
            raise ProductIntelligenceError("product_intelligence_not_configured")
        try:
            parsed = urlsplit(self.base_url)
            valid = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password
            _ = parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise ProductIntelligenceError("product_intelligence_invalid_configuration")
    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self._require_url()
        timeout = aiohttp.ClientTimeout(sock_connect=min(3, self.timeout_seconds), sock_read=self.sock_read_seconds, total=self.timeout_seconds)
        params = {key: value for key, value in (params or {}).items() if value is not None}
        headers = {"X-API-Key": self.api_key} if self.api_key else None
        attempts = 2 if self.retry_policy == "transient_once" else 1
        for attempt in range(attempts):
            try:
                async with aiohttp.ClientSession(timeout=timeout, trust_env=self.trust_env) as client:
                    async with client.get(f"{self.base_url}{path}", params=params, headers=headers, allow_redirects=False) as response:
                        if response.status >= 400:
                            code = _status_error_code(response.status)
                            if response.status in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                                await asyncio.sleep(0.1)
                                continue
                            raise ProductIntelligenceError(code)
                        chunks: list[bytes] = []
                        size = 0
                        async for chunk in response.content.iter_chunked(64 * 1024):
                            size += len(chunk)
                            if size > 2 * 1024 * 1024:
                                raise ProductIntelligenceError("product_intelligence_schema_error")
                            chunks.append(chunk)
                        body = b"".join(chunks)
                        try:
                            return json.loads(body)
                        except (TypeError, ValueError, json.JSONDecodeError):
                            raise ProductIntelligenceError("product_intelligence_schema_error")
            except ProductIntelligenceError:
                raise
            except asyncio.TimeoutError:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.1)
                    continue
                raise ProductIntelligenceError("product_intelligence_timeout")
            except aiohttp.ClientError:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.1)
                    continue
                raise ProductIntelligenceError("product_intelligence_unreachable")
        raise ProductIntelligenceError("product_intelligence_unreachable")
    @staticmethod
    def _text(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, list):
            return " / ".join(str(item) for item in value if item is not None) or None
        if isinstance(value, dict):
            return None
        return str(value)
    @classmethod
    def _product(cls, raw: dict[str, Any]) -> ProductOut:
        return ProductOut(id=str(raw.get("id") or raw.get("product_id") or raw.get("pid") or ""), title=cls._text(raw.get("fullname") or raw.get("pname") or raw.get("name")) or "", brand=cls._text(raw.get("brandname")), sku=cls._text(raw.get("usercode")), category_id=str(raw["typeid"]) if raw.get("typeid") is not None else None, category_path=cls._text(raw.get("matched_category_path")), reference_price=raw.get("recprice"), reported_quantity=raw.get("qty"), image_url=cls._text(raw.get("image_url") or raw.get("image")), specification=cls._text(raw.get("specification")), updated_at=cls._text(raw.get("updated_at")), collected_at=cls._text(raw.get("collected_at")))
    @classmethod
    def _category(cls, raw: dict[str, Any]) -> CategoryOut:
        children = raw.get("children") if isinstance(raw.get("children"), list) else []
        return CategoryOut(id=str(raw.get("id") or raw.get("data_id") or raw.get("typeid") or ""), type_id=str(raw.get("typeid")) if raw.get("typeid") is not None else None, name=cls._text(raw.get("name") or raw.get("typename") or raw.get("fullname") or raw.get("text")) or "", path=cls._text(raw.get("path")), parent_id=str(raw.get("parent_id") or raw.get("parid")) if raw.get("parent_id") is not None or raw.get("parid") is not None else None, level=raw.get("level"), direct_product_count=raw.get("direct_product_count"), subtree_product_count=raw.get("subtree_product_count"), children=[cls._category(x) for x in children if isinstance(x, dict)], updated_at=cls._text(raw.get("updated_at") or raw.get("collected_at")))
    async def health(self): return await self._get("/api/health")
    async def category_tree(self):
        raw = await self._get("/api/categories/tree"); rows = raw.get("items", raw.get("data", raw)) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            raise ProductIntelligenceError("product_intelligence_schema_error")
        return [self._category(x) for x in rows if isinstance(x, dict)]
    async def category(self, category_id: str):
        raw = await self._get(f"/api/categories/{category_id}")
        if not isinstance(raw, dict):
            raise ProductIntelligenceError("product_intelligence_schema_error")
        return self._category(raw.get("data", raw))
    async def _search_candidate(self, payload: ProductSearchInput, query: str) -> list[ProductOut]:
        raw = await self._get("/api/products", {"q": query, "query": query, "brand": payload.brand, "category_id": payload.category_id, "include_children": str(payload.include_children).lower(), "limit": min(payload.page_size, 20)})
        rows = raw.get("items", raw.get("data", raw)) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            raise ProductIntelligenceError("product_intelligence_schema_error")
        return [self._product(x) for x in rows if isinstance(x, dict)]

    async def search(self, payload: ProductSearchInput):
        candidates = build_product_search_candidates(payload.query)
        merged: list[ProductOut] = []
        seen: set[str] = set()
        # 所有候选共用单次工具 8 秒总超时，不把候选数量放大成上游等待时间。
        try:
            async with asyncio.timeout(self.timeout_seconds):
                for candidate in candidates:
                    for product in await self._search_candidate(payload, candidate):
                        key = product.id or f"{product.title}\x1f{product.sku or ''}"
                        if key not in seen:
                            seen.add(key)
                            merged.append(product)
        except TimeoutError:
            if not merged:
                raise ProductIntelligenceError("product_intelligence_timeout")
        return rank_product_matches(merged, payload.query)[:self.max_grounded_products]
    async def product(self, product_id: str):
        raw = await self._get(f"/api/products/{product_id}")
        if not isinstance(raw, dict):
            raise ProductIntelligenceError("product_intelligence_schema_error")
        return self._product(raw.get("data", raw))

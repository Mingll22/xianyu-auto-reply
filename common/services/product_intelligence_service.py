"""固定上游地址的只读商品 BFF 核心，可由 API 与 Agent 直接复用。"""
from __future__ import annotations
import asyncio
import json
import re
import unicodedata
from typing import Any
import aiohttp
from common.core.config import get_settings
from common.schemas.product_intelligence import CategoryOut, ProductOut, ProductSearchInput

class ProductIntelligenceError(Exception):
    def __init__(self, code: str): self.code = code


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
    def __init__(self, base_url: str | None = None): self.base_url = (base_url if base_url is not None else get_settings().product_intelligence_base_url).rstrip("/")
    def _require_url(self):
        if not self.base_url: raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_NOT_CONFIGURED")
    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self._require_url(); timeout = aiohttp.ClientTimeout(sock_connect=3, total=8)
        params = {key: value for key, value in (params or {}).items() if value is not None}
        for attempt in range(2):
            try:
                async with aiohttp.ClientSession(timeout=timeout) as client:
                    async with client.get(f"{self.base_url}{path}", params=params, allow_redirects=False) as response:
                        if response.status >= 400: raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_UPSTREAM_ERROR")
                        chunks: list[bytes] = []
                        size = 0
                        async for chunk in response.content.iter_chunked(64 * 1024):
                            size += len(chunk)
                            if size > 2 * 1024 * 1024:
                                raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_RESPONSE_TOO_LARGE")
                            chunks.append(chunk)
                        body = b"".join(chunks)
                        # 已读取响应体以实施 2 MiB 上限；直接从同一字节串解析，
                        # 不再二次读取 aiohttp response 流。
                        try: return json.loads(body)
                        except Exception: raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_INVALID_RESPONSE")
            except ProductIntelligenceError: raise
            except asyncio.TimeoutError:
                if attempt: raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_TIMEOUT")
            except aiohttp.ClientError:
                if attempt: raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_UNAVAILABLE")
        raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_UNAVAILABLE")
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
        return [self._category(x) for x in (rows if isinstance(rows, list) else [])]
    async def category(self, category_id: str):
        raw = await self._get(f"/api/categories/{category_id}"); return self._category(raw.get("data", raw) if isinstance(raw, dict) else {})
    async def _search_candidate(self, payload: ProductSearchInput, query: str) -> list[ProductOut]:
        raw = await self._get("/api/products", {"q": query, "query": query, "brand": payload.brand, "category_id": payload.category_id, "include_children": str(payload.include_children).lower(), "limit": min(payload.page_size, 20)})
        rows = raw.get("items", raw.get("data", raw)) if isinstance(raw, dict) else raw
        return [self._product(x) for x in (rows if isinstance(rows, list) else []) if isinstance(x, dict)]

    async def search(self, payload: ProductSearchInput):
        candidates = build_product_search_candidates(payload.query)
        merged: list[ProductOut] = []
        seen: set[str] = set()
        # 所有候选共用单次工具 8 秒总超时，不把候选数量放大成上游等待时间。
        try:
            async with asyncio.timeout(8):
                for candidate in candidates:
                    for product in await self._search_candidate(payload, candidate):
                        key = product.id or f"{product.title}\x1f{product.sku or ''}"
                        if key not in seen:
                            seen.add(key)
                            merged.append(product)
        except TimeoutError:
            if not merged:
                raise ProductIntelligenceError("PRODUCT_INTELLIGENCE_TIMEOUT")
        return rank_product_matches(merged, payload.query)[:20]
    async def product(self, product_id: str):
        raw = await self._get(f"/api/products/{product_id}"); return self._product(raw.get("data", raw) if isinstance(raw, dict) else {})

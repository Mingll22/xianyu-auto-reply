"""固定上游地址的只读商品 BFF 核心，可由 API 与 Agent 直接复用。"""
from __future__ import annotations
import asyncio
import json
from typing import Any
import aiohttp
from common.core.config import get_settings
from common.schemas.product_intelligence import CategoryOut, ProductOut, ProductSearchInput

class ProductIntelligenceError(Exception):
    def __init__(self, code: str): self.code = code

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
    async def search(self, payload: ProductSearchInput):
        raw = await self._get("/api/products", {"q": payload.query, "query": payload.query, "brand": payload.brand, "category_id": payload.category_id, "include_children": str(payload.include_children).lower(), "limit": min(payload.page_size, 20)})
        rows = raw.get("items", raw.get("data", raw)) if isinstance(raw, dict) else raw
        return [self._product(x) for x in (rows if isinstance(rows, list) else []) if isinstance(x, dict)][:20]
    async def product(self, product_id: str):
        raw = await self._get(f"/api/products/{product_id}"); return self._product(raw.get("data", raw) if isinstance(raw, dict) else {})

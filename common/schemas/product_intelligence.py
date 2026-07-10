"""严格的商品情报输入/输出契约；绝不暴露上游原文。"""
from __future__ import annotations
from typing import Any
from pydantic import BaseModel, ConfigDict, Field

class StrictModel(BaseModel): model_config = ConfigDict(extra="forbid")
class ProductSearchInput(StrictModel):
    query: str = Field(min_length=1, max_length=100)
    brand: str | None = Field(default=None, max_length=100)
    category_id: str | None = Field(default=None, max_length=64)
    include_children: bool = True
    page_size: int = Field(default=5, ge=1, le=20)
class ProductOut(StrictModel):
    id: str; title: str; brand: str | None = None; sku: str | None = None; category_id: str | None = None
    category_path: str | None = None; reference_price: Any | None = None; reference_price_source: str = "recprice"
    reported_quantity: Any | None = None; image_url: str | None = None; specification: str | None = None
    updated_at: str | None = None; collected_at: str | None = None
class CategoryOut(StrictModel):
    id: str; type_id: str | None = None; name: str; path: str | None = None; parent_id: str | None = None
    level: int | None = None; direct_product_count: int | None = None; subtree_product_count: int | None = None
    children: list["CategoryOut"] = Field(default_factory=list); updated_at: str | None = None
class ProductSearchResponse(StrictModel): items: list[ProductOut]

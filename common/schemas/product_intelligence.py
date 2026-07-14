"""商品情报 DTO 分层。

上游响应只在 adapter 内以 ``dict`` 短暂存在；本模块不定义任何价格、成本、
库存数字或 URL 字段，避免一个 DTO 被同时用于上游解析、模型上下文和 Debug。
"""
from __future__ import annotations

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ProductSearchInput(StrictModel):
    query: str = Field(default="", max_length=100)
    brand: str | None = Field(default=None, max_length=100)
    category_id: str | None = Field(default=None, max_length=64)
    category_re: str | None = Field(default=None, max_length=100)
    usercode: str | None = Field(default=None, max_length=200)
    fullname: str | None = Field(default=None, max_length=500)
    include_children: bool = True
    only_in_stock: bool = False
    only_updated: bool = False
    updated_after: str | None = Field(default=None, max_length=100)
    sort: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=5, ge=1, le=10, validation_alias=AliasChoices("limit", "page_size"))
    offset: int = Field(default=0, ge=0, le=100_000)

    @property
    def page_size(self) -> int:  # historical test-only callers; output always uses limit.
        return self.limit


class InternalProductFacts(StrictModel):
    """Server-internal non-commercial facts parsed from a raw upstream row."""

    product_id: str = Field(min_length=1, max_length=64, validation_alias=AliasChoices("product_id", "id"))
    title: str = Field(min_length=1, max_length=500)
    brand: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=200)
    sku: str | None = Field(default=None, max_length=200)
    model_or_sku: str | None = Field(default=None, max_length=200, validation_alias=AliasChoices("model_or_sku", "sku"))
    category_id: str | None = Field(default=None, max_length=64)
    category_name: str | None = Field(default=None, max_length=200)
    category_path: str | None = Field(default=None, max_length=500)
    specification: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=1000)
    image_available: bool = False
    availability_state: str = Field(default="unknown", pattern="^(in_stock|out_of_stock|recorded|unknown)$")
    updated_at: str | None = Field(default=None, max_length=100)

    @property
    def id(self) -> str:  # narrow compatibility for ranking code.
        return self.product_id

class ModelSafeProduct(StrictModel):
    product_id: str
    title: str
    brand: str | None = None
    model: str | None = None
    sku: str | None = None
    model_or_sku: str | None = None
    category_id: str | None = None
    category_name: str | None = None
    category_path: str | None = None
    availability_state: str = "unknown"
    image_available: bool = False
    updated_at: str | None = None


class ModelSafeProductDetail(ModelSafeProduct):
    specification: str | None = None
    description: str | None = None


class ModelSafeCategory(StrictModel):
    category_id: str
    category_name: str
    path: str | None = None
    parent_id: str | None = None
    level: int
    child_count: int = Field(ge=0)


class ModelSafeCategoryPage(StrictModel):
    items: list[ModelSafeCategory] = Field(max_length=50)
    next_cursor: str | None = None
    truncated: bool


class ModelSafeProductSearchPage(StrictModel):
    items: list[ModelSafeProduct] = Field(max_length=10)
    next_cursor: str | None = None
    total_relation: str


class ModelSafeProductDetailResponse(StrictModel):
    item: ModelSafeProductDetail


class DebugSafeProduct(ModelSafeProduct):
    """Kept separate to make Debug's security boundary explicit."""


class DebugSafeProductDetail(ModelSafeProductDetail):
    """Kept separate to make Debug's security boundary explicit."""


# Compatibility name for existing ranking/unit-test imports. It deliberately has
# the internal-fact shape, never the old reference_price/reported_quantity fields.
ProductOut = InternalProductFacts


class CategoryOut(StrictModel):
    id: str
    type_id: str | None = None
    name: str
    path: str | None = None
    parent_id: str | None = None
    level: int | None = None
    direct_product_count: int | None = None
    subtree_product_count: int | None = None
    children: list["CategoryOut"] = Field(default_factory=list)
    updated_at: str | None = None


class ProductSearchResponse(StrictModel):
    items: list[ModelSafeProduct]


class AdminSafeProduct(ModelSafeProductDetail):
    """Admin catalog projection; still excludes prices, quantities and URLs."""


class AdminSafeProductPage(StrictModel):
    items: list[AdminSafeProduct]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)
    has_more: bool

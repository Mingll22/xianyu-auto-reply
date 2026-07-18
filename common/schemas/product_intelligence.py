"""商品情报 DTO 分层。

上游响应只在 adapter 内以 ``dict`` 短暂存在。库存数量与单位是可配置的
对客商品事实；批发价仍只作为定价引擎输入，不能冒充最终销售价。
"""
from __future__ import annotations

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class ProductCategorySemantics(BaseModel):
    display_name: str
    category_path: str | None = None
    primary_category: str | None = None
    secondary_category: str | None = None


def derive_category_semantics(*, display_name: str, matched_category_path_compact: str | list[str] | None) -> ProductCategorySemantics:
    if isinstance(matched_category_path_compact, str):
        parts = [part.strip() for part in matched_category_path_compact.split("/") if part.strip()]
    else:
        parts = [str(part).strip() for part in (matched_category_path_compact or []) if str(part).strip()]
    return ProductCategorySemantics(
        display_name=str(display_name or "").strip(),
        category_path=" / ".join(parts) or None,
        primary_category=parts[0] if parts else None,
        secondary_category=parts[1] if len(parts) > 1 else None,
    )


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ProductSearchInput(StrictModel):
    query: str = Field(default="", max_length=100, description="买家提供的商品名称、型号或关键词，不得自行补全品牌")
    brand: str | None = Field(default=None, max_length=100, description="可选品牌过滤；只有上下文已有明确品牌事实时使用")
    category_id: str | None = Field(default=None, max_length=64, description="分类树的稳定分类 ID")
    category_re: str | None = Field(default=None, max_length=100, description="分类名称文本过滤")
    usercode: str | None = Field(default=None, max_length=200, description="完整或部分 SKU/usercode")
    fullname: str | None = Field(default=None, max_length=500, description="完整商品名称过滤")
    include_children: bool = Field(default=True, description="选择父分类时是否包含子分类")
    only_in_stock: bool = Field(default=False, description="仅返回上游明确标记可用的商品")
    only_updated: bool = False
    updated_after: str | None = Field(default=None, max_length=100)
    sort: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=5, ge=1, le=100, validation_alias=AliasChoices("limit", "page_size"))
    offset: int = Field(default=0, ge=0, le=100_000)

    @property
    def page_size(self) -> int:  # historical test-only callers; output always uses limit.
        return self.limit


class InternalProductFacts(StrictModel):
    """Server-internal mapped product facts parsed from a raw upstream row."""

    product_id: str = Field(min_length=1, max_length=64, validation_alias=AliasChoices("product_id", "id"))
    title: str = Field(min_length=1, max_length=500)
    display_name: str | None = Field(default=None, max_length=500)
    brand: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=200)
    sku: str | None = Field(default=None, max_length=200)
    model_or_sku: str | None = Field(default=None, max_length=200, validation_alias=AliasChoices("model_or_sku", "sku"))
    category_id: str | None = Field(default=None, max_length=64)
    category_name: str | None = Field(default=None, max_length=200)
    category_path: str | None = Field(default=None, max_length=500)
    primary_category: str | None = Field(default=None, max_length=200)
    secondary_category: str | None = Field(default=None, max_length=200)
    specification: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=1000)
    image_available: bool = False
    availability_state: str = Field(default="unknown", pattern="^(in_stock|out_of_stock|recorded|unknown)$")
    stock_quantity: float | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=40)
    updated_at: str | None = Field(default=None, max_length=100)

    @property
    def id(self) -> str:  # narrow compatibility for ranking code.
        return self.product_id

class ModelSafeProduct(StrictModel):
    product_id: str = Field(description="商品数据源中的稳定 Product ID")
    title: str = Field(description="兼容字段；等同于完整商品名称")
    display_name: str | None = Field(default=None, description="模型应优先使用的完整商品名称")
    brand: str | None = Field(default=None, description="兼容字段；为空时不得猜测品牌")
    model: str | None = Field(default=None, description="兼容字段；为空时以完整商品名为准")
    sku: str | None = Field(default=None, description="商品 SKU/usercode")
    model_or_sku: str | None = Field(default=None, description="兼容的型号或 SKU 摘要")
    category_id: str | None = Field(default=None, description="稳定分类 ID")
    category_name: str | None = Field(default=None, description="当前分类名称")
    category_path: str | None = Field(default=None, description="从 matched_category_path_compact 派生的完整分类路径")
    primary_category: str | None = Field(default=None, description="完整分类路径的一级分类")
    secondary_category: str | None = Field(default=None, description="完整分类路径的二级分类")
    availability_state: str = Field(default="unknown", description="根据已映射库存事实派生的可用性状态")
    stock_quantity: float | None = Field(default=None, ge=0, description="当前数据源映射的库存数量")
    unit: str | None = Field(default=None, max_length=40, description="库存单位")
    image_available: bool = Field(default=False, description="是否存在可用图片，不返回图片 URL")
    updated_at: str | None = Field(default=None, description="商品事实最近更新时间")


class ModelSafeProductDetail(ModelSafeProduct):
    specification: str | None = Field(default=None, description="允许模型可见的安全规格摘要")
    description: str | None = Field(default=None, description="允许模型可见的安全详情摘要")


class ModelSafeCategory(StrictModel):
    category_id: str = Field(description="稳定分类 ID")
    category_name: str = Field(description="分类显示名称")
    path: str | None = Field(default=None, description="完整分类路径")
    parent_id: str | None = Field(default=None, description="父分类 ID；根节点为空")
    level: int = Field(description="分类层级")
    child_count: int = Field(ge=0, description="直接子分类数量")


class ModelSafeCategoryPage(StrictModel):
    items: list[ModelSafeCategory] = Field(max_length=50, description="安全分类记录")
    next_cursor: str | None = Field(default=None, description="下一页安全游标")
    truncated: bool = Field(description="结果是否因边界限制而截断")


class ModelSafeProductSearchPage(StrictModel):
    items: list[ModelSafeProduct] = Field(max_length=10, description="商品候选，可包含已启用映射的库存数量；不包含批发成本")
    next_cursor: str | None = Field(default=None, description="下一页安全游标")
    total_relation: str = Field(description="返回数量与完整结果集的关系")


class ModelSafeProductDetailResponse(StrictModel):
    item: ModelSafeProductDetail = Field(description="已验证 Product ID 对应的安全商品详情")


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
    """Owner-admin catalog projection; never enters model or Debug tool DTOs."""

    stock_quantity: float | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=40)
    wholesale_price_yuan: str | None = Field(default=None, pattern=r"^\d+(?:\.\d{2})?$")


class AdminSafeProductPage(StrictModel):
    items: list[AdminSafeProduct]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)
    has_more: bool

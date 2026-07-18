"""OpenAPI-only response contracts for the product data source APIs.

They document the stable integration surface without filtering the richer
owner-facing dictionaries returned by the existing management website.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class CategoryItemOpenAPI(BaseModel):
    typeid: str = Field(description="原始分类 ID")
    text: str = Field(description="分类名称")
    path: str | None = Field(default=None, description="分类完整路径")
    partypeid: str | None = Field(default=None, description="父分类 ID")
    level: int | None = Field(default=None, description="分类层级")
    direct_product_count: int = Field(default=0, description="当前分类直接商品数")
    subtree_product_count: int = Field(default=0, description="当前分类及后代商品总数")
    children: list["CategoryItemOpenAPI"] = Field(default_factory=list, description="子分类节点")


class CategoryTreeOpenAPI(BaseModel):
    configured_category_re: str = Field(description="当前配置的分类筛选表达式")
    scope: str = Field(description="查询范围：configured 或 all")
    items: list[CategoryItemOpenAPI] = Field(description="分类树根节点")
    total: int = Field(description="当前范围分类节点总数")
    all_total: int = Field(description="全部分类节点总数")


class ProductItemOpenAPI(BaseModel):
    product_key: str | None = Field(default=None, description="采集站内部稳定商品键")
    id: str = Field(description="商品 ID")
    fullname: str = Field(description="商品完整名称")
    name: str | None = Field(default=None, description="商品简称")
    pname: str | None = Field(default=None, description="商品父级名称")
    namepy: str | None = Field(default=None, description="商品名称拼音")
    brandname: str | None = Field(default=None, description="品牌名称")
    ucode: str | None = Field(default=None, description="上游商品编码")
    usercode: str | None = Field(default=None, description="商品编码或 SKU")
    typeid: str | None = Field(default=None, description="商品分类 ID")
    type: str | None = Field(default=None, description="商品类型")
    area: str | None = Field(default=None, description="商品区域")
    barcode: str | None = Field(default=None, description="条码")
    fullbarcode: str | None = Field(default=None, description="完整条码")
    matched_category_path_display: list[str] = Field(default_factory=list, description="匹配到的可读分类路径")
    matched_category_path: list[list[str]] = Field(default_factory=list, description="原始匹配分类路径")
    matched_category_path_compact: list[str] = Field(default_factory=list, description="压缩后的分类路径")
    matched_category_text: list[str] = Field(default_factory=list, description="匹配分类文本")
    matched_category_text_display: list[str] = Field(default_factory=list, description="可读匹配分类文本")
    matched_category_typeids: list[str] = Field(default_factory=list, description="匹配分类 ID 列表")
    standard: str | None = Field(default=None, description="规格描述")
    pic_url: str | None = Field(default=None, description="商品图片地址")
    preprice: float | None = Field(default=None, description="批发价格；销售策略成本加成的默认基准字段")
    preprice2: float | None = Field(default=None, description="预设价格 2")
    preprice3: float | None = Field(default=None, description="预设价格 3")
    preprice4: float | None = Field(default=None, description="预设价格 4")
    preprice5: float | None = Field(default=None, description="预设价格 5")
    preprice6: float | None = Field(default=None, description="预设价格 6")
    preprice_6: float | None = Field(default=None, description="预设价格字段 6")
    preprice_7: float | None = Field(default=None, description="预设价格字段 7")
    preprice_8: float | None = Field(default=None, description="预设价格字段 8")
    preprice_9: float | None = Field(default=None, description="预设价格字段 9")
    preprice_10: float | None = Field(default=None, description="预设价格字段 10")
    minprice: float | None = Field(default=None, description="上游最低价格")
    recprice: float | None = Field(default=None, description="参考成本价")
    recpricebase: float | None = Field(default=None, description="参考成本基价")
    costprice: float | None = Field(default=None, description="商品成本")
    dprecprice: float | None = Field(default=None, description="最近折后进价")
    grossprofit: float | None = Field(default=None, description="上游毛利数据")
    retailprice: float | None = Field(default=None, description="上游零售价")
    qty: float | None = Field(default=None, description="库存数量")
    qtyshow: float | None = Field(default=None, description="展示库存数量")
    lockqty: float | None = Field(default=None, description="锁定库存数量")
    surpqty: float | None = Field(default=None, description="剩余库存数量")
    saleqty: float | None = Field(default=None, description="已售数量")
    ptypeunit: str | None = Field(default=None, description="库存单位")
    unit1: str | None = Field(default=None, description="备用库存单位")
    urate: float | None = Field(default=None, description="换算比率")
    isstop: int | None = Field(default=None, description="是否停用")
    isclass: int | None = Field(default=None, description="是否分类节点")
    sonnum: int | None = Field(default=None, description="子节点数量")
    parid: str | None = Field(default=None, description="父记录 ID")
    partypeid: str | None = Field(default=None, description="父分类 ID")
    leveal: str | None = Field(default=None, description="上游层级字段")
    comment: str | None = Field(default=None, description="商品公开备注")
    ptypecomment: str | None = Field(default=None, description="商品类型公开说明")
    modifiedtime_ms: int | None = Field(default=None, description="上游最后修改时间戳")
    modifiedtime_iso: str | None = Field(default=None, description="上游最后修改时间")
    modifiedtime_display: str | None = Field(default=None, description="可读上游修改时间")
    source_modifiedtime_ms: int | None = Field(default=None, description="来源修改时间戳")
    source_modifiedtime_iso: str | None = Field(default=None, description="来源修改时间")
    source_modifiedtime_display: str | None = Field(default=None, description="可读来源修改时间")
    collected_at: str | None = Field(default=None, description="采集时间")
    collected_at_display: str | None = Field(default=None, description="可读采集时间")
    created_at: str | None = Field(default=None, description="记录创建时间")
    updated_at: str | None = Field(default=None, description="记录更新时间")
    updated_at_display: str | None = Field(default=None, description="可读记录更新时间")
    first_seen_at: str | None = Field(default=None, description="首次采集时间")
    first_seen_at_display: str | None = Field(default=None, description="可读首次采集时间")
    last_seen_at: str | None = Field(default=None, description="最近采集时间")
    last_seen_at_display: str | None = Field(default=None, description="可读最近采集时间")
    is_recently_updated: bool = Field(default=False, description="是否最近更新")
    data_state: str | None = Field(default=None, description="数据新鲜度状态")


class ProductPageOpenAPI(BaseModel):
    items: list[ProductItemOpenAPI] = Field(description="当前页商品")
    total: int = Field(description="匹配商品总数")
    limit: int = Field(description="分页大小")
    offset: int = Field(description="分页偏移")
    current_page: int = Field(description="当前页码")
    total_pages: int = Field(description="总页数")
    has_prev: bool = Field(description="是否有上一页")
    has_next: bool = Field(description="是否有下一页")
    last_collect_at: str | None = Field(default=None, description="最近采集时间")
    last_collect_at_display: str | None = Field(default=None, description="可读最近采集时间")
    data_freshness_seconds: int | None = Field(default=None, description="数据新鲜度秒数")
    price_display: dict = Field(default_factory=dict, description="价格字段显示配置")
    field_labels: dict[str, str] = Field(default_factory=dict, description="原始字段显示名称")
    only_updated: bool = Field(default=False, description="是否仅返回更新商品")


class ProductDetailOpenAPI(ProductItemOpenAPI):
    pass

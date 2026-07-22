"""Versioned, safe Product Intelligence tool registry.

This is the single source of truth for Provider schema, Runtime dispatch and
Debug-safe projections.  Handlers accept only resolved-user configuration and
return DTO allowlists; upstream objects never cross this module boundary.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable, Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from common.schemas.product_intelligence import (
    CategoryOut,
    DebugSafeProduct,
    DebugSafeProductDetail,
    InternalProductFacts,
    ModelSafeProduct,
    ModelSafeProductDetail,
    ModelSafeCategoryPage,
    ModelSafeProductDetailResponse,
    ModelSafeProductSearchPage,
    ProductSearchInput,
)
from common.services.product_intelligence_service import ProductIntelligenceError
from common.agent.pricing import PRICING_ERROR_CODES, PricingError, PublicQuoteDTO


PRODUCT_FORBIDDEN_FIELDS = frozenset({
    "preprice", "preprice2", "preprice3", "preprice4", "preprice5", "preprice6",
    "preprice_6", "preprice_7", "preprice_8", "preprice_9", "preprice_10",
    "retailprice", "minprice", "recprice", "recpricebase", "costprice", "dprecprice",
    "grossprofit", "wholesale_price", "cost_price", "minimum_price", "reference_price",
    "profit", "margin",
})
_CANONICAL_FORBIDDEN_FIELDS = frozenset(
    re.sub(r"[^a-z0-9]+", "", field.casefold()) for field in PRODUCT_FORBIDDEN_FIELDS
)
_ERROR_CODES = ("product_not_configured", "product_unavailable", "product_timeout", "product_schema_invalid", "product_not_found", "product_stale", "invalid_cursor", "tool_argument_invalid", "tool_search_argument_grounding_failed", "tool_argument_grounding_failed", "tool_not_allowed", "source_not_configured", "source_disabled", "source_not_allowed", "source_ssrf_blocked", "source_timeout", "source_unavailable", "source_auth_failed", "source_response_too_large", "source_schema_invalid", "source_mapping_invalid")
_HISTORICAL_TOOL_ALIASES = {
    "list_categories": "product.list_categories",
    "list_product_categories": "product.list_categories",
    "search_products": "product.search_products",
    "search_products_by_category": "product.search_products",
    "get_product_detail": "product.get_product_detail",
}
# OpenAI-compatible providers such as DeepSeek restrict function names to
# alphanumerics, underscores and dashes. The public v1 contracts deliberately
# use dotted names, so translate only at the provider protocol boundary.
_PROVIDER_TOOL_NAMES = {
    "product.list_categories": "product_list_categories",
    "product.search_products": "product_search_products",
    "product.get_product_detail": "product_get_product_detail",
    "pricing.propose_quote": "pricing_propose_quote",
}
_STABLE_TOOL_NAMES_BY_PROVIDER = {provider: stable for stable, provider in _PROVIDER_TOOL_NAMES.items()}

# Stable product tools expose platform-facing names while ProductSourceRouter
# consumes adapter-facing names.  Keep the only intentional rename (the opaque
# provider cursor is decoded to an upstream offset) in this single contract.
PRODUCT_TOOL_INPUT_ADAPTER_FIELDS: dict[str, dict[str, str]] = {
    "product.list_categories": {
        "query": "query",
    },
    "product.search_products": {
        "query": "query",
        "brand": "brand",
        "category_id": "category_id",
        "category_re": "category_re",
        "usercode": "usercode",
        "fullname": "fullname",
        "include_children": "include_children",
        "only_in_stock": "only_in_stock",
        "only_updated": "only_updated",
        "updated_after": "updated_after",
        "sort": "sort",
        "cursor": "offset",
        "limit": "limit",
    },
    "product.get_product_detail": {
        "product_id": "product_id",
    },
}

# Product Source mappings use adapter-facing field names. Stable tools expose
# platform-facing names. Every relationship, including intentionally derived
# safe fields such as numeric stock -> availability_state, is declared here so
# no adapter or DTO can silently expand one mapped field into unrelated output.
PRODUCT_TOOL_OUTPUT_ADAPTER_TO_PLATFORM_FIELDS: dict[str, dict[str, str]] = {
    "product.list_categories": {
        "category_id": "category_id",
        "name": "category_name",
        "path": "path",
        "parent_id": "parent_id",
        "level": "level",
        "child_count": "child_count",
    },
    "product.search_products": {
        "product_id": "product_id",
        "title": "title",
        "display_name": "display_name",
        "brand": "brand",
        "model": "model",
        "sku": "sku",
        "model_or_sku": "model_or_sku",
        "category_id": "category_id",
        "category_name": "category_name",
        "category_path": "category_path",
        "primary_category": "primary_category",
        "secondary_category": "secondary_category",
        "stock_quantity": "availability_state",
        "availability_state": "availability_state",
        "image_available": "image_available",
        "updated_at": "updated_at",
    },
    "product.get_product_detail": {
        "product_id": "product_id",
        "title": "title",
        "display_name": "display_name",
        "brand": "brand",
        "model": "model",
        "sku": "sku",
        "model_or_sku": "model_or_sku",
        "category_id": "category_id",
        "category_name": "category_name",
        "category_path": "category_path",
        "primary_category": "primary_category",
        "secondary_category": "secondary_category",
        "stock_quantity": "availability_state",
        "availability_state": "availability_state",
        "image_available": "image_available",
        "updated_at": "updated_at",
        "specification": "specification",
        "description": "description",
    },
}


@dataclass(frozen=True)
class ProductToolFieldContract:
    input_fields: frozenset[str]
    output_fields: frozenset[str]


@dataclass(frozen=True)
class ProductToolOutputProjection:
    container: str
    top_level_fields: frozenset[str]


PRODUCT_TOOL_OUTPUT_PROJECTIONS: dict[str, ProductToolOutputProjection] = {
    "product.list_categories": ProductToolOutputProjection(
        container="items",
        top_level_fields=frozenset({"next_cursor", "truncated"}),
    ),
    "product.search_products": ProductToolOutputProjection(
        container="items",
        top_level_fields=frozenset({"next_cursor", "total_relation"}),
    ),
    "product.get_product_detail": ProductToolOutputProjection(
        container="item",
        top_level_fields=frozenset(),
    ),
}


def product_tool_platform_input_name(tool_name: str, adapter_name: object) -> str | None:
    value = str(adapter_name or "").strip()
    return next((
        platform_name
        for platform_name, mapped_adapter_name in PRODUCT_TOOL_INPUT_ADAPTER_FIELDS.get(tool_name, {}).items()
        if mapped_adapter_name == value
    ), None)


def product_tool_adapter_input_name(tool_name: str, platform_name: object) -> str | None:
    return PRODUCT_TOOL_INPUT_ADAPTER_FIELDS.get(tool_name, {}).get(str(platform_name or "").strip())


def product_tool_platform_input_fields(tool_name: str, adapter_fields: Iterable[object]) -> frozenset[str]:
    resolved = {
        platform_name
        for adapter_name in adapter_fields
        if (platform_name := product_tool_platform_input_name(tool_name, adapter_name)) is not None
    }
    return frozenset(resolved)


def product_tool_platform_output_name(tool_name: str, adapter_name: object) -> str | None:
    return PRODUCT_TOOL_OUTPUT_ADAPTER_TO_PLATFORM_FIELDS.get(tool_name, {}).get(
        str(adapter_name or "").strip()
    )


def product_tool_adapter_output_name(tool_name: str, platform_name: object) -> str | None:
    value = str(platform_name or "").strip()
    matches = [
        adapter_name
        for adapter_name, mapped_platform_name in PRODUCT_TOOL_OUTPUT_ADAPTER_TO_PLATFORM_FIELDS.get(tool_name, {}).items()
        if mapped_platform_name == value
    ]
    if value == "availability_state" and "stock_quantity" in matches:
        return "stock_quantity"
    return matches[0] if matches else None


def product_tool_platform_output_fields(tool_name: str, adapter_fields: Iterable[object]) -> frozenset[str]:
    resolved = {
        platform_name
        for adapter_name in adapter_fields
        if (platform_name := product_tool_platform_output_name(tool_name, adapter_name)) is not None
    }
    # ``model_or_sku`` was the original compatibility name for upstream
    # ``usercode``.  SKU is the canonical public meaning now; exposing both
    # names is a bounded semantic alias, not an expansion to a new source field.
    if resolved.intersection({"sku", "model_or_sku"}):
        resolved.update({"sku", "model_or_sku"})
    return frozenset(resolved)


def product_tool_field_contract(
    tool_name: str,
    *,
    adapter_input_fields: Iterable[object],
    adapter_output_fields: Iterable[object],
) -> ProductToolFieldContract:
    return ProductToolFieldContract(
        input_fields=product_tool_platform_input_fields(tool_name, adapter_input_fields),
        output_fields=product_tool_platform_output_fields(tool_name, adapter_output_fields),
    )


def project_product_tool_output(
    tool_name: str,
    payload: dict[str, Any],
    mapped_fields: Iterable[str],
) -> dict[str, Any]:
    projection = PRODUCT_TOOL_OUTPUT_PROJECTIONS.get(tool_name)
    if projection is None:
        return payload
    allowed_item_fields = set(mapped_fields)
    container_value = payload.get(projection.container)
    if projection.container == "items":
        projected_container = [
            {key: value for key, value in row.items() if key in allowed_item_fields}
            for row in container_value or []
            if isinstance(row, dict)
        ]
    else:
        projected_container = {
            key: value for key, value in (container_value or {}).items()
            if key in allowed_item_fields
        } if isinstance(container_value, dict) else {}
    return {
        projection.container: projected_container,
        **{
            key: value for key, value in payload.items()
            if key in projection.top_level_fields
        },
    }
_HISTORICAL_TITLE_SENSITIVE = re.compile(
    r"(?:¥|￥|(?:原|售|参考|批发|成本|最低)?价(?:格)?|批发|成本|毛利|利润(?:率)?|"
    r"recprice|preprice|costprice|wholesale|minimum[ _-]?price|reference[ _-]?price|profit|margin)",
    re.IGNORECASE,
)
_HISTORICAL_CURRENCY = re.compile(r"(?:¥|￥|\d+(?:[.,]\d+)?\s*(?:元|块))", re.IGNORECASE)
_HISTORICAL_MESSAGE_SENSITIVE = re.compile(
    r"(?:recprice|preprice|reference[ _-]?price|cost(?:price)?|wholesale|minimum[ _-]?price|"
    r"profit|margin|成本(?:价)?|批发|最低价|毛利|利润(?:率)?|参考(?:价格|价))",
    re.IGNORECASE,
)
_HISTORICAL_NUMERIC_DESCRIPTION = re.compile(
    r"(?:description|描述字段|额外描述)[^\n]{0,60}(?:^|\D)\d{3,6}(?:\D|$)",
    re.IGNORECASE,
)
_NUMERIC_ONLY = re.compile(r"^\s*\d+(?:[.,]\d+)?\s*$")


def normalize_historical_product_tool_name(name: object) -> str:
    """Normalize read-only historical display values; never grants execution access."""
    value = str(name).strip() if isinstance(name, str) else ""
    if value in {"product.list_categories", "product.search_products", "product.get_product_detail"}:
        return value
    return _HISTORICAL_TOOL_ALIASES.get(value, "legacy.unknown")


def sanitize_historical_product_title(value: object) -> str:
    """Fail closed for legacy summaries while preserving non-price model numbers."""
    if not isinstance(value, str):
        return "历史商品记录"
    title = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    marker = _HISTORICAL_TITLE_SENSITIVE.search(title) or _HISTORICAL_CURRENCY.search(title)
    if not marker:
        return title[:500] or "历史商品记录"
    prefix = title[:marker.start()].rstrip(" \t-—_:：,，;；")
    return prefix[:500] if prefix else "历史商品记录"


def safe_historical_debug_message_content(role: object, content: object) -> str:
    """Project persisted Debug messages without changing their source records.

    Buyer input is retained verbatim.  Legacy non-buyer rows containing an
    internal-price marker are downgraded before the Debug API can render them.
    """
    text = content if isinstance(content, str) else ""
    if role == "user":
        return text
    if role == "tool":
        return _safe_historical_tool_message_content(text)
    if _HISTORICAL_MESSAGE_SENSITIVE.search(text) or _HISTORICAL_NUMERIC_DESCRIPTION.search(text):
        return "旧版回复包含未验证价格信息，已隐藏" if role == "assistant" else "旧版商品记录已安全隐藏内部价格信息"
    return text


def safe_historical_product_projection(
    row: object,
    *,
    include_specification: bool = True,
    include_description: bool = False,
) -> dict[str, Any]:
    """Whitelist and sanitize persisted legacy product summaries without mutating them."""
    data = row if isinstance(row, dict) else {}
    keys = (
        "product_id", "brand", "model_or_sku", "category_path",
        "availability_state", "image_available", "updated_at",
    )
    safe = {key: data.get(key) for key in keys}
    safe["title"] = sanitize_historical_product_title(data.get("title"))
    if include_specification:
        specification = data.get("specification")
        safe["specification"] = (
            specification[:500]
            if isinstance(specification, str)
            and not _HISTORICAL_MESSAGE_SENSITIVE.search(specification)
            and not _NUMERIC_ONLY.match(specification)
            else None
        )
    if include_description:
        description = data.get("description")
        safe["description"] = (
            description[:1000]
            if isinstance(description, str)
            and not _HISTORICAL_MESSAGE_SENSITIVE.search(description)
            and not _NUMERIC_ONLY.match(description)
            else None
        )
    return safe


def _safe_historical_tool_message_content(text: str) -> str:
    """Turn persisted tool messages into a bounded allowlisted JSON projection.

    Older Execution Events can contain a JSON string truncated mid-object.  A
    failed parse must never make the UI fall back to rendering that raw string.
    """
    stripped = text.strip()
    if not stripped:
        return ""
    if _HISTORICAL_MESSAGE_SENSITIVE.search(stripped):
        return "旧版商品记录已安全隐藏内部价格信息"

    parsed: object = None
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed = None

    rows: list[dict[str, Any]] = []
    if isinstance(parsed, dict):
        raw_rows = parsed.get("items")
        if not isinstance(raw_rows, list):
            raw_item = parsed.get("item")
            raw_rows = [raw_item] if isinstance(raw_item, dict) else []
        for raw in raw_rows[:10]:
            if not isinstance(raw, dict):
                continue
            if raw.get("category_id") and raw.get("category_name") and not raw.get("title"):
                rows.append({
                    "category_id": str(raw.get("category_id"))[:128],
                    "category_name": str(raw.get("category_name"))[:200],
                    "path": str(raw.get("path") or "")[:500] or None,
                })
            else:
                rows.append(safe_historical_product_projection(raw))
    elif isinstance(parsed, list):
        for raw in parsed[:10]:
            if isinstance(raw, dict):
                rows.append(safe_historical_product_projection(raw))

    if rows:
        return json.dumps({"items": rows}, ensure_ascii=False, separators=(",", ":"))

    # Recover only product titles from a legacy JSON string cut off by the old
    # 1000/4000-character event limit.  No other fragment crosses this boundary.
    titles: list[str] = []
    for match in re.finditer(r'"(?:title|display_name)"\s*:\s*"((?:\\.|[^"\\])*)"', stripped):
        try:
            decoded = json.loads(f'"{match.group(1)}"')
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        title = sanitize_historical_product_title(decoded)
        if title and title not in titles:
            titles.append(title)
        if len(titles) >= 3:
            break
    if titles:
        return json.dumps(
            {"items": [{"title": title} for title in titles], "historical_projection": "truncated"},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    if stripped.startswith(("{", "[")) or any(
        marker in stripped.casefold()
        for marker in ("stock_quantity", "reported_quantity", '"unit"', "raw_json")
    ):
        return "旧版工具消息已按安全边界隐藏"
    return stripped[:1000]


class _ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListCategoriesInput(_ToolModel):
    query: str | None = Field(default=None, max_length=100, description="可选分类名称关键词", examples=["网球拍"])
    max_depth: int = Field(default=3, ge=1, le=4, description="返回分类树的最大层级")
    cursor: str | None = Field(default=None, max_length=128, description="上一页返回的安全分页游标")


class SearchProductsInput(_ToolModel):
    query: str = Field(min_length=1, max_length=100, description="买家提供的完整商品名、型号或关键词，不得凭空补全品牌", examples=["V3 网球拍"])
    brand: str | None = Field(default=None, max_length=100, description="仅在对话已有明确品牌事实时使用的品牌过滤")
    category_id: str | None = Field(default=None, max_length=64, description="分类树的稳定分类 ID")
    category_re: str | None = Field(default=None, max_length=100, description="分类名称文本过滤")
    usercode: str | None = Field(default=None, max_length=100, description="SKU 或 usercode 过滤")
    fullname: str | None = Field(default=None, max_length=200, description="完整商品名称过滤")
    include_children: bool = Field(default=True, description="选择父分类时包含全部子分类")
    only_in_stock: bool = Field(default=False, description="仅返回明确可用的商品")
    only_updated: bool = Field(default=False, description="仅返回上游标记为已更新的商品")
    updated_after: str | None = Field(default=None, max_length=64, description="只返回此业务时间之后更新的商品")
    sort: str | None = Field(default=None, max_length=64, description="服务端批准的稳定排序名称")
    cursor: str | None = Field(default=None, max_length=128, description="上一页返回的安全分页游标")
    limit: int = Field(default=8, ge=1, le=8, description="最多返回 8 个安全商品候选供本轮判断；最终回复最多展示 4 个")


class ProductDetailInput(_ToolModel):
    product_id: str = Field(min_length=1, max_length=64, description="当前会话已由商品搜索验证过的 Product ID", examples=["P12345"])


class ProposeQuoteInput(_ToolModel):
    product_id: str = Field(min_length=1, max_length=64, description="当前 Run 已完成商品事实 grounding 的 Product ID")
    buyer_offer_fen: int | None = Field(default=None, ge=0, description="买家明确提出的公开报价，整数分；未报价时为空")
    quantity: int = Field(default=1, ge=1, le=100, description="本次询价数量")
    negotiation_stage: str = Field(default="initial", pattern="^(initial|counter|final)$", description="议价阶段：首次、正常还价或最终底线")


@dataclass(frozen=True)
class ProductToolContext:
    product_service: Any | None
    product_configured: bool
    known_product_ids: set[str]
    timeout_seconds: int = 8
    pricing_engine: Any | None = None
    platform_user_id: int | None = None
    conversation_id: int | None = None
    debug_session_id: str | None = None
    run_id: int | None = None
    field_contracts: Mapping[str, ProductToolFieldContract] | None = None


@dataclass(frozen=True)
class ToolDispatchResult:
    payload: dict[str, Any]
    success: bool
    error_code: str | None
    arguments_summary: dict[str, Any]
    result_summary: dict[str, Any]


ToolHandler = Callable[[ProductToolContext, BaseModel], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ProductToolDefinition:
    name: str
    contract_version: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel] | None
    timeout_seconds: int
    max_results: int
    error_codes: tuple[str, ...]
    user_configuration_required: str
    handler: ToolHandler
    model_visible_fields: tuple[str, ...]
    debug_visible_fields: tuple[str, ...]

    def input_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    def output_schema(self) -> dict[str, Any]:
        return self.output_model.model_json_schema() if self.output_model else {"type": "object"}

    def projected_input_schema(self, mapped_fields: Iterable[str]) -> dict[str, Any]:
        schema = self.input_schema()
        allowed = {str(field) for field in mapped_fields}
        properties = schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
        projected = {
            **schema,
            "properties": {name: value for name, value in properties.items() if name in allowed},
        }
        required = [
            str(name) for name in schema.get("required", [])
            if str(name) in projected["properties"]
        ] if isinstance(schema.get("required"), list) else []
        if required:
            projected["required"] = required
        else:
            projected.pop("required", None)
        return projected

    def provider_schema(self, mapped_fields: Iterable[str] | None = None) -> dict[str, Any]:
        parameters = self.input_schema() if mapped_fields is None else self.projected_input_schema(mapped_fields)
        return {"type": "function", "function": {"name": _PROVIDER_TOOL_NAMES[self.name], "description": self.description, "parameters": parameters}}


def _cursor_offset(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        value = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        if not value.startswith("o:"): raise ValueError
        offset = int(value[2:])
        if not 0 <= offset <= 100_000: raise ValueError
        return offset
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise ProductIntelligenceError("invalid_cursor")


def _next_cursor(offset: int, returned: int, limit: int) -> str | None:
    if returned < limit:
        return None
    return base64.urlsafe_b64encode(f"o:{offset + returned}".encode("ascii")).decode("ascii").rstrip("=")


def _safe_product(row: InternalProductFacts) -> dict[str, Any]:
    return ModelSafeProduct(
        product_id=row.product_id,
        title=row.title,
        display_name=row.display_name or row.title,
        brand=row.brand,
        model=row.model,
        sku=row.sku,
        model_or_sku=row.model_or_sku,
        category_id=row.category_id,
        category_name=row.category_name,
        category_path=row.category_path,
        primary_category=row.primary_category,
        secondary_category=row.secondary_category,
        availability_state=row.availability_state,
        image_available=row.image_available,
        updated_at=row.updated_at,
    ).model_dump()


def _safe_detail(row: InternalProductFacts) -> dict[str, Any]:
    specification = re.sub(r"[\x00-\x1f\x7f]+", "", row.specification or "").strip()[:500] or None
    description = re.sub(r"[\x00-\x1f\x7f]+", "", row.description or "").strip()[:1000] or None
    return ModelSafeProductDetail(**_safe_product(row), specification=specification, description=description).model_dump()


def _safe_debug_product(row: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    model = DebugSafeProductDetail if detail else DebugSafeProduct
    validated = model.model_validate(row).model_dump(mode="json", exclude_none=True)
    return {key: value for key, value in validated.items() if key in row}


def _walk(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield str(key)
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value: yield from _walk(child)


def assert_safe_product_payload(payload: Any) -> None:
    """Defence in depth for all model, DB-summary and Debug projections."""
    forbidden = next((
        key for key in _walk(payload)
        if re.sub(r"[^a-z0-9]+", "", key.casefold()) in _CANONICAL_FORBIDDEN_FIELDS
    ), None)
    if forbidden:
        raise ValueError(f"forbidden_product_field:{forbidden}")


def _result_summary(payload: dict[str, Any]) -> dict[str, Any]:
    items = payload.get("items")
    if isinstance(items, list) and all(isinstance(row, dict) and "product_id" in row for row in items):
        return {"result_count": len(items), "products": [_safe_debug_product(row) for row in items if isinstance(row, dict)]}
    if isinstance(items, list) and all(isinstance(row, dict) and "category_id" in row for row in items):
        return {
            "result_count": len(items),
            "categories": [
                {
                    key: row.get(key)
                    for key in ("category_id", "category_name", "parent_id", "path", "child_count")
                    if row.get(key) is not None
                }
                for row in items[:50]
            ],
        }
    item = payload.get("item")
    if isinstance(item, dict):
        return {"result_count": 1, "products": [_safe_debug_product(item, detail=True)]}
    return {"result_count": len(items) if isinstance(items, list) else 0}


async def _list_categories(context: ProductToolContext, data: BaseModel) -> dict[str, Any]:
    values = ListCategoriesInput.model_validate(data)
    if not context.product_configured or context.product_service is None: raise ProductIntelligenceError("product_not_configured")
    offset, rows = _cursor_offset(values.cursor), []

    def collect(node: CategoryOut, depth: int) -> None:
        if depth > values.max_depth: return
        if not values.query or values.query.casefold() in node.name.casefold() or (node.path and values.query.casefold() in node.path.casefold()):
            rows.append({"category_id": node.type_id or node.id, "category_name": node.name, "path": node.path, "parent_id": node.parent_id, "level": node.level if node.level is not None else depth, "child_count": len(node.children)})
        for child in node.children: collect(child, depth + 1)

    for root in await context.product_service.category_tree(): collect(root, 1)
    page = rows[offset:offset + 50]
    return {"items": page, "next_cursor": _next_cursor(offset, len(page), 50), "truncated": offset + len(page) < len(rows)}


async def _search_products(context: ProductToolContext, data: BaseModel) -> dict[str, Any]:
    values = SearchProductsInput.model_validate(data)
    if not context.product_configured or context.product_service is None: raise ProductIntelligenceError("product_not_configured")
    offset = _cursor_offset(values.cursor)
    safe_limit = min(values.limit, 8)
    search_input = ProductSearchInput(
        query=values.query,
        brand=values.brand,
        category_id=values.category_id,
        category_re=values.category_re,
        usercode=values.usercode,
        fullname=values.fullname,
        include_children=values.include_children,
        only_in_stock=values.only_in_stock,
        only_updated=values.only_updated,
        updated_after=values.updated_after,
        sort=values.sort,
        limit=safe_limit,
        offset=offset,
    )
    rows, relation = await context.product_service.search_page(search_input)
    if not rows and values.brand:
        # Some live catalogs leave their structured brand column blank while
        # retaining the brand in fullname.  Retry once with the exact
        # user-grounded brand as q; never invent or broaden the term.
        fallback_query = values.query if values.brand.casefold() in values.query.casefold() else values.brand
        rows, relation = await context.product_service.search_page(
            search_input.model_copy(update={"query": fallback_query, "brand": None})
        )
    items = [_safe_product(row) for row in rows[:safe_limit]]
    return {"items": items, "next_cursor": _next_cursor(offset, len(items), safe_limit), "total_relation": relation if relation in {"exact", "estimated", "unknown"} else "unknown"}


async def _get_product_detail(context: ProductToolContext, data: BaseModel) -> dict[str, Any]:
    values = ProductDetailInput.model_validate(data)
    if not context.product_configured or context.product_service is None: raise ProductIntelligenceError("product_not_configured")
    if values.product_id not in context.known_product_ids: raise ProductIntelligenceError("tool_argument_grounding_failed")
    return {"item": _safe_detail(await context.product_service.product(values.product_id))}


async def _propose_quote(context: ProductToolContext, data: BaseModel) -> dict[str, Any]:
    values = ProposeQuoteInput.model_validate(data)
    if context.pricing_engine is None or context.platform_user_id is None:
        raise PricingError("pricing_not_configured")
    quote = await context.pricing_engine.quote(
        platform_user_id=context.platform_user_id, conversation_id=context.conversation_id,
        debug_session_id=context.debug_session_id, run_id=context.run_id,
        product_id=values.product_id, buyer_offer_fen=values.buyer_offer_fen,
        quantity=values.quantity, negotiation_stage=values.negotiation_stage,
        grounded_product_ids=context.known_product_ids,
    )
    return quote.model_dump(mode="json")


class ProductToolRegistry:
    def __init__(self, definitions: Iterable[ProductToolDefinition]):
        definitions = tuple(definitions)
        self._definitions = {definition.name: definition for definition in definitions}
        if len(self._definitions) != len(definitions):
            raise ValueError("duplicate_tool_name")

    @classmethod
    def default(cls) -> "ProductToolRegistry":
        product_fields = ("product_id", "title", "display_name", "brand", "model", "sku", "model_or_sku", "category_id", "category_name", "category_path", "primary_category", "secondary_category", "availability_state", "image_available", "updated_at")
        return cls((
            ProductToolDefinition("product.list_categories", "v1", "安全列出商品分类，用于澄清检索范围。", ListCategoriesInput, ModelSafeCategoryPage, 8, 50, _ERROR_CODES, "current_user.product_intelligence_enabled", _list_categories, ("category_id", "category_name", "path", "parent_id", "level", "child_count", "next_cursor", "truncated"), ("category_id", "category_name", "path", "parent_id", "level", "child_count", "next_cursor", "truncated")),
            ProductToolDefinition("product.search_products", "v2", "按买家原话搜索当前用户商品库；一次最多返回 8 个安全候选供模型定位。无法精确定位时，从候选中最多展示 4 个；多个商品必须共同放在一个消息片段内，每个商品单独换行且每行最多 40 字。不返回库存数量、批发成本或来源 URL。", SearchProductsInput, ModelSafeProductSearchPage, 8, 8, _ERROR_CODES, "current_user.product_intelligence_enabled", _search_products, (*product_fields, "next_cursor", "total_relation"), (*product_fields, "next_cursor", "total_relation")),
            ProductToolDefinition("product.get_product_detail", "v1", "仅查询当前会话已搜索到且未过期的商品 ID。", ProductDetailInput, ModelSafeProductDetailResponse, 8, 1, _ERROR_CODES, "current_user.product_intelligence_enabled", _get_product_detail, (*product_fields, "specification", "description"), (*product_fields, "specification", "description")),
            ProductToolDefinition("pricing.propose_quote", "v2", "按照当前用户已发布的销售策略为已验证商品生成唯一公开报价；模型不得自行计算、猜测或改写金额。库存不属于报价工具能力，只能由商品工具回答有货或无货。", ProposeQuoteInput, PublicQuoteDTO, 8, 1, PRICING_ERROR_CODES, "current_user.product_intelligence_enabled_and_pricing_enabled", _propose_quote, ("quote_id", "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code"), ("quote_id", "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code")),
        ))

    def definitions(self) -> tuple[ProductToolDefinition, ...]: return tuple(self._definitions.values())
    def provider_schemas(
        self,
        allowed_tools: set[str] | None = None,
        *,
        field_contracts: Mapping[str, ProductToolFieldContract] | None = None,
    ) -> list[dict[str, Any]]:
        return [
            definition.provider_schema(
                field_contracts.get(
                    definition.name,
                    ProductToolFieldContract(frozenset(), frozenset()),
                ).input_fields
                if field_contracts is not None and definition.name in PRODUCT_TOOL_INPUT_ADAPTER_FIELDS
                else None
            )
            for definition in self.definitions()
            if allowed_tools is None or definition.name in allowed_tools
        ]
    def definition(self, name: str) -> ProductToolDefinition | None: return self._definitions.get(name)

    def stable_name_from_provider(self, name: object) -> str:
        """Map a protocol-safe provider name back to its stable v1 contract."""
        value = str(name) if isinstance(name, str) else ""
        return _STABLE_TOOL_NAMES_BY_PROVIDER.get(value, value)

    def authorized_names(self, allowed_tools: Iterable[str] | None, *, product_configured: bool) -> set[str]:
        """NULL and [] both deny tools; only explicit stable names can authorize."""
        if not product_configured:
            return set()
        return {str(name) for name in (allowed_tools or ())}.intersection(self._definitions)

    async def dispatch(self, name: str, arguments: Any, *, allowed_tools: set[str], context: ProductToolContext) -> ToolDispatchResult:
        definition = self.definition(name)
        if definition is None or name not in allowed_tools:
            return ToolDispatchResult({"error_code": "tool_not_allowed"}, False, "tool_not_allowed", {}, {"result_count": 0, "error_code": "tool_not_allowed"})
        field_contract = (
            context.field_contracts.get(
                name,
                ProductToolFieldContract(frozenset(), frozenset()),
            )
            if context.field_contracts is not None and name in PRODUCT_TOOL_INPUT_ADAPTER_FIELDS
            else None
        )
        if field_contract is not None and (
            not isinstance(arguments, dict) or set(arguments) - set(field_contract.input_fields)
        ):
            return ToolDispatchResult({"error_code": "tool_argument_invalid"}, False, "tool_argument_invalid", {}, {"result_count": 0, "error_code": "tool_argument_invalid"})
        try:
            data = definition.input_model.model_validate(arguments)
        except ValidationError:
            return ToolDispatchResult({"error_code": "tool_argument_invalid"}, False, "tool_argument_invalid", {}, {"result_count": 0, "error_code": "tool_argument_invalid"})
        arguments_summary = data.model_dump(exclude_none=True)
        if field_contract is not None:
            supplied = set(arguments) if isinstance(arguments, dict) else set()
            arguments_summary = {
                key: value for key, value in arguments_summary.items()
                if key in field_contract.input_fields and key in supplied
            }
        try:
            timeout_seconds = min(max(int(context.timeout_seconds), 1), 120)
            async with asyncio.timeout(timeout_seconds):
                payload = await definition.handler(context, data)
                if definition.output_model:
                    validated = definition.output_model.model_validate(payload)
                    payload = validated.model_dump(
                        mode="json",
                        exclude_none=name.startswith("product."),
                    )
                if field_contract is not None:
                    payload = project_product_tool_output(
                        name,
                        payload,
                        field_contract.output_fields,
                    )
            if not name.startswith("pricing."):
                assert_safe_product_payload(payload)
            summary = ({key: payload.get(key) for key in ("quote_id", "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code")} if name.startswith("pricing.") else _result_summary(payload))
            return ToolDispatchResult(payload, True, None, arguments_summary, summary)
        except TimeoutError:
            return ToolDispatchResult({"error_code": "product_timeout"}, False, "product_timeout", arguments_summary, {"result_count": 0, "error_code": "product_timeout"})
        except ProductIntelligenceError as exc:
            code = exc.code if exc.code in _ERROR_CODES else "product_unavailable"
            return ToolDispatchResult({"error_code": code}, False, code, arguments_summary, {"result_count": 0, "error_code": code})
        except PricingError as exc:
            code = exc.code if exc.code in PRICING_ERROR_CODES else "price_manual_review_required"
            return ToolDispatchResult({"error_code": code}, False, code, arguments_summary, {"result_count": 0, "error_code": code})
        except (ValueError, TypeError):
            return ToolDispatchResult({"error_code": "product_schema_invalid"}, False, "product_schema_invalid", arguments_summary, {"result_count": 0, "error_code": "product_schema_invalid"})

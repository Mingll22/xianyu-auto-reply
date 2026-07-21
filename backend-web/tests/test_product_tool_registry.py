"""Phase 7B-0D: stable product tools never expose upstream pricing facts."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from common.agent.product_tools import (
    PRODUCT_FORBIDDEN_FIELDS,
    ProductToolContext,
    ProductToolFieldContract,
    ProductToolRegistry,
    assert_safe_product_payload,
    product_tool_platform_input_fields,
    product_tool_platform_output_fields,
)
from common.agent.pricing import PublicQuoteDTO
from common.schemas.product_intelligence import CategoryOut, InternalProductFacts
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService


def _contains_forbidden(value: Any) -> bool:
    if isinstance(value, dict):
        return any(str(key).casefold() in PRODUCT_FORBIDDEN_FIELDS or _contains_forbidden(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_forbidden(item) for item in value)
    return False


@dataclass
class _Service:
    seen: dict[str, Any] | None = None

    async def category_tree(self):
        return []

    async def search_page(self, payload):
        self.seen = payload.model_dump()
        return [InternalProductFacts(product_id="p-1", title="测试商品", model_or_sku="SKU-1", image_available=True)], "unknown"

    async def product(self, product_id):
        return InternalProductFacts(product_id=product_id, title="测试商品", specification="规格\x00A", image_available=False)


def test_registry_exposes_product_contracts_and_explicit_pricing_contract():
    registry = ProductToolRegistry.default()
    definitions = {definition.name: definition for definition in registry.definitions()}
    assert set(definitions) == {"product.list_categories", "product.search_products", "product.get_product_detail", "pricing.propose_quote"}
    assert {name: definition.contract_version for name, definition in definitions.items()} == {
        "product.list_categories": "v1",
        "product.search_products": "v2",
        "product.get_product_detail": "v1",
        "pricing.propose_quote": "v2",
    }
    for definition in definitions.values():
        assert definition.timeout_seconds == 8
        assert definition.max_results in {1, 8, 50}
        assert definition.error_codes
        assert definition.model_visible_fields == definition.debug_visible_fields
        schema = definition.output_schema()
        assert schema["type"] == "object"
        assert schema["properties"]
        assert "reference_price" not in str(schema)


def test_provider_names_are_safe_aliases_but_internal_contracts_stay_stable():
    registry = ProductToolRegistry.default()
    schemas = registry.provider_schemas({"product.list_categories", "product.search_products", "product.get_product_detail"})
    assert {row["function"]["name"] for row in schemas} == {
        "product_list_categories", "product_search_products", "product_get_product_detail",
    }
    assert registry.stable_name_from_provider("product_search_products") == "product.search_products"
    assert registry.stable_name_from_provider("product.search_products") == "product.search_products"


def test_provider_schema_projects_only_mapped_platform_inputs():
    registry = ProductToolRegistry.default()
    schemas = registry.provider_schemas(
        {"product.list_categories", "product.search_products", "product.get_product_detail"},
        field_contracts={
            "product.list_categories": ProductToolFieldContract(frozenset(), frozenset()),
            "product.search_products": ProductToolFieldContract(frozenset({"query", "cursor", "limit"}), frozenset()),
            "product.get_product_detail": ProductToolFieldContract(frozenset({"product_id"}), frozenset()),
        },
    )
    by_name = {row["function"]["name"]: row["function"]["parameters"] for row in schemas}
    assert by_name["product_list_categories"]["properties"] == {}
    assert set(by_name["product_search_products"]["properties"]) == {"query", "cursor", "limit"}
    assert by_name["product_search_products"]["required"] == ["query"]
    assert set(by_name["product_get_product_detail"]["properties"]) == {"product_id"}
    assert product_tool_platform_input_fields(
        "product.search_products",
        {"query", "offset", "limit"},
    ) == frozenset({"query", "cursor", "limit"})
    assert product_tool_platform_output_fields(
        "product.search_products",
        {"product_id", "title", "category_path", "stock_quantity", "unit"},
    ) == frozenset({"product_id", "title", "category_path", "availability_state"})


@pytest.mark.asyncio
async def test_output_contract_prevents_one_mapped_field_from_expanding_into_siblings():
    class CategoryPathService(_Service):
        async def search_page(self, payload):
            return [InternalProductFacts(
                product_id="p-1",
                title="测试商品",
                display_name="测试商品",
                category_name="网球拍",
                category_path="运动 / 网球拍",
                primary_category="运动",
                secondary_category="网球拍",
                availability_state="in_stock",
                image_available=True,
            )], "exact"

    outcome = await ProductToolRegistry.default().dispatch(
        "product.search_products",
        {"query": "测试"},
        allowed_tools={"product.search_products"},
        context=ProductToolContext(
            product_service=CategoryPathService(),
            product_configured=True,
            known_product_ids=set(),
            field_contracts={
                "product.search_products": ProductToolFieldContract(
                    input_fields=frozenset({"query"}),
                    output_fields=frozenset({"product_id", "title", "category_path"}),
                ),
            },
        ),
    )

    assert outcome.success is True
    assert outcome.payload == {
        "items": [{
            "product_id": "p-1",
            "title": "测试商品",
            "category_path": "运动 / 网球拍",
        }],
        "total_relation": "exact",
    }
    assert outcome.result_summary["products"] == [{
        "product_id": "p-1",
        "title": "测试商品",
        "category_path": "运动 / 网球拍",
    }]


@pytest.mark.asyncio
async def test_category_output_contract_does_not_bypass_mapping_for_derived_counts():
    class CategoryService(_Service):
        async def category_tree(self):
            return [CategoryOut(
                id="root",
                type_id="00000",
                name="网球运动",
                path="运动/网球运动",
                children=[CategoryOut(id="child", type_id="10001", name="网球拍", path="运动/网球运动/网球拍")],
            )]

    outcome = await ProductToolRegistry.default().dispatch(
        "product.list_categories",
        {},
        allowed_tools={"product.list_categories"},
        context=ProductToolContext(
            product_service=CategoryService(),
            product_configured=True,
            known_product_ids=set(),
            field_contracts={
                "product.list_categories": ProductToolFieldContract(
                    input_fields=frozenset(),
                    output_fields=frozenset({"category_id", "category_name"}),
                ),
            },
        ),
    )

    assert outcome.success is True
    assert outcome.payload["items"] == [
        {"category_id": "00000", "category_name": "网球运动"},
        {"category_id": "10001", "category_name": "网球拍"},
    ]
    assert all("child_count" not in row and "path" not in row for row in outcome.result_summary["categories"])


@pytest.mark.asyncio
async def test_detail_output_contract_uses_the_same_exact_projection():
    class DetailService(_Service):
        async def product(self, product_id):
            return InternalProductFacts(
                product_id=product_id,
                title="测试商品",
                display_name="测试商品",
                category_name="网球拍",
                category_path="运动 / 网球拍",
                primary_category="运动",
                secondary_category="网球拍",
                specification="规格A",
            )

    outcome = await ProductToolRegistry.default().dispatch(
        "product.get_product_detail",
        {"product_id": "p-1"},
        allowed_tools={"product.get_product_detail"},
        context=ProductToolContext(
            product_service=DetailService(),
            product_configured=True,
            known_product_ids={"p-1"},
            field_contracts={
                "product.get_product_detail": ProductToolFieldContract(
                    input_fields=frozenset({"product_id"}),
                    output_fields=frozenset({"product_id", "title", "category_path"}),
                ),
            },
        ),
    )

    assert outcome.success is True
    assert outcome.payload == {
        "item": {
            "product_id": "p-1",
            "title": "测试商品",
            "category_path": "运动 / 网球拍",
        },
    }
    assert outcome.result_summary["products"] == [outcome.payload["item"]]


def test_authorized_names_fails_closed_for_null_empty_and_legacy_values():
    registry = ProductToolRegistry.default()
    assert registry.authorized_names(None, product_configured=True) == set()
    assert registry.authorized_names([], product_configured=True) == set()
    assert registry.authorized_names(["search_products"], product_configured=True) == set()
    assert registry.authorized_names(["product.search_products"], product_configured=False) == set()
    assert registry.authorized_names(["product.search_products"], product_configured=True) == {"product.search_products"}


@pytest.mark.asyncio
async def test_public_quote_tool_summary_is_json_serializable() -> None:
    class PricingEngine:
        async def quote(self, **_kwargs):
            return PublicQuoteDTO(
                quote_id="q_public",
                approved_price_fen=None,
                decision="manual_review",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
                public_reason_code="price_requires_confirmation",
            )

    result = await ProductToolRegistry.default().dispatch(
        "pricing.propose_quote",
        {"product_id": "p-1"},
        allowed_tools={"pricing.propose_quote"},
        context=ProductToolContext(
            product_service=None,
            product_configured=True,
            known_product_ids={"p-1"},
            pricing_engine=PricingEngine(),
            platform_user_id=2,
        ),
    )
    assert result.success is True
    assert isinstance(result.result_summary["expires_at"], str)


@pytest.mark.asyncio
async def test_search_uses_contract_limit_and_never_emits_forbidden_fields():
    service = _Service()
    result = await ProductToolRegistry.default().dispatch(
        "product.search_products",
        {"query": "测试", "category_id": "type-1", "only_in_stock": True, "sort": "-updated_at", "limit": 8},
        allowed_tools={"product.search_products"},
        context=ProductToolContext(product_service=service, product_configured=True, known_product_ids=set()),
    )
    assert result.success is True
    assert service.seen["query"] == "测试"
    assert service.seen["category_id"] == "type-1"
    assert service.seen["only_in_stock"] is True
    assert service.seen["sort"] == "-updated_at"
    assert service.seen["limit"] == 8
    assert result.payload["items"][0]["model_or_sku"] == "SKU-1"
    assert not _contains_forbidden(result.payload)
    assert_safe_product_payload(result.payload)


@pytest.mark.asyncio
async def test_blank_structured_brand_falls_back_to_same_grounded_brand_query():
    class BrandFallbackService(_Service):
        calls: list[dict[str, Any]]

        def __init__(self):
            self.calls = []

        async def search_page(self, payload):
            self.calls.append(payload.model_dump())
            if payload.brand:
                return [], "exact"
            return [InternalProductFacts(product_id="w-1", title="Wilson Clash 100")], "exact"

    service = BrandFallbackService()
    result = await ProductToolRegistry.default().dispatch(
        "product.search_products",
        {"query": "Wilson", "brand": "Wilson"},
        allowed_tools={"product.search_products"},
        context=ProductToolContext(product_service=service, product_configured=True, known_product_ids=set()),
    )
    assert result.success is True
    assert result.result_summary["result_count"] == 1
    assert [call["brand"] for call in service.calls] == ["Wilson", None]
    assert service.calls[1]["query"] == "Wilson"


@pytest.mark.asyncio
async def test_category_summary_preserves_only_safe_grounding_fields():
    class CategoryService(_Service):
        async def category_tree(self):
            return [CategoryOut(
                id="root",
                type_id="00000",
                name="网球运动",
                path="运动/网球运动",
                children=[CategoryOut(id="rackets", type_id="10001", name="Wilson 网球拍", path="运动/网球运动/Wilson 网球拍")],
            )]

    result = await ProductToolRegistry.default().dispatch(
        "product.list_categories",
        {"max_depth": 2},
        allowed_tools={"product.list_categories"},
        context=ProductToolContext(product_service=CategoryService(), product_configured=True, known_product_ids=set()),
    )
    assert result.success is True
    assert result.result_summary == {
        "result_count": 2,
        "categories": [
            {"category_id": "00000", "category_name": "网球运动", "path": "运动/网球运动", "child_count": 1},
            {"category_id": "10001", "category_name": "Wilson 网球拍", "path": "运动/网球运动/Wilson 网球拍", "child_count": 0},
        ],
    }
    assert "children" not in str(result.result_summary)
    assert_safe_product_payload(result.result_summary)


@pytest.mark.asyncio
async def test_detail_requires_current_tool_grounding_and_safe_projection():
    service = _Service()
    registry = ProductToolRegistry.default()
    blocked = await registry.dispatch("product.get_product_detail", {"product_id": "p-1"}, allowed_tools={"product.get_product_detail"}, context=ProductToolContext(product_service=service, product_configured=True, known_product_ids=set()))
    assert blocked.error_code == "tool_argument_grounding_failed"
    result = await registry.dispatch("product.get_product_detail", {"product_id": "p-1"}, allowed_tools={"product.get_product_detail"}, context=ProductToolContext(product_service=service, product_configured=True, known_product_ids={"p-1"}))
    assert result.success is True
    assert result.payload["item"]["specification"] == "规格A"
    assert result.result_summary["products"][0]["specification"] == "规格A"
    assert not _contains_forbidden(result.payload)


@pytest.mark.asyncio
async def test_unconfigured_disallowed_and_invalid_arguments_fail_closed():
    registry = ProductToolRegistry.default()
    context = ProductToolContext(product_service=None, product_configured=False, known_product_ids=set())
    denied = await registry.dispatch("product.search_products", {"query": "x"}, allowed_tools=set(), context=context)
    assert denied.error_code == "tool_not_allowed"
    unconfigured = await registry.dispatch("product.search_products", {"query": "x"}, allowed_tools={"product.search_products"}, context=context)
    assert unconfigured.error_code == "product_not_configured"
    invalid = await registry.dispatch("product.search_products", {"query": "x", "limit": 99}, allowed_tools={"product.search_products"}, context=context)
    assert invalid.error_code == "tool_argument_invalid"


@pytest.mark.asyncio
async def test_stable_dispatch_rejects_every_unmapped_input_before_handler():
    registry = ProductToolRegistry.default()
    context = ProductToolContext(
        product_service=_Service(),
        product_configured=True,
        known_product_ids=set(),
        field_contracts={
            "product.list_categories": ProductToolFieldContract(frozenset(), frozenset()),
            "product.search_products": ProductToolFieldContract(frozenset({"query"}), frozenset()),
        },
    )
    categories = await registry.dispatch(
        "product.list_categories",
        {"max_depth": 2},
        allowed_tools={"product.list_categories"},
        context=context,
    )
    search = await registry.dispatch(
        "product.search_products",
        {"query": "测试", "limit": 3},
        allowed_tools={"product.search_products"},
        context=context,
    )
    empty_categories = await registry.dispatch(
        "product.list_categories",
        {},
        allowed_tools={"product.list_categories"},
        context=context,
    )

    assert categories.error_code == "tool_argument_invalid"
    assert search.error_code == "tool_argument_invalid"
    assert empty_categories.success is True
    assert empty_categories.arguments_summary == {}


@pytest.mark.asyncio
async def test_source_schema_failure_keeps_actionable_stable_error_code():
    class SchemaInvalidService(_Service):
        async def category_tree(self):
            raise ProductIntelligenceError("source_schema_invalid")

    result = await ProductToolRegistry.default().dispatch(
        "product.list_categories", {}, allowed_tools={"product.list_categories"},
        context=ProductToolContext(product_service=SchemaInvalidService(), product_configured=True, known_product_ids=set()),
    )
    assert result.success is False
    assert result.error_code == "source_schema_invalid"
    assert result.payload == {"error_code": "source_schema_invalid"}


@pytest.mark.asyncio
async def test_bff_search_maps_category_typeid_and_offset_without_duplicate_query(monkeypatch):
    service = ProductIntelligenceService(base_url="http://inventory.example")
    captured: dict[str, Any] = {}

    async def fake_get(path, params=None):
        captured["path"] = path
        captured["params"] = params
        return {"items": [{"id": "p-1", "fullname": "测试", "pic_url": "https://private.example/p.jpg", "standard": "规格"}]}

    monkeypatch.setattr(service, "_get", fake_get)
    rows, relation = await service.search_page(type("Input", (), {"query": "测试", "brand": None, "category_id": "cat-1", "include_children": True, "limit": 5, "offset": 10})())
    assert relation == "unknown"
    assert captured == {"path": "/api/products", "params": {"q": "测试", "brand": None, "category_typeid": "cat-1", "include_children": "true", "limit": 5, "offset": 10}}
    assert rows[0].image_available is True and rows[0].specification == "规格"


@pytest.mark.parametrize("field", sorted(PRODUCT_FORBIDDEN_FIELDS))
def test_malicious_or_legacy_price_field_names_never_pass_recursive_audit(field):
    with pytest.raises(ValueError):
        assert_safe_product_payload({"items": [{"product_id": "p", "title": "x", "nested": {field: "secret"}}]})


@pytest.mark.parametrize("field", ["PrePrice", "cost-price", "ReferencePrice", "MINIMUM PRICE"])
def test_malicious_price_alias_variants_fail_closed(field):
    with pytest.raises(ValueError):
        assert_safe_product_payload({"items": [{"nested": [{field: "secret"}]}]})

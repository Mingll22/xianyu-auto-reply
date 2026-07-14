"""Phase 7B-0D: stable product tools never expose upstream pricing facts."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest

from common.agent.product_tools import (
    PRODUCT_FORBIDDEN_FIELDS,
    ProductToolContext,
    ProductToolRegistry,
    assert_safe_product_payload,
)
from common.schemas.product_intelligence import InternalProductFacts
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
    for definition in definitions.values():
        assert definition.contract_version == "v1"
        assert definition.timeout_seconds == 8
        assert definition.max_results in {1, 10, 50}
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


def test_authorized_names_fails_closed_for_null_empty_and_legacy_values():
    registry = ProductToolRegistry.default()
    assert registry.authorized_names(None, product_configured=True) == set()
    assert registry.authorized_names([], product_configured=True) == set()
    assert registry.authorized_names(["search_products"], product_configured=True) == set()
    assert registry.authorized_names(["product.search_products"], product_configured=False) == set()
    assert registry.authorized_names(["product.search_products"], product_configured=True) == {"product.search_products"}


@pytest.mark.asyncio
async def test_search_uses_contract_limit_and_never_emits_forbidden_fields():
    service = _Service()
    result = await ProductToolRegistry.default().dispatch(
        "product.search_products",
        {"query": "测试", "category_id": "type-1", "limit": 10},
        allowed_tools={"product.search_products"},
        context=ProductToolContext(product_service=service, product_configured=True, known_product_ids=set()),
    )
    assert result.success is True
    assert service.seen == {"query": "测试", "brand": None, "category_id": "type-1", "include_children": True, "limit": 10, "offset": 0}
    assert result.payload["items"][0]["model_or_sku"] == "SKU-1"
    assert not _contains_forbidden(result.payload)
    assert_safe_product_payload(result.payload)


@pytest.mark.asyncio
async def test_detail_requires_current_tool_grounding_and_safe_projection():
    service = _Service()
    registry = ProductToolRegistry.default()
    blocked = await registry.dispatch("product.get_product_detail", {"product_id": "p-1"}, allowed_tools={"product.get_product_detail"}, context=ProductToolContext(product_service=service, product_configured=True, known_product_ids=set()))
    assert blocked.error_code == "tool_argument_grounding_failed"
    result = await registry.dispatch("product.get_product_detail", {"product_id": "p-1"}, allowed_tools={"product.get_product_detail"}, context=ProductToolContext(product_service=service, product_configured=True, known_product_ids={"p-1"}))
    assert result.success is True
    assert result.payload["item"]["specification"] == "规格A"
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

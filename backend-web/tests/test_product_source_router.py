from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from datetime import datetime, timezone

import pytest

from common.agent.product_tools import ProductToolContext, ProductToolRegistry
from common.agent.context_builder import ContextBuilder
from common.schemas.agent_tool_group import OpenAPIImportRequest
from common.services.agent_execution_events import safe_event_summary
from common.services.product_source_router import (
    ProductSourceError,
    SafeProductHttpClient,
    agent_openapi_output_mapping_allowed,
    validate_endpoint_path,
    validate_source_mapping,
)
from common.schemas.product_intelligence import InternalProductFacts, ProductSearchInput
from common.services.product_source_router import ProductSourceRouter
from common.services.openapi_import import capability_field_mapping, parse_openapi
from common.services.openapi_runtime import dispatch as dispatch_openapi_tool, mapped_input_schema


def test_openapi_import_preserves_extra_selected_tools_and_requires_core_capabilities():
    payload = OpenAPIImportRequest(
        name="inventory",
        base_url="http://inventory-reverse:18080",
        mode="append",
        source_id=9,
        selected_operation_ids=["list_categories", "search_products", "get_product", "list_brands", "stock_summary"],
        capability_operation_ids={
            "categories": "list_categories",
            "search": "search_products",
            "detail": "get_product",
        },
        document={"openapi": "3.1.0", "paths": {}},
    )
    assert payload.selected_operation_ids == ["list_categories", "search_products", "get_product", "list_brands", "stock_summary"]
    with pytest.raises(ValueError, match="openapi_product_capabilities_must_be_unique"):
        OpenAPIImportRequest(
            name="inventory",
            base_url="http://inventory-reverse:18080",
            capability_operation_ids={
                "categories": "same",
                "search": "same",
                "detail": "get_product",
            },
            document={"openapi": "3.1.0", "paths": {}},
        )


def test_openapi_import_builds_leaf_tree_mappings_for_stock_wholesale_and_secrets():
    document = {
        "openapi": "3.1.0",
        "paths": {
            "/api/products": {
                "get": {
                    "operationId": "search_products",
                    "parameters": [
                        {"name": "q", "in": "query", "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 3}},
                    ],
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "items": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "required": ["id", "fullname"],
                                                    "properties": {
                                                        "id": {"type": "string"},
                                                        "fullname": {"type": "string"},
                                                        "qty": {"type": "number", "minimum": 0},
                                                        "preprice": {"type": "number", "minimum": 0},
                                                        "raw_json": {"type": "string"},
                                                    },
                                                },
                                            },
                                            "total": {"type": "integer", "minimum": 0},
                                        },
                                    }
                                }
                            }
                        }
                    },
                }
            }
        },
    }
    operation = parse_openapi(document)[0]
    output = operation["field_mapping_json"]["output"]
    assert set(output) == {"items.id", "items.fullname", "items.qty", "items.preprice", "items.raw_json", "total"}
    assert output["items.qty"]["mappable"] is True
    assert output["items.preprice"]["mappable"] is True
    assert output["items.raw_json"]["mappable"] is False
    mapped = capability_field_mapping(
        operation,
        capability="search",
        parameter_mapping={"search": {"query": "q", "limit": "limit"}},
        response_mapping={
            "search": {
                "items_path": "items",
                "total_path": "total",
                "fields": {
                    "product_id": "id",
                    "title": "fullname",
                    "stock_quantity": "qty",
                },
            }
        },
        protected_price_mapping={"preprice": "preprice"},
    )
    assert mapped["input"]["q"] == {
        **mapped["input"]["q"],
        "internal_name": "query",
        "mapped": True,
    }
    assert mapped["output"]["items.qty"]["internal_name"] == "stock_quantity"
    assert mapped["output"]["items.preprice"]["internal_name"] == "wholesale_price_yuan"
    assert mapped["output"]["items.raw_json"]["mapped"] is False


def test_openapi_mapping_promotes_legacy_quantity_and_unit_to_inventory_fields():
    document = {
        "openapi": "3.1.0",
        "paths": {
            "/products": {
                "get": {
                    "operationId": "products",
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "items": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "properties": {
                                                        "id": {"type": "string"},
                                                        "fullname": {"type": "string"},
                                                        "qty": {"type": "number"},
                                                        "ptypeunit": {"type": "string"},
                                                    },
                                                },
                                            }
                                        },
                                    }
                                }
                            }
                        }
                    },
                }
            }
        },
    }
    operation = parse_openapi(document)[0]
    mapped = capability_field_mapping(
        operation,
        capability="search",
        parameter_mapping={},
        response_mapping={
            "search": {
                "items_path": "items",
                "fields": {
                    "product_id": "id",
                    "title": "fullname",
                    "availability_state": "qty",
                },
            }
        },
    )

    assert mapped["output"]["items.qty"]["internal_name"] == "stock_quantity"
    assert mapped["output"]["items.qty"]["mapped"] is True
    assert mapped["output"]["items.ptypeunit"]["internal_name"] == "unit"
    assert mapped["output"]["items.ptypeunit"]["mapped"] is True


def test_openapi_runtime_schema_uses_operator_mapping_names_only():
    tool = SimpleNamespace(
        input_schema_json={
            "type": "object",
            "properties": {
                "q": {"type": "string"},
                "limit": {"type": "integer", "default": 3},
            },
            "required": ["q"],
        },
        field_mapping_json={
            "input": {
                "q": {"internal_name": "query", "mapped": True, "mappable": True},
                "limit": {"internal_name": "page_size", "mapped": False, "mappable": True},
            }
        },
    )
    assert mapped_input_schema(tool) == {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }
    with pytest.raises(ValueError, match="openapi_product_capabilities_must_be_selected"):
        OpenAPIImportRequest(
            name="inventory",
            base_url="http://inventory-reverse:18080",
            selected_operation_ids=["list_categories", "search_products", "list_brands"],
            capability_operation_ids={
                "categories": "list_categories",
                "search": "search_products",
                "detail": "get_product",
            },
            document={"openapi": "3.1.0", "paths": {}},
        )


def _mapping():
    return ({"categories": {}, "search": {"query": "q", "limit": "limit"}, "detail": {"product_id": "product_id"}}, {
        "categories": {"items_path": "items", "fields": {"category_id": "id", "name": "name", "level": "level"}},
        "search": {"items_path": "items", "fields": {"product_id": "id", "title": "title", "image_available": "image"}},
        "detail": {"items_path": "data", "fields": {"product_id": "id", "title": "title", "image_available": "image"}},
    })


def test_endpoint_paths_are_relative_and_detail_is_fixed_token_only():
    assert validate_endpoint_path("/api/products/{product_id}", needs_product_id=True) == "/api/products/{product_id}"
    for value in ("https://bad.example/x", "/api/../secret", "/api/products?x=1", "/api/products/{other}"):
        with pytest.raises(ProductSourceError, match="source_mapping_invalid"):
            validate_endpoint_path(value, needs_product_id=value.endswith("{other}"))


def test_mapping_rejects_price_and_unknown_targets_fail_closed():
    parameters, responses = _mapping()
    assert validate_source_mapping(parameters, responses)[0]["search"] == {"query": "q", "limit": "limit"}
    responses["search"]["fields"]["retailprice"] = "retailprice"
    with pytest.raises(ProductSourceError, match="source_mapping_invalid"):
        validate_source_mapping(parameters, responses)


def test_mapping_rejects_protected_source_leaf_renamed_to_model_safe_field():
    parameters, responses = _mapping()
    responses["search"]["fields"]["title"] = "costprice"
    with pytest.raises(ProductSourceError, match="source_mapping_invalid"):
        validate_source_mapping(parameters, responses)


def test_dynamic_openapi_output_requires_safe_name_and_non_protected_source_leaf():
    assert agent_openapi_output_mapping_allowed("items.fullname", "title") is True
    assert agent_openapi_output_mapping_allowed("items.costprice", "title") is False
    assert agent_openapi_output_mapping_allowed("items.fullname", "arbitrary_raw_field") is False


@pytest.mark.asyncio
async def test_dynamic_openapi_dispatch_rejects_unsafe_mapping_before_network(monkeypatch):
    called = False

    async def fake_get_json(*args, **kwargs):
        nonlocal called
        called = True
        return {"items": [{"costprice": 88}]}, 200, 1

    monkeypatch.setattr(SafeProductHttpClient, "get_json", fake_get_json)
    tool = SimpleNamespace(
        input_schema_json={"type": "object", "properties": {}},
        field_mapping_json={
            "input": {},
            "output": {"items.costprice": {"mapped": True, "mappable": True, "internal_name": "title"}},
        },
        path_template="/products",
        parameter_mapping_json={},
        timeout_seconds=3,
    )
    source = SimpleNamespace(
        base_url="https://products.example.test",
        credential_reference=None,
        authentication_type="none",
    )

    outcome = await dispatch_openapi_tool(tool, source, {})

    assert outcome.success is False
    assert outcome.error_code == "product_schema_invalid"
    assert called is False


@pytest.mark.asyncio
async def test_dynamic_openapi_dispatch_rejects_unmapped_arguments_before_network(monkeypatch):
    called = False

    async def fake_get_json(*args, **kwargs):
        nonlocal called
        called = True
        return {"ok": True}, 200, 1

    monkeypatch.setattr(SafeProductHttpClient, "get_json", fake_get_json)
    tool = SimpleNamespace(
        input_schema_json={
            "type": "object",
            "properties": {"q": {"type": "string"}},
        },
        field_mapping_json={
            "input": {
                "q": {"mapped": True, "mappable": True, "internal_name": "query"},
            },
            "output": {},
        },
        path_template="/products",
        parameter_mapping_json={},
        timeout_seconds=3,
    )
    source = SimpleNamespace(
        base_url="https://products.example.test",
        credential_reference=None,
        authentication_type="none",
    )

    outcome = await dispatch_openapi_tool(tool, source, {"query": "球拍", "limit": 50})

    assert outcome.error_code == "tool_argument_invalid"
    assert outcome.arguments_summary == {"query": "球拍"}
    assert called is False


@pytest.mark.asyncio
async def test_private_address_is_blocked_without_development_exact_allowlist(monkeypatch):
    monkeypatch.delenv("PRODUCT_SOURCE_DEV_ALLOWLIST", raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    client = SafeProductHttpClient(base_url="http://localhost:9900", timeout_seconds=1, credential_reference=None, authentication_type="none")
    with pytest.raises(ProductSourceError, match="source_ssrf_blocked"):
        await client._validate_target("http://localhost:9900/api/categories")


@pytest.mark.asyncio
async def test_development_allowlist_is_exact_host_port(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("PRODUCT_SOURCE_DEV_ALLOWLIST", "localhost:9900")
    client = SafeProductHttpClient(base_url="http://localhost:9900", timeout_seconds=1, credential_reference=None, authentication_type="none")
    await client._validate_target("http://localhost:9900/api/categories")
    with pytest.raises(ProductSourceError, match="source_ssrf_blocked"):
        await client._validate_target("http://localhost:9901/api/categories")


def test_event_summary_cannot_persist_prompt_reasoning_or_raw_response():
    safe = safe_event_summary({"tool_name": "product.search_products", "result_count": 1, "prompt": "hidden", "reasoning_content": "hidden", "raw_response": {"retailprice": 1}})
    assert safe == {"tool_name": "product.search_products", "result_count": 1}


def test_context_envelope_metadata_excludes_prompt_and_secrets():
    config = SimpleNamespace(platform_user_id=7, settings_version=3, credential_version=2, allowed_tools=("product.search_products",), effective_prompt_hash="a" * 64, max_tokens=1024)
    snapshot = ContextBuilder.build(config=config, conversation_id=8, account_id="safe-ref", item_id="item", debug_session_id="debug", message_count=99, grounded_product_ids={"p1"}, source=None).snapshot()
    assert snapshot["message_window_count"] == 12
    assert "effective_prompt" not in snapshot and "credential_secret" not in snapshot and "api_key" not in snapshot


def _live_source():
    return SimpleNamespace(
        parameter_mapping_json={
            "categories": {},
            "search": {
                "query": "q", "category_re": "category_re", "brand": "brand",
                "usercode": "usercode", "fullname": "fullname", "category_id": "category_typeid",
                "include_children": "include_children", "only_in_stock": "only_in_stock",
                "only_updated": "only_updated", "updated_after": "updated_after", "sort": "sort",
                "limit": "limit", "offset": "offset",
            },
            "detail": {"product_id": "product_id"},
        },
        response_mapping_json={
            "categories": {
                "items_path": "items", "children_path": "children",
                "fields": {"category_id": "typeid", "name": "text", "path": "path", "parent_id": "partypeid", "level": "level", "direct_product_count": "direct_product_count", "subtree_product_count": "subtree_product_count"},
            },
            "search": {
                "items_path": "items", "total_path": "total", "limit_path": "limit",
                "offset_path": "offset", "has_more_path": "has_next",
                "fields": {
                    "product_id": "id", "title": "fullname", "brand": "brandname",
                    "sku": "usercode", "model_or_sku": "usercode", "category_id": "typeid",
                    "category_path": "matched_category_path_display", "availability_state": "qty",
                    "stock_quantity": "qty", "unit": "ptypeunit",
                    "specification": "standard", "image_available": "pic_url",
                    "updated_at": "modifiedtime_iso",
                },
            },
            "detail": {
                "items_path": "", "fields": {
                    "product_id": "id", "title": "fullname", "sku": "usercode",
                    "model_or_sku": "usercode", "category_id": "typeid",
                    "category_path": "matched_category_path_display", "availability_state": "qty",
                    "stock_quantity": "qty", "unit": "ptypeunit",
                    "specification": "standard", "image_available": "pic_url",
                    "updated_at": "modifiedtime_iso",
                },
            },
        },
        protected_price_mapping_json={"recprice": "recprice", "costprice": "costprice", "dprecprice": "dprecprice", "preprice": "preprice"},
    )


@pytest.mark.asyncio
async def test_router_exposes_only_platform_inputs_mapped_by_every_source(monkeypatch):
    first = _live_source()
    second = _live_source()
    second.parameter_mapping_json = deepcopy(second.parameter_mapping_json)
    second.parameter_mapping_json["search"].pop("brand")

    router = ProductSourceRouter(SimpleNamespace(), 7)

    async def resolve_all():
        return [first, second]

    monkeypatch.setattr(router, "resolve_all", resolve_all)

    categories_contract = await router.field_contract("product.list_categories")
    assert categories_contract.input_fields == frozenset()
    search_contract = await router.field_contract("product.search_products")
    assert "cursor" in search_contract.input_fields
    assert "offset" not in search_contract.input_fields
    assert "brand" not in search_contract.input_fields
    assert "query" in search_contract.input_fields
    assert "category_path" in search_contract.output_fields
    assert "availability_state" in search_contract.output_fields
    assert "unit" not in search_contract.output_fields


@pytest.mark.asyncio
async def test_live_inventory_mapping_exposes_stock_to_model_but_keeps_wholesale_pricing_only(monkeypatch):
    router = ProductSourceRouter(SimpleNamespace(), 7)
    router.source = _live_source()
    raw = {
        "total": 12, "limit": 10, "offset": 0, "has_next": True,
        "items": [{
            "id": "p-1", "fullname": "Wilson Clash V3 原价2180", "brandname": "",
            "usercode": "SKU-1", "typeid": "cat-1", "matched_category_path_display": ["球拍", "网球拍"],
            "qty": 3, "ptypeunit": "支", "standard": "", "comment": "", "pic_url": "", "modifiedtime_iso": "2026-07-01T00:00:00Z",
            "recprice": 100, "costprice": 80, "preprice": "128.5", "raw_json": "secret upstream",
        }],
    }

    async def request(capability, values):
        assert capability == "search"
        assert values["only_in_stock"] is True
        return raw, 200, 5

    monkeypatch.setattr(router, "_request", request)
    page = await router.catalog_page(ProductSearchInput(query="Clash", only_in_stock=True, limit=10))
    assert page.total == 12 and page.has_more is True
    assert page.items[0].title == "Wilson Clash V3"
    assert page.items[0].sku == "SKU-1"
    assert page.items[0].category_path == "球拍 / 网球拍"
    assert page.items[0].availability_state == "in_stock"
    assert page.items[0].stock_quantity == 3
    assert page.items[0].unit == "支"
    assert page.items[0].wholesale_price_yuan == "128.50"
    payload = page.model_dump()
    assert "recprice" not in str(payload) and "costprice" not in str(payload) and "raw_json" not in str(payload)
    model_rows, _ = await router.search_page(ProductSearchInput(query="Clash", only_in_stock=True, limit=10))
    assert model_rows[0].stock_quantity == 3
    assert model_rows[0].unit == "支"
    assert "wholesale_price_yuan" not in model_rows[0].model_dump()


@pytest.mark.asyncio
async def test_stable_product_tool_projects_model_or_sku_as_canonical_sku_alias(monkeypatch):
    router = ProductSourceRouter(SimpleNamespace(), 7)
    source = _live_source()
    source.response_mapping_json["search"]["fields"] = {
        "product_id": "id",
        "title": "fullname",
        "model_or_sku": "usercode",
    }
    router.source = source

    async def request(capability, values):
        assert capability == "search"
        return {
            "items": [{
                "id": "p-1",
                "fullname": "Clash 100L V3限定白玫瑰网球拍",
                "usercode": "W211211U1",
                "matched_category_path_compact": ["球拍", "网球拍"],
            }],
        }, 200, 1

    monkeypatch.setattr(router, "_request", request)
    outcome = await ProductToolRegistry.default().dispatch(
        "product.search_products",
        {"query": "Clash 100L V3", "limit": 3},
        allowed_tools={"product.search_products"},
        context=ProductToolContext(
            product_service=router,
            product_configured=True,
            known_product_ids=set(),
        ),
    )

    assert outcome.success is True
    item = outcome.payload["items"][0]
    assert item["model_or_sku"] == "W211211U1"
    assert item["sku"] == "W211211U1"
    assert "category_path" not in item
    assert "primary_category" not in item
    assert "secondary_category" not in item


@pytest.mark.asyncio
async def test_owner_catalog_detail_includes_stock_unit_and_wholesale_price(monkeypatch):
    router = ProductSourceRouter(SimpleNamespace(), 7)
    router.source = _live_source()
    raw = {
        "id": "p-1",
        "fullname": "Wilson Clash V3",
        "usercode": "SKU-1",
        "typeid": "cat-1",
        "matched_category_path_display": ["球拍", "网球拍"],
        "qty": 3,
        "ptypeunit": "支",
        "preprice": "128.5",
        "standard": "100平方英寸",
        "pic_url": "",
        "modifiedtime_iso": "2026-07-01T00:00:00Z",
    }

    async def request(capability, values):
        assert capability == "detail"
        assert values == {"product_id": "p-1"}
        return raw, 200, 1

    monkeypatch.setattr(router, "_request", request)
    item = await router.catalog_product("p-1")

    assert item.stock_quantity == 3
    assert item.unit == "支"
    assert item.wholesale_price_yuan == "128.50"


@pytest.mark.asyncio
async def test_live_inventory_numeric_yuan_prices_are_normalized_before_pricing(monkeypatch):
    policy = SimpleNamespace(
        pricing_basis_mode="cost_markup_v1",
        selected_cost_fields_json=["recprice", "preprice"],
    )

    class Result:
        def scalar_one_or_none(self):
            return policy

    class Session:
        async def execute(self, _statement):
            return Result()

    router = ProductSourceRouter(Session(), 7)
    router.source = _live_source()

    async def request(capability, values):
        assert capability == "detail"
        assert values["product_id"] == "p-1"
        return {
            "id": "p-1",
            "recprice": 840.0,
            "preprice": 850,
            "modifiedtime_iso": "2026-07-17T00:00:00Z",
        }, 200, 5

    monkeypatch.setattr(router, "_request", request)
    started = datetime.now(timezone.utc)
    protected = await router.protected_price("p-1")
    finished = datetime.now(timezone.utc)
    assert protected["cost_basis_fen"] == 85_000
    assert started <= protected["freshness_at"] <= finished


@pytest.mark.asyncio
async def test_catalog_brand_filter_falls_back_to_verified_full_text_for_legacy_rows(monkeypatch):
    router = ProductSourceRouter(SimpleNamespace(), 7)
    router.source = _live_source()
    calls = []

    async def request(capability, values):
        calls.append(values)
        if values.get("brand"):
            return {"items": [], "total": 0, "limit": 10, "offset": 0, "has_next": False}, 200, 5
        return {
            "items": [{"id": "p-wilson", "fullname": "Wilson Clash V3", "brandname": "", "usercode": "WR-1", "typeid": "cat", "matched_category_path_display": "网球拍", "qty": 2}],
            "total": 1, "limit": 10, "offset": 0, "has_next": False,
        }, 200, 5

    monkeypatch.setattr(router, "_request", request)
    page = await router.catalog_page(ProductSearchInput(query="V3", brand="Wilson", limit=10))
    assert [row.product_id for row in page.items] == ["p-wilson"]
    assert calls[0]["brand"] == "Wilson" and calls[0]["query"] == "V3"
    assert calls[1]["query"] == "Wilson V3" and calls[1].get("brand") is None


@pytest.mark.asyncio
async def test_live_category_tree_preserves_children_without_raw_fields(monkeypatch):
    router = ProductSourceRouter(SimpleNamespace(), 7)
    router.source = _live_source()

    async def request(capability, values):
        assert capability == "categories"
        return {"items": [{"typeid": "root", "text": "全部分类", "path": "全部分类", "level": 1, "direct_product_count": 4, "subtree_product_count": 37, "children": [{"typeid": "tennis", "text": "网球拍", "path": "球拍/网球拍", "partypeid": "root", "level": 2, "direct_product_count": 6, "subtree_product_count": 12, "children": []}], "raw_json": "hidden"}]}, 200, 5

    monkeypatch.setattr(router, "_request", request)
    rows = await router.category_tree()
    assert rows[0].children[0].name == "网球拍"
    assert rows[0].children[0].parent_id == "root"
    assert rows[0].direct_product_count == 4
    assert rows[0].subtree_product_count == 37
    assert rows[0].children[0].subtree_product_count == 12


@pytest.mark.asyncio
async def test_multi_source_search_and_detail_use_stable_source_scoped_ids(monkeypatch):
    sources = [SimpleNamespace(id=11), SimpleNamespace(id=22)]
    router = ProductSourceRouter(SimpleNamespace(), 7)
    children = {}

    class Child:
        def __init__(self, source_id):
            self.source_id = source_id

        async def search_page(self, payload):
            return [InternalProductFacts(
                product_id=f"p-{self.source_id}",
                title=f"商品 {self.source_id}",
                category_id="rackets",
                stock_quantity=self.source_id,
                unit="支",
            )], "exact"

        async def product(self, product_id):
            assert product_id == f"p-{self.source_id}"
            return InternalProductFacts(product_id=product_id, title=f"商品 {self.source_id}", category_id="rackets")

    async def resolve_all():
        return sources

    monkeypatch.setattr(router, "resolve_all", resolve_all)
    monkeypatch.setattr(router, "_child", lambda source: children.setdefault(source.id, Child(source.id)))

    rows, relation = await router.search_page(ProductSearchInput(query="商品", limit=5))
    assert relation == "exact"
    assert [row.product_id for row in rows] == ["src:11:p-11", "src:22:p-22"]
    assert [row.category_id for row in rows] == ["src:11:rackets", "src:22:rackets"]

    detail = await router.product("src:22:p-22")
    assert detail.product_id == "src:22:p-22"
    assert detail.category_id == "src:22:rackets"

from __future__ import annotations

from types import SimpleNamespace

import pytest

from common.agent.context_builder import ContextBuilder
from common.services.agent_execution_events import safe_event_summary
from common.services.product_source_router import ProductSourceError, SafeProductHttpClient, validate_endpoint_path, validate_source_mapping
from common.schemas.product_intelligence import ProductSearchInput
from common.services.product_source_router import ProductSourceRouter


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
                    "specification": "standard", "image_available": "pic_url",
                    "updated_at": "modifiedtime_iso",
                },
            },
        },
        protected_price_mapping_json={"recprice": "recprice", "costprice": "costprice", "dprecprice": "dprecprice", "preprice": "preprice"},
    )


@pytest.mark.asyncio
async def test_live_inventory_mapping_has_owner_admin_wholesale_but_model_stays_price_free(monkeypatch):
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
    assert "stock_quantity" not in model_rows[0].model_dump()
    assert "unit" not in model_rows[0].model_dump()
    assert "wholesale_price_yuan" not in model_rows[0].model_dump()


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

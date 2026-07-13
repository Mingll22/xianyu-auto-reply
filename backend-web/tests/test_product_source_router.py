from __future__ import annotations

from types import SimpleNamespace

import pytest

from common.agent.context_builder import ContextBuilder
from common.services.agent_execution_events import safe_event_summary
from common.services.product_source_router import ProductSourceError, SafeProductHttpClient, validate_endpoint_path, validate_source_mapping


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

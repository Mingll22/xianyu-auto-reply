"""商品情报错误契约：新写入小写、历史读取兼容、绝不携带原始上游内容。"""
from __future__ import annotations

import asyncio
import json

import pytest

from common.services import product_intelligence_service as module
from common.services.product_intelligence_service import (
    ProductIntelligenceError,
    ProductIntelligenceService,
    normalize_product_intelligence_error_code,
    product_intelligence_error_contract,
)


class _Content:
    def __init__(self, body: bytes): self.body = body
    async def iter_chunked(self, _size): yield self.body


class _Response:
    def __init__(self, status: int, body: bytes = b'{"items": []}'):
        self.status, self.content = status, _Content(body)


class _Request:
    def __init__(self, value): self.value = value
    async def __aenter__(self):
        if isinstance(self.value, BaseException): raise self.value
        return self.value
    async def __aexit__(self, *_args): return False


class _Client:
    def __init__(self, responses, **_kwargs): self.responses = responses
    async def __aenter__(self): return self
    async def __aexit__(self, *_args): return False
    def get(self, *_args, **_kwargs): return _Request(self.responses.pop(0))


@pytest.mark.parametrize(("base_url", "code"), [
    ("", "product_intelligence_not_configured"),
    ("ftp://inventory.example", "product_intelligence_invalid_configuration"),
    ("http://user:password@inventory.example", "product_intelligence_invalid_configuration"),
])
@pytest.mark.asyncio
async def test_configuration_failures_are_lowercase_and_safe(base_url, code):
    with pytest.raises(ProductIntelligenceError) as raised:
        await ProductIntelligenceService(base_url=base_url)._get('/api/products')
    assert raised.value.code == code
    contract = product_intelligence_error_contract(raised.value.code)
    assert contract and contract['code'] == code
    assert 'password' not in json.dumps(contract, ensure_ascii=False)


@pytest.mark.parametrize(("status", "expected", "retryable"), [
    (400, "product_intelligence_upstream_client_error", False),
    (401, "product_intelligence_upstream_client_error", False),
    (403, "product_intelligence_upstream_client_error", False),
    (404, "product_intelligence_upstream_client_error", False),
    (422, "product_intelligence_upstream_client_error", False),
    (502, "product_intelligence_upstream_server_error", True),
    (503, "product_intelligence_upstream_server_error", True),
    (504, "product_intelligence_upstream_server_error", True),
])
@pytest.mark.asyncio
async def test_http_errors_are_classified_without_response_body(monkeypatch, status, expected, retryable):
    responses = [_Response(status), _Response(status)] if retryable else [_Response(status)]
    monkeypatch.setattr(module.aiohttp, 'ClientSession', lambda **kwargs: _Client(responses, **kwargs))
    async def no_wait(_delay): return None
    monkeypatch.setattr(module.asyncio, 'sleep', no_wait)
    with pytest.raises(ProductIntelligenceError) as raised:
        await ProductIntelligenceService(base_url='http://inventory.example')._get('/api/products')
    assert raised.value.code == expected
    assert product_intelligence_error_contract(expected)['retryable'] is retryable


@pytest.mark.asyncio
async def test_dns_or_connection_failure_and_timeout_are_retryable(monkeypatch):
    async def no_wait(_delay): return None
    monkeypatch.setattr(module.asyncio, 'sleep', no_wait)
    monkeypatch.setattr(module.aiohttp, 'ClientSession', lambda **kwargs: _Client([module.aiohttp.ClientConnectorError(None, OSError()), module.aiohttp.ClientConnectorError(None, OSError())], **kwargs))
    with pytest.raises(ProductIntelligenceError, match='product_intelligence_unreachable'):
        await ProductIntelligenceService(base_url='http://inventory.example')._get('/api/products')
    monkeypatch.setattr(module.aiohttp, 'ClientSession', lambda **kwargs: _Client([asyncio.TimeoutError(), asyncio.TimeoutError()], **kwargs))
    with pytest.raises(ProductIntelligenceError, match='product_intelligence_timeout'):
        await ProductIntelligenceService(base_url='http://inventory.example')._get('/api/products')


@pytest.mark.asyncio
async def test_schema_error_and_empty_results_are_distinct(monkeypatch):
    monkeypatch.setattr(module.aiohttp, 'ClientSession', lambda **kwargs: _Client([_Response(200, b'{"items": {}}')], **kwargs))
    with pytest.raises(ProductIntelligenceError, match='product_intelligence_schema_error'):
        await ProductIntelligenceService(base_url='http://inventory.example')._search_candidate(type('Input', (), {'brand': None, 'category_id': None, 'include_children': True, 'page_size': 5})(), 'Wilson')
    monkeypatch.setattr(module.aiohttp, 'ClientSession', lambda **kwargs: _Client([_Response(200, b'{"items": []}')], **kwargs))
    rows = await ProductIntelligenceService(base_url='http://inventory.example')._search_candidate(type('Input', (), {'brand': None, 'category_id': None, 'include_children': True, 'page_size': 5})(), 'Wilson')
    assert rows == []
    assert product_intelligence_error_contract('product_intelligence_empty_result')['message'] == '未找到匹配的商品'


def test_legacy_codes_normalize_without_mutating_historical_rows():
    assert normalize_product_intelligence_error_code('PRODUCT_INTELLIGENCE_NOT_CONFIGURED') == 'product_intelligence_not_configured'
    assert normalize_product_intelligence_error_code('TOOL_ARGUMENT_GROUNDING_FAILED') == 'tool_argument_grounding_failed'
    contract = product_intelligence_error_contract('PRODUCT_INTELLIGENCE_NOT_CONFIGURED')
    assert contract == product_intelligence_error_contract('product_intelligence_not_configured')
    assert set(contract) == {'code', 'message', 'stage', 'retryable', 'action', 'safe_detail'}

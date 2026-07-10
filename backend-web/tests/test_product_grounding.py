"""系列/版本搜索与 Agent 商品依据均使用 Mock，不触发 Provider 或发送。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from common.agent.runtime import AgentRuntime
from common.schemas.product_intelligence import ProductOut
from common.services.product_intelligence_service import (
    ProductIntelligenceService,
    build_product_search_candidates,
    normalize_product_query,
    rank_product_matches,
)


def product(id: str, title: str, **kwargs) -> ProductOut:
    return ProductOut(id=id, title=title, **kwargs)


def test_query_normalization_handles_case_space_and_separators():
    assert normalize_product_query("  Clash   V3 ") == "Clash V3"
    assert normalize_product_query("Clash-V3 / 100L") == "Clash V3 100L"
    assert normalize_product_query("Ｃｌａｓｈ　Ｖ３") == "Clash V3"


def test_candidates_keep_v3_without_assuming_clash():
    assert build_product_search_candidates("V3") == ["V3"]
    assert "Clash V3" not in build_product_search_candidates("V3")


def test_candidates_add_only_confirmed_wilson_alias():
    candidates = build_product_search_candidates("威尔胜 Clash")
    assert candidates[0] == "威尔胜 Clash"
    assert "Wilson Clash" in candidates
    assert len(candidates) <= 4


def test_rank_full_phrase_and_all_tokens_before_partial_match():
    rows = [
        product("partial", "Wilson Clash V2 100"),
        product("exact", "Wilson Clash V3 100L"),
        product("version", "V3 Clash 100"),
    ]
    assert [row.id for row in rank_product_matches(rows, "Clash V3")][:2] == ["exact", "version"]


def test_rank_is_deterministic_and_ignores_price_and_quantity():
    rows = [
        product("b", "Clash V3", reference_price=1, reported_quantity=99),
        product("a", "Clash V3", reference_price=9999, reported_quantity=0),
    ]
    assert [row.id for row in rank_product_matches(rows, "Clash V3")] == ["a", "b"]


@pytest.mark.asyncio
async def test_search_merges_deduplicates_and_caps_public_response(monkeypatch):
    service = ProductIntelligenceService(base_url="http://unused")
    calls = []
    rows = [product("same", "Wilson Clash V3"), product("other", "Wilson Clash V2")]

    async def candidate(_payload, query):
        calls.append(query)
        return rows if query != "Wilson Clash" else [rows[0]]

    monkeypatch.setattr(service, "_search_candidate", candidate)
    result = await service.search(SimpleNamespace(query="威尔胜 Clash", page_size=20, brand=None, category_id=None, include_children=True))
    assert len(result) == 2
    assert len(calls) <= 4
    assert {row.id for row in result} == {"same", "other"}


def test_safe_product_grounding_whitelists_only_allowed_fields():
    row = product("safe-id", "Wilson Clash V3", brand="Wilson", category_path="球拍/网球拍", reference_price=2390, reported_quantity=5, sku="private-sku", specification="private-spec")
    summary = AgentRuntime._safe_product_matches([row])[0]
    assert summary == {"product_id": "safe-id", "title": "Wilson Clash V3", "brand": "Wilson", "category_path": "球拍/网球拍", "reference_price": 2390, "reported_quantity": 5}
    assert "sku" not in summary and "specification" not in summary


def test_reply_validation_rejects_internal_fields_and_unsafe_promises():
    assert AgentRuntime._validate_reply("这是系统参考价格，实际请人工确认。")
    for text in ("reported_quantity 是 5", "保证有货", "最低价是 100", "raw_json"):
        assert AgentRuntime._validate_reply(text) is None

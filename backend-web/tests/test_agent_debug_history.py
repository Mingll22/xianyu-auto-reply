"""Debug history response helpers must remain privacy-safe and deterministic."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.dialects import sqlite

from app.api.routes.agent import _debug_conversation_conditions, _debug_title, _historical_trace_event, _safe_error, _safe_product_grounding
from common.agent.product_tools import safe_historical_debug_message_content
from common.models import AgentConversation


def test_debug_history_title_normalizes_and_bounds_first_user_message():
    assert _debug_title("  Wilson\n网球拍  ") == "Wilson 网球拍"
    assert _debug_title(None) == "未命名调试会话"
    assert _debug_title("测" * 31) == f"{'测' * 30}…"


def test_historical_trace_keeps_only_safe_whitelisted_fields():
    event = _historical_trace_event(
        3, "provider_call", "success", "Provider 调用", "模型调用完成", "2026-07-10T00:00:00Z",
        provider_call_index=1, prompt_tokens=12,
        api_key="must-not-leak", Authorization="must-not-leak", reasoning_content="must-not-leak",
        raw_json={"must": "not leak"}, request={"must": "not leak"},
    )
    assert event["provider_call_index"] == 1
    assert event["prompt_tokens"] == 12
    assert not {"api_key", "Authorization", "reasoning_content", "raw_json", "request"} & set(event)


def test_product_grounding_projects_only_safe_fields():
    query, matches = _safe_product_grounding({
        "query": "Clash V3", "products": [{
            "product_id": "safe", "title": "Wilson Clash V3", "brand": "Wilson",
            "model_or_sku": "SKU-3", "category_path": "球拍", "availability_state": "unknown", "image_available": True,
            "reference_price": 2390, "reported_quantity": 5,
            "raw_json": {"secret": 1}, "cost": 1, "barcode": "private",
        }],
    })
    assert query == "Clash V3"
    assert matches == [{"product_id": "safe", "title": "Wilson Clash V3", "brand": "Wilson", "model_or_sku": "SKU-3", "category_path": "球拍", "availability_state": "unknown", "image_available": True, "updated_at": None, "specification": None}]


def test_history_product_grounding_drops_price_derived_title_without_dropping_model_digits():
    _, matches = _safe_product_grounding({"products": [{
        "product_id": "safe", "title": "Wilson Clash V3 100L 原价 1999元", "brand": "Wilson",
    }]})
    assert matches[0]["title"] == "Wilson Clash V3 100L"


def test_historical_uppercase_product_error_gets_safe_lowercase_contract():
    error = _safe_error("PRODUCT_INTELLIGENCE_NOT_CONFIGURED")
    assert error == {
        "code": "product_not_configured",
        "message": "商品查询服务未配置",
        "stage": "tool_execution",
        "retryable": False,
        "action": "请在当前用户配置商品查询服务。",
        "safe_detail": "当前用户未配置或未启用商品服务。",
    }


def test_debug_session_query_is_scoped_to_the_current_admin_prefix():
    statement = select(AgentConversation.id).where(*_debug_conversation_conditions(42))
    compiled = str(statement.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))

    assert "debug:42" in compiled
    assert "debug:42:%" in compiled
    assert "debug:41" not in compiled


def test_historical_debug_message_projection_preserves_buyer_input_but_hides_legacy_internal_price_reply():
    buyer_message = "这个参考价格还能便宜吗？V3 100L 2025款 16×19，1090 元可以吗？"
    legacy_reply = "系统参考价格 1090 元，成本价 800 元，利润 290 元。"

    assert safe_historical_debug_message_content("user", buyer_message) == buyer_message
    assert safe_historical_debug_message_content("assistant", legacy_reply) == "旧版回复包含未验证价格信息，已隐藏"


def test_historical_debug_message_projection_fails_closed_for_legacy_tool_and_unknown_price_content_without_removing_model_numbers():
    assert safe_historical_debug_message_content("tool", "reference_price=1999; preprice=1800") == "旧版商品记录已安全隐藏内部价格信息"
    assert safe_historical_debug_message_content("legacy", "recprice 1999") == "旧版商品记录已安全隐藏内部价格信息"
    assert safe_historical_debug_message_content("assistant", "Clash V3 100L 2025款 16×19") == "Clash V3 100L 2025款 16×19"

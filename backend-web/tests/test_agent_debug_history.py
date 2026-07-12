"""Debug history response helpers must remain privacy-safe and deterministic."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.dialects import sqlite

from app.api.routes.agent import _debug_conversation_conditions, _debug_title, _historical_trace_event, _safe_error, _safe_product_grounding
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
        "query": "Clash V3", "top_matches": [{
            "product_id": "safe", "title": "Wilson Clash V3", "brand": "Wilson",
            "category_path": "球拍", "reference_price": 2390, "reported_quantity": 5,
            "raw_json": {"secret": 1}, "cost": 1, "barcode": "private",
        }],
    })
    assert query == "Clash V3"
    assert matches == [{"product_id": "safe", "title": "Wilson Clash V3", "brand": "Wilson", "category_path": "球拍", "reference_price": 2390, "reported_quantity": 5}]


def test_historical_uppercase_product_error_gets_safe_lowercase_contract():
    error = _safe_error("PRODUCT_INTELLIGENCE_NOT_CONFIGURED")
    assert error == {
        "code": "product_intelligence_not_configured",
        "message": "商品查询服务未配置",
        "stage": "tool_execution",
        "retryable": False,
        "action": "请检查 backend-web 与 websocket 的商品服务配置是否一致。",
        "safe_detail": "当前运行环境未加载有效的商品服务配置。",
    }


def test_debug_session_query_is_scoped_to_the_current_admin_prefix():
    statement = select(AgentConversation.id).where(*_debug_conversation_conditions(42))
    compiled = str(statement.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))

    assert "debug:42" in compiled
    assert "debug:42:%" in compiled
    assert "debug:41" not in compiled

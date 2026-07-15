from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from common.agent.context_builder import ContextHistoryMessage, merge_context_history, stable_prefix_hash
from common.agent.policies import (
    ReplyGroupError,
    default_safety_policy_rules,
    normalize_reply_group,
    public_sales_policy_snapshot,
    validate_safety_policy_rules,
)
from common.agent.pricing import PricingError, aggregate_cost_basis_fen, minimum_sale_price_fen
from common.schemas.product_intelligence import derive_category_semantics
from common.services.agent_global_service import AgentObservabilityService


def test_cost_markup_v1_uses_max_positive_without_float_math() -> None:
    result = aggregate_cost_basis_fen(
        {"recprice": "80.00", "costprice": "102.35", "dprecprice": "0", "preprice": "-1"},
        ("recprice", "costprice", "dprecprice", "preprice"),
    )
    assert result == 10_235
    assert minimum_sale_price_fen(result, 1_000, 5_000, 1_200) == 16_435


@pytest.mark.parametrize("values", [{}, {"recprice": "0"}, {"recprice": "-1"}, {"recprice": None}])
def test_cost_basis_rejects_missing_zero_and_negative_values(values: dict[str, object]) -> None:
    with pytest.raises(PricingError, match="pricing_source_invalid"):
        aggregate_cost_basis_fen(values, ("recprice",))


def test_safety_registry_locks_system_rules_and_versions_defaults() -> None:
    rules = default_safety_policy_rules()
    assert len([rule for rule in rules if rule["hard_rule"]]) == 6
    assert {rule["code"] for rule in rules} >= {
        "grounded_product_claims",
        "quote_bound_prices",
        "plain_text_reply",
        "single_clarifying_question",
    }
    tampered = [dict(rule) for rule in rules]
    next(rule for rule in tampered if rule["hard_rule"])["enabled"] = False
    with pytest.raises(ValueError, match="hard_rule_locked"):
        validate_safety_policy_rules(tampered)


def test_public_sales_policy_snapshot_excludes_private_pricing_fields() -> None:
    snapshot = public_sales_policy_snapshot(
        {
            "version": 4,
            "shipping_policy": "unconfirmed",
            "shipping_bearer": "unconfirmed",
            "dispatch_policy": "unconfirmed",
            "after_sales_policy": "manual_confirmation",
            "return_policy": "manual_confirmation",
            "selected_cost_fields_json": ["recprice"],
            "minimum_profit_rate_bps": 1_000,
            "min_absolute_profit_fen": 5_000,
        }
    )
    text = str(snapshot).casefold()
    assert snapshot["shipping_policy"] == "unconfirmed"
    assert "recprice" not in text
    assert "profit" not in text
    assert "5000" not in text


def test_reply_group_is_one_canonical_turn_with_bounded_segments() -> None:
    group = normalize_reply_group(" 这款有现货；；价格需要进一步确认；请问你需要几支？ ", source_run_id=9)
    assert group.canonical_text == "这款有现货；价格需要进一步确认；请问你需要几支？"
    assert group.segments == ("这款有现货", "价格需要进一步确认", "请问你需要几支？")
    assert group.segment_count == 3
    assert group.source_run_id == 9


@pytest.mark.parametrize("text", ["！！！", "a；b；c；d", "x" * 61, "正常；" + "x" * 61])
def test_reply_group_rejects_unsafe_segment_shapes(text: str) -> None:
    with pytest.raises(ReplyGroupError):
        normalize_reply_group(text, source_run_id=1)


def test_history_merge_prefers_session_deduplicates_and_merges_reply_fragments() -> None:
    t0 = datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc)
    external = [
        ContextHistoryMessage(2, "buyer", "你好", t0, "external", external_message_id="m1"),
        ContextHistoryMessage(2, "assistant", "第一段", t0 + timedelta(seconds=1), "external", external_message_id="m2", reply_group_id="g1"),
        ContextHistoryMessage(2, "assistant", "第二段", t0 + timedelta(seconds=2), "external", external_message_id="m3", reply_group_id="g1"),
    ]
    session = [
        ContextHistoryMessage(2, "buyer", "你好", t0, "session", external_message_id="m1"),
        ContextHistoryMessage(2, "assistant", "第一段；第二段", t0 + timedelta(seconds=2), "session", external_message_id="canonical-g1", reply_group_id="g1"),
    ]
    result = merge_context_history(owner_id=2, external_history=external, session_history=session, max_messages=12)
    assert [(m.role, m.content) for m in result.messages] == [("buyer", "你好"), ("assistant", "第一段；第二段")]
    assert result.deduplicated_count == 3
    assert result.reply_group_count == 1
    assert result.truncated is False


def test_history_merge_hash_fallback_owner_isolation_and_truncation() -> None:
    now = datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc)
    duplicate = ContextHistoryMessage(2, "buyer", "  同一 内容 ", now, "external")
    session = ContextHistoryMessage(2, "buyer", "同一 内容", now, "session")
    result = merge_context_history(owner_id=2, external_history=[duplicate], session_history=[session], max_messages=1)
    assert len(result.messages) == 1
    assert result.deduplicated_count == 1
    with pytest.raises(ValueError, match="owner_scope_mismatch"):
        merge_context_history(owner_id=2, external_history=[ContextHistoryMessage(3, "buyer", "x", now, "external")], session_history=[])


def test_cache_stable_prefix_hash_ignores_dynamic_history() -> None:
    prefix = ["platform-v1", "business-v3", "sales-v4", "safety-v2", "tools-v7"]
    assert stable_prefix_hash(prefix) == stable_prefix_hash(list(prefix))
    assert stable_prefix_hash(prefix) != stable_prefix_hash(prefix + ["buyer question"])


def test_category_semantics_uses_compact_path_and_complete_name() -> None:
    semantics = derive_category_semantics(
        display_name="BABOLAT PURE AERO 2026 网球拍",
        matched_category_path_compact=["BABOLAT百保力", "babolat网球拍"],
    )
    assert semantics.display_name == "BABOLAT PURE AERO 2026 网球拍"
    assert semantics.category_path == "BABOLAT百保力 / babolat网球拍"
    assert semantics.primary_category == "BABOLAT百保力"
    assert semantics.secondary_category == "babolat网球拍"


def test_health_matrix_has_exact_bucket_contracts() -> None:
    assert AgentObservabilityService._range_definition("24h") == (24, timedelta(hours=1))
    assert AgentObservabilityService._range_definition("7d") == (21, timedelta(hours=8))
    assert AgentObservabilityService._range_definition("30d") == (90, timedelta(hours=8))


def test_health_bucket_reports_cache_p95_and_tool_results() -> None:
    start = datetime(2026, 7, 15, tzinfo=timezone.utc)
    end = start + timedelta(hours=1)
    providers = [
        SimpleNamespace(success=True, latency_ms=100, prompt_tokens=100, completion_tokens=20, cached_prompt_tokens=40, total_tokens=120, finished_at=end),
        SimpleNamespace(success=False, latency_ms=300, prompt_tokens=0, completion_tokens=0, cached_prompt_tokens=0, total_tokens=0, finished_at=end),
    ]
    runs = [
        SimpleNamespace(status="generated", total_duration_ms=100, completed_at=end, finished_at=end),
        SimpleNamespace(status="validation_failed", total_duration_ms=900, completed_at=end, finished_at=end),
    ]
    tools = [
        SimpleNamespace(success=True, latency_ms=40, tool_name="product.search_products", result_summary_json={"result_count": 3}, created_at=end),
        SimpleNamespace(success=False, latency_ms=60, tool_name="product.search_products", result_summary_json={}, created_at=end),
    ]
    bucket = AgentObservabilityService._metric_bucket(start, end, providers, runs, tools)
    assert bucket.agent_success_rate == 0.5
    assert bucket.agent_p95_latency_ms == 900
    assert bucket.cache_rate == 0.4
    assert bucket.tool_result_count == 3
    assert bucket.tool_name_summary == {"product.search_products": 2}

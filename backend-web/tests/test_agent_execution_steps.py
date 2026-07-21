"""Execution step projection keeps historical debug diagnostics safe and ordered."""

import hashlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.routes.agent import _safe_error
from app.services.agent_execution_steps import build_execution_steps, build_persisted_execution_steps


NOW = datetime(2026, 7, 12, tzinfo=timezone.utc)


def provider(identifier, phase, *, success=True):
    return SimpleNamespace(
        id=identifier, phase=phase, success=success, provider_preset="deepseek_official",
        model="deepseek-chat", request_type="debug_agent", credential_version=3,
        started_at=NOW + timedelta(seconds=identifier), finished_at=NOW + timedelta(seconds=identifier, milliseconds=12),
        latency_ms=12, prompt_tokens=10, completion_tokens=2, total_tokens=12,
        finish_reason="stop", tool_call_count=1 if phase == "decision" else 0, error_code=None,
    )


def tool(identifier=1):
    return SimpleNamespace(
        id=identifier, sequence_no=identifier, tool_name="product.search_products", success=True,
        created_at=NOW + timedelta(seconds=2), latency_ms=4, error_code=None,
        arguments_json={"query": "Wilson", "barcode": "must-not-leak", "limit": 5},
        result_summary_json={"result_count": 1, "products": [{
            "product_id": "p-1", "title": "Wilson", "brand": "Wilson", "category_path": "球拍",
            "reference_price": 1999, "reported_quantity": 2, "raw_json": {"token": "must-not-leak"},
            "costprice": 1, "barcode": "must-not-leak",
        }]},
    )


def run(status="generated", error_code=None):
    return SimpleNamespace(
        status=status, error_code=error_code, run_source="debug_console", settings_version=4,
        credential_version=3, effective_prompt_hash="prompt-hash", resolved_config_hash="config-hash",
        started_at=NOW, finished_at=NOW + timedelta(seconds=5),
    )


def test_tool_run_orders_decision_tool_final_validation_and_result():
    steps = build_execution_steps(run(), [provider(1, "decision"), provider(2, "final_generation")], [tool()], _safe_error, history_message_count=2)

    assert [(step["kind"], step["phase"]) for step in steps] == [
        ("context_build", None), ("provider_call", "decision"), ("tool_call", None),
        ("provider_call", "final_generation"), ("output_validation", None), ("run_result", None),
    ]
    assert [step["sequence"] for step in steps] == list(range(1, len(steps) + 1))


def test_historical_phase_inference_is_explicit_and_ambiguous_calls_stay_legacy():
    inferred_steps = build_execution_steps(run(), [provider(1, None)], [], _safe_error)
    ambiguous_steps = build_execution_steps(run(), [provider(1, "debug_manual"), provider(2, None)], [], _safe_error)
    inferred = inferred_steps[1]
    ambiguous = ambiguous_steps[1]

    assert inferred["phase"] == "final_generation"
    assert inferred["phase_inferred"] is True
    assert ambiguous["phase"] == "legacy_call"
    assert ambiguous["phase_inferred"] is True
    assert all(step["phase_inferred"] is False for step in inferred_steps if step["kind"] != "provider_call")


def test_correction_places_the_first_failed_validation_before_correction():
    steps = build_execution_steps(run(), [provider(1, "final_generation"), provider(2, "output_correction")], [], _safe_error)

    assert [(step["kind"], step["phase"], step["status"]) for step in steps] == [
        ("context_build", None, "success"), ("provider_call", "final_generation", "success"),
        ("output_validation", None, "failed"), ("provider_call", "output_correction", "success"),
        ("output_validation", None, "success"), ("run_result", None, "success"),
    ]


def test_step_details_are_allowlisted_and_do_not_leak_raw_provider_or_product_fields():
    steps = build_execution_steps(run(), [provider(1, "decision"), provider(2, "final_generation")], [tool()], _safe_error)
    tool_detail = next(step["detail"] for step in steps if step["kind"] == "tool_call")
    rendered = repr(steps)

    assert tool_detail["arguments"] == {"query": "Wilson", "limit": 5}
    assert "reasoning_content" not in rendered
    assert "raw_json" not in rendered
    assert "barcode" not in rendered
    assert "costprice" not in rendered
    assert "must-not-leak" not in rendered


def test_historical_tool_projection_normalizes_name_and_fails_closed_on_price_title():
    historical = tool()
    historical.tool_name = "search_products"
    historical.result_summary_json["products"][0]["title"] = "Wilson Clash V3 原价 1999 元"

    steps = build_execution_steps(run(), [], [historical], _safe_error)
    detail = next(step["detail"] for step in steps if step["kind"] == "tool_call")

    assert detail["tool_name"] == "product.search_products"
    assert detail["products"][0]["title"] == "Wilson Clash V3"


def test_historical_title_keeps_legitimate_model_numbers():
    historical = tool()
    historical.result_summary_json["products"][0]["title"] = "Clash V3 100L 2025款 16×19"

    steps = build_execution_steps(run(), [], [historical], _safe_error)
    detail = next(step["detail"] for step in steps if step["kind"] == "tool_call")

    assert detail["products"][0]["title"] == "Clash V3 100L 2025款 16×19"


def test_persisted_parallel_tool_children_keep_safe_product_evidence_only():
    def event(sequence, event_type, status, summary):
        return SimpleNamespace(
            id=sequence, run_id=433, sequence=sequence, event_type=event_type,
            phase="tool", status=status, safe_summary_json=summary,
            started_at=NOW, completed_at=NOW, latency_ms=8, error_code=None,
        )

    child_calls = [{
        "tool_call_id": "call-1",
        "tool_name": "search_products",
        "arguments": {"query": "Clash V3", "barcode": "private"},
        "output": {
            "result_count": 1,
            "products": [{
                "product_id": "safe-1",
                "title": "Wilson Clash V3",
                "availability_state": "in_stock",
                "stock_quantity": 56,
                "unit": "支",
                "preprice": 100,
                "raw_json": {"token": "private"},
            }],
        },
        "latency_ms": "invalid-history-value",
        "status": "success",
    }]
    steps = build_persisted_execution_steps([
        event(10, "tool_group_started", "running", {
            "span_id": "run-433:tool:1:1", "child_calls": child_calls,
        }),
        event(11, "tool_group_completed", "success", {
            "span_id": "run-433:tool:1:1", "child_calls": child_calls,
        }),
    ], _safe_error)

    detail = steps[0]["detail"]
    assert detail["child_calls"][0]["tool_name"] == "product.search_products"
    assert detail["child_calls"][0]["arguments"] == {"query": "Clash V3"}
    assert detail["child_calls"][0]["latency_ms"] == 0
    assert detail["child_calls"][0]["output"]["products"][0]["title"] == "Wilson Clash V3"
    rendered = repr(detail)
    assert "stock_quantity" not in rendered and "'unit'" not in rendered
    assert "preprice" not in rendered and "raw_json" not in rendered


def test_persisted_provider_history_summarizes_truncated_legacy_tool_json():
    event = SimpleNamespace(
        id=1, run_id=433, sequence=1, event_type="provider_final_completed",
        phase="final_generation", status="success",
        safe_summary_json={
            "safe_history": [{
                "role": "tool",
                "content": '{"items":[{"product_id":"safe-1","title":"Wilson Clash V3","stock_quantity":56,"unit":"支"}',
            }],
            "assistant_content": "候选回答",
        },
        started_at=NOW, completed_at=NOW, latency_ms=8, error_code=None,
    )

    steps = build_persisted_execution_steps([event], _safe_error)
    content = steps[0]["detail"]["safe_history"][0]["content"]

    assert "Wilson Clash V3" in content
    assert "stock_quantity" not in content and '"unit"' not in content
    assert "56" not in content


def test_errors_are_lowercase_and_unknown_errors_use_safe_fallback():
    assert _safe_error("PRODUCT_INTELLIGENCE_TIMEOUT")["code"] == "product_timeout"
    assert _safe_error("OUTPUT_VALIDATION_FAILED")["message"] == "回复未通过安全输出校验"
    assert _safe_error("UNEXPECTED-THING") == {
        "code": "unexpected_thing", "message": "Agent 运行失败", "stage": "provider_call",
        "retryable": False, "action": "请查看本次运行的安全诊断信息。", "safe_detail": "系统未能识别具体失败类型。",
    }


def test_tool_failure_is_not_repeated_as_validation_root_error():
    failed_tool = tool()
    failed_tool.success = False
    failed_tool.error_code = "PRODUCT_INTELLIGENCE_NOT_CONFIGURED"
    steps = build_execution_steps(
        run(status="tool_failed", error_code="PRODUCT_INTELLIGENCE_NOT_CONFIGURED"),
        [provider(1, "decision")],
        [failed_tool],
        _safe_error,
    )

    tool_step = next(step for step in steps if step["kind"] == "tool_call")
    validation_step = next(step for step in steps if step["kind"] == "output_validation")
    assert tool_step["error"]["code"] == "product_not_configured"
    assert validation_step["error"] is None
    assert validation_step["detail"]["error"] is None


def test_validation_failure_keeps_unknown_safe_error_on_validation_step():
    steps = build_execution_steps(
        run(status="validation_failed", error_code="CHAT_REPLY_UNSAFE_PROMISE"),
        [provider(1, "final_generation")],
        [],
        _safe_error,
    )

    validation_step = next(step for step in steps if step["kind"] == "output_validation")
    assert validation_step["error"]["code"] == "chat_reply_unsafe_promise"
    assert validation_step["detail"]["error"]["message"] == "Agent 运行失败"


def test_persisted_projector_merges_pairs_and_keeps_raw_sequence_gaps() -> None:
    def event(sequence, event_type, *, phase=None, status="success", summary=None, error_code=None):
        return SimpleNamespace(id=sequence, run_id=308, sequence=sequence, event_type=event_type, phase=phase, status=status, safe_summary_json=summary or {}, started_at=NOW, completed_at=NOW, latency_ms=12, error_code=error_code)

    events = [
        event(1, "request_received"), event(2, "user_scope_resolved"),
        event(4, "provider_decision_started", phase="decision", status="running", summary={"attempt": 1, "provider_call_index": 1}),
        event(6, "provider_decision_completed", phase="decision", summary={"attempt": 1, "provider_call_index": 1}),
        event(8, "output_validation_started", phase="output_validation", status="running", summary={"attempt": 1}),
        event(10, "output_validation_failed", phase="output_validation", status="failed", summary={"attempt": 1, "validation_code": "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM"}, error_code="output_validation_failed"),
        event(11, "run_failed", status="failed", error_code="output_validation_failed"),
    ]

    steps = build_persisted_execution_steps(events, _safe_error)
    assert [step["display_order"] for step in steps] == [1, 2, 3, 4]
    assert [(step["event_sequence_start"], step["event_sequence_end"]) for step in steps] == [(1, 1), (2, 2), (4, 6), (8, 10)]
    assert steps[-1]["title"] == "回复安全校验"
    assert steps[-1]["status"] == "failed"
    assert all(step["title"] != "Run 失败" for step in steps)


def test_span_pairing_produces_one_failed_step_with_duration_and_parent() -> None:
    def event(sequence, event_type, status, *, latency=None):
        return SimpleNamespace(
            id=sequence, run_id=501, sequence=sequence, event_type=event_type,
            phase="output_revalidation", status=status,
            safe_summary_json={
                "span_id": "run-501:output_revalidation:2:2",
                "parent_span_id": "run-501:environment_load:1:1",
                "operation_kind": "output_revalidation",
                "operation_index": 2,
                "attempt": 2,
                "validation_code": "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM",
            },
            started_at=NOW,
            completed_at=NOW + timedelta(milliseconds=latency or 0),
            latency_ms=latency,
            error_code="output_validation_failed" if status == "failed" else None,
        )

    steps = build_persisted_execution_steps([
        event(21, "output_validation_started", "running"),
        event(24, "output_validation_failed", "failed", latency=18),
    ], _safe_error)

    assert len(steps) == 1
    assert steps[0]["title"] == "回复安全复验"
    assert steps[0]["status"] == "failed"
    assert steps[0]["duration_ms"] == 18
    assert steps[0]["detail"]["span_id"] == "run-501:output_revalidation:2:2"
    assert steps[0]["detail"]["parent_span_id"] == "run-501:environment_load:1:1"


def test_run_failure_closes_a_dangling_validation_start_as_inferred_failure() -> None:
    def event(sequence, event_type, status, *, summary=None, error_code=None):
        return SimpleNamespace(
            id=sequence, run_id=433, sequence=sequence, event_type=event_type,
            phase="output_revalidation" if event_type.startswith("output_validation") else None,
            status=status, safe_summary_json=summary or {},
            started_at=NOW + timedelta(milliseconds=sequence * 20),
            completed_at=NOW + timedelta(milliseconds=sequence * 20 + 10),
            latency_ms=None, error_code=error_code,
        )

    steps = build_persisted_execution_steps([
        event(30, "output_validation_started", "running", summary={
            "attempt": 3,
            "operation_index": 3,
            "operation_kind": "grounded_fallback_validation",
            "candidate_answer": "价格需要进一步确认。",
        }),
        event(31, "run_failed", "failed", summary={"error": "output_validation_failed"}, error_code="output_validation_failed"),
    ], _safe_error)

    assert len(steps) == 1
    assert steps[0]["status"] == "failed"
    assert steps[0]["title"] == "回复安全复验"
    assert steps[0]["error_code"] == "output_validation_failed"
    assert steps[0]["detail"]["candidate_answer"] == "价格需要进一步确认。"
    assert steps[0]["detail"]["terminal_inferred"] is True
    assert "Run 已结束为失败" in steps[0]["detail"]["terminal_evidence"]


def test_run_308_legacy_fallback_is_contiguous_and_has_one_terminal_failure() -> None:
    def event(sequence, event_type, *, phase=None, status="success", summary=None, error_code=None, latency=10):
        return SimpleNamespace(
            id=sequence, run_id=308, sequence=sequence, event_type=event_type,
            phase=phase, status=status, safe_summary_json=summary or {},
            started_at=NOW + timedelta(milliseconds=sequence * 20),
            completed_at=NOW + timedelta(milliseconds=sequence * 20 + latency),
            latency_ms=latency, error_code=error_code,
        )

    events = [
        event(1, "request_received", summary={"user_message": "v3的拍子有哪些"}),
        event(2, "user_scope_resolved"),
        event(3, "configuration_resolved"),
        event(4, "context_built"),
        event(5, "price_intent_detected"),
        event(6, "provider_decision_started", phase="decision", status="running", summary={"attempt": 1, "provider_call_index": 1}),
        event(7, "provider_decision_completed", phase="decision", summary={"attempt": 1, "provider_call_index": 1}),
        event(8, "provider_decision_started", phase="decision", status="running", summary={"attempt": 1, "provider_call_index": 2}),
        event(9, "provider_decision_completed", phase="decision", summary={"attempt": 1, "provider_call_index": 2}),
        event(10, "tool_started", phase="tool", status="running", summary={"attempt": 1, "tool_name": "product.search_products"}),
        event(11, "tool_completed", phase="tool", summary={"attempt": 1, "tool_name": "product.search_products", "result_count": 3}),
        event(12, "provider_final_started", phase="final_generation", status="running", summary={"attempt": 1, "provider_call_index": 3}),
        event(13, "provider_final_completed", phase="final_generation", summary={"attempt": 1, "provider_call_index": 3}),
        event(14, "output_validation_started", phase="output_validation", status="running", summary={"attempt": 1}),
        event(15, "output_validation_failed", phase="output_validation", status="failed", summary={"attempt": 1, "validation_code": "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM"}, error_code="output_validation_failed"),
        event(16, "provider_final_started", phase="output_correction", status="running", summary={"attempt": 1, "provider_call_index": 4}),
        event(17, "provider_final_completed", phase="output_correction", summary={"attempt": 1, "provider_call_index": 4}),
        # Historical bug: started recorded attempt=2, failed omitted attempt.
        event(18, "output_validation_started", phase="output_validation", status="running", summary={"attempt": 2}),
        event(19, "output_validation_failed", phase="output_validation", status="failed", summary={"validation_code": "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM"}, error_code="output_validation_failed"),
        event(20, "run_failed", status="failed", error_code="output_validation_failed"),
    ]

    steps = build_persisted_execution_steps(events, _safe_error)

    assert [step["display_order"] for step in steps] == list(range(1, 11))
    assert [step["title"] for step in steps[:3]] == ["收到咨询请求", "运行环境加载", "上下文封装"]
    assert [step["title"] for step in steps] == [
        "收到咨询请求", "运行环境加载", "上下文封装", "模型调用", "模型调用",
        "工具调用", "模型调用", "回复安全校验", "模型调用", "回复安全复验",
    ]
    assert [step["status"] for step in steps].count("running") == 0
    assert [step["status"] for step in steps].count("failed") == 2
    assert steps[-1]["status"] == "failed"
    assert steps[-1]["title"] == "回复安全复验"
    assert all(step["title"] != "Run 失败" for step in steps)


def test_persisted_provider_step_explains_grounding_guard_before_second_model_call() -> None:
    def event(sequence, event_type, summary):
        return SimpleNamespace(
            id=sequence, run_id=449, sequence=sequence, event_type=event_type,
            phase="decision", status="running" if event_type.endswith("started") else "success",
            safe_summary_json=summary, started_at=NOW, completed_at=NOW,
            latency_ms=12, error_code=None,
        )

    steps = build_persisted_execution_steps([
        event(1, "provider_decision_started", {
            "provider_call_index": 1,
            "user_message": "Boom 系列有哪些商品",
        }),
        event(2, "provider_decision_completed", {
            "provider_call_index": 1,
            "decision_type": "CALL_TOOL",
            "tool_calls": [{"name": "product.search_products", "arguments": {"query": "Head Boom 网球拍"}}],
        }),
        event(3, "provider_decision_started", {
            "provider_call_index": 2,
            "user_message": "Boom 系列有哪些商品",
        }),
        event(4, "provider_decision_completed", {
            "provider_call_index": 2,
            "decision_type": "CALL_TOOL",
            "tool_calls": [{"name": "product.search_products", "arguments": {"query": "Boom 系列"}}],
        }),
    ], _safe_error)

    assert len(steps) == 2
    assert steps[0]["detail"]["decision_guard"] == "search_query_not_grounded"
    assert steps[0]["summary"] == "搜索词超出买家原话，未执行工具并要求模型改用原词"
    assert "服务端在工具执行前拒绝" in steps[0]["detail"]["why"]
    assert "decision_guard" not in steps[1]["detail"]
    assert steps[1]["summary"] == "决定调用 product.search_products"


def test_historical_second_ungrounded_call_explains_old_tool_execution_bug() -> None:
    def event(sequence, event_type, summary, *, phase="decision", status=None):
        return SimpleNamespace(
            id=sequence, run_id=449, sequence=sequence, event_type=event_type,
            phase=phase,
            status=status or ("running" if event_type.endswith("started") else "success"),
            safe_summary_json=summary, started_at=NOW, completed_at=NOW,
            latency_ms=12, error_code=None,
        )

    steps = build_persisted_execution_steps([
        event(1, "provider_decision_started", {
            "provider_call_index": 1,
            "user_message": "Boom 系列有哪些商品",
        }),
        event(2, "provider_decision_completed", {
            "provider_call_index": 1,
            "decision_type": "CALL_TOOL",
            "tool_calls": [{"name": "product.search_products", "arguments": {"query": "Head Boom 网球拍"}}],
        }),
        event(3, "provider_decision_started", {
            "provider_call_index": 2,
            "user_message": "Boom 系列有哪些商品",
        }),
        event(4, "provider_decision_completed", {
            "provider_call_index": 2,
            "decision_type": "CALL_TOOL",
            "tool_calls": [{"name": "product.search_products", "arguments": {"query": "Head Boom 系列"}}],
        }),
        event(5, "tool_started", {
            "tool_name": "product.search_products",
            "operation_index": 1,
            "arguments": {"query": "Head Boom 系列"},
        }, phase="tool", status="running"),
        event(6, "tool_completed", {
            "tool_name": "product.search_products",
            "operation_index": 1,
            "result_count": 4,
        }, phase="tool"),
    ], _safe_error)

    assert [step["kind"] for step in steps] == ["provider_call", "provider_call", "tool_call"]
    assert steps[1]["summary"] == "搜索词超出买家原话；该历史 Run 随后仍执行了工具"
    assert "旧版" in steps[1]["detail"]["why"]
    assert "fail-closed" in steps[1]["detail"]["why"]


def test_current_second_ungrounded_call_is_terminal_and_has_failed_validation_step() -> None:
    def event(sequence, event_type, summary, *, phase="decision", status=None, error_code=None):
        return SimpleNamespace(
            id=sequence, run_id=450, sequence=sequence, event_type=event_type,
            phase=phase,
            status=status or ("running" if event_type.endswith("started") else "success"),
            safe_summary_json=summary, started_at=NOW, completed_at=NOW,
            latency_ms=12, error_code=error_code,
        )

    events = [
        event(1, "provider_decision_started", {"provider_call_index": 1, "user_message": "Boom 系列有哪些商品"}),
        event(2, "provider_decision_completed", {
            "provider_call_index": 1,
            "decision_type": "CALL_TOOL",
            "tool_calls": [{"name": "product.search_products", "arguments": {"query": "Head Boom 网球拍"}}],
        }),
        event(3, "provider_decision_started", {"provider_call_index": 2, "user_message": "Boom 系列有哪些商品"}),
        event(4, "provider_decision_completed", {
            "provider_call_index": 2,
            "decision_type": "CALL_TOOL",
            "tool_calls": [{"name": "product.search_products", "arguments": {"query": "Head Boom 系列"}}],
        }),
        event(5, "tool_argument_validation_failed", {
            "operation_kind": "tool_argument_validation",
            "tool_name": "product.search_products",
            "validation": "search_query_not_grounded",
            "retryable": False,
        }, phase="tool_validation", status="failed", error_code="tool_search_argument_grounding_failed"),
    ]
    run = SimpleNamespace(error_code="tool_search_argument_grounding_failed", context_snapshot_json={})

    steps = build_persisted_execution_steps(events, _safe_error, run=run)

    assert [step["kind"] for step in steps] == ["provider_call", "provider_call", "tool_validation"]
    assert steps[1]["summary"] == "搜索词再次超出买家原话，未执行工具并终止 Run"
    assert "fail-closed" in steps[1]["detail"]["why"]
    assert steps[2]["title"] == "工具参数校验"
    assert steps[2]["status"] == "failed"
    assert steps[2]["error_code"] == "tool_search_argument_grounding_failed"


def test_persisted_projector_reconciles_missing_policy_rule_for_run_433_shape() -> None:
    def event(sequence, event_type, status, summary, error_code=None):
        return SimpleNamespace(
            id=sequence,
            run_id=433,
            sequence=sequence,
            event_type=event_type,
            phase="output_validation",
            status=status,
            safe_summary_json=summary,
            started_at=NOW,
            completed_at=NOW,
            latency_ms=12,
            error_code=error_code,
        )

    all_pass = [
        {"code": "policy_grounded_service_claims", "name": "服务承诺必须有策略依据", "status": "PASS"},
        {"code": "reply_total_length", "name": "限制单次回复总字符数", "status": "PASS"},
    ]
    steps = build_persisted_execution_steps([
        event(22, "output_validation_started", "running", {"attempt": 1}),
        event(23, "output_validation_failed", "failed", {
            "attempt": 1,
            "validation_code": "CHAT_REPLY_MISSING_POLICY_FACT",
            "failure_evidence": "买家明确询问的公开销售政策",
            "validation_checks": all_pass,
        }, error_code="output_validation_failed"),
    ], _safe_error)

    failed = [
        check for check in steps[0]["detail"]["validation_checks"]
        if check["status"] == "FAIL"
    ]
    assert [check["code"] for check in failed] == ["policy_grounded_service_claims"]
    assert failed[0]["error_code"] == "CHAT_REPLY_MISSING_POLICY_FACT"
    assert steps[0]["detail"]["validation_reason"] == (
        "候选回复没有完整回答买家明确询问的公开销售政策；检查对象：买家明确询问的公开销售政策"
    )


def test_environment_and_context_steps_keep_safe_trace_essentials() -> None:
    def event(sequence, event_type, summary):
        return SimpleNamespace(
            id=sequence, run_id=700, sequence=sequence, event_type=event_type,
            phase=None, status="success", safe_summary_json=summary,
            started_at=NOW, completed_at=NOW, latency_ms=1, error_code=None,
        )

    prompt_composition = [
        {"key": "BASE", "content_visibility": "hash_only", "content_hash": "base-hash"},
        {"key": "CUSTOM", "content_visibility": "safe_content", "content": "简洁回复"},
        {"key": "POLICY", "content_visibility": "safe_content", "content": "商品事实必须有依据"},
        {"key": "SALES", "content_visibility": "safe_content", "content": "固定运费：12元"},
    ]
    steps = build_persisted_execution_steps([
        event(1, "user_scope_resolved", {"owner_isolation": "platform_user:7"}),
        event(2, "configuration_resolved", {"prompt_composition": prompt_composition, "sales_policy_version": 9}),
        event(3, "context_built", {"user_message": "运费多少？", "history_messages": [{"role": "assistant", "content": "已确认型号", "source": "debug_session"}]}),
    ], _safe_error)

    environment = next(step for step in steps if step["title"] == "运行环境加载")
    context = next(step for step in steps if step["title"] == "上下文封装")
    assert environment["detail"]["prompt_composition"] == prompt_composition
    assert environment["detail"]["sales_policy_version"] == 9
    assert context["detail"]["history_messages"][0]["content"] == "已确认型号"
    assert "system_prompt" not in repr(steps)


def test_legacy_context_message_body_is_recovered_only_by_matching_hash() -> None:
    content = "上一轮已经确认 Wilson 成人拍"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    event = SimpleNamespace(
        id=1,
        run_id=701,
        sequence=1,
        event_type="context_built",
        phase=None,
        status="success",
        safe_summary_json={
            "history_messages": [
                {
                    "role": "assistant",
                    "content_hash": digest,
                    "content_length": len(content),
                    "source": "debug_session",
                },
                {
                    "role": "user",
                    "content_hash": "not-a-match",
                    "content_length": 4,
                    "source": "debug_session",
                },
            ],
        },
        started_at=NOW,
        completed_at=NOW,
        latency_ms=1,
        error_code=None,
    )

    steps = build_persisted_execution_steps(
        [event],
        _safe_error,
        historical_messages=[SimpleNamespace(role="assistant", content=content)],
    )
    messages = steps[0]["detail"]["history_messages"]

    assert messages[0]["content"] == content
    assert messages[0]["content_recovered"] is True
    assert "content" not in messages[1]

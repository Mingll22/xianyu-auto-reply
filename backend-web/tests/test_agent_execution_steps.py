"""Execution step projection keeps historical debug diagnostics safe and ordered."""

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

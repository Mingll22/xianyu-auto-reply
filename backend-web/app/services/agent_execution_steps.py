"""Privacy-safe execution-step projection for Agent debug runs."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from common.agent.product_tools import normalize_historical_product_tool_name, safe_historical_product_projection


_PHASE_TITLES = {
    "decision": "Provider 决策",
    "final_generation": "Provider 最终生成",
    "output_correction": "Provider 输出纠正",
    "retry": "Provider 重试",
    "health_check": "Provider 健康检查",
    "legacy_call": "历史 Provider 调用",
}
_TOOL_ARGUMENT_KEYS = frozenset({"query", "brand", "category_id", "include_children", "limit", "cursor", "product_id", "max_depth", "buyer_offer_fen", "quantity", "negotiation_stage"})
_EVENT_TITLES = {
    "request_received": "收到调试请求", "user_scope_resolved": "用户作用域已解析", "configuration_resolved": "配置解析", "context_built": "Context Builder",
    "provider_decision_started": "Provider 决策开始", "provider_decision_completed": "Provider 决策完成", "provider_decision_failed": "Provider 决策失败",
    "tool_started": "工具调用开始", "tool_completed": "工具调用完成", "tool_failed": "工具调用失败", "price_intent_detected": "价格意图检测", "quote_started": "报价决策", "quote_completed": "报价完成", "output_price_validation": "价格输出校验",
    "provider_final_started": "Provider 最终生成开始", "provider_final_completed": "Provider 最终生成完成", "provider_final_failed": "Provider 最终生成失败",
    "validation_completed": "输出安全校验", "output_validation_started": "输出安全校验开始", "output_validation_completed": "输出安全校验完成", "output_validation_failed": "输出安全校验失败", "final_answer_ready": "最终回答", "run_failed": "Run 失败",
}


def _value(row: object, name: str, default: Any = None) -> Any:
    return getattr(row, name, default)


def build_persisted_execution_steps(events: list[object], safe_error: Callable[[str | None], dict | None]) -> list[dict[str, Any]]:
    """Real event projection for new runs; legacy runs keep the old projection."""
    steps: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        summary = _value(event, "safe_summary_json") if isinstance(_value(event, "safe_summary_json"), dict) else {}
        event_type = str(_value(event, "event_type") or "run_failed")
        kind = "context_build" if event_type in {"request_received", "user_scope_resolved", "configuration_resolved", "context_built"} else ("provider_call" if event_type.startswith("provider_") else ("tool_call" if event_type.startswith("tool_") else ("output_validation" if event_type in {"validation_completed", "output_validation_started", "output_validation_completed", "output_validation_failed"} else "run_result")))
        error = safe_error(_value(event, "error_code")) if _value(event, "error_code") else None
        detail = dict(summary)
        if kind == "provider_call":
            # Runtime writes a per-phase attempt; preserve it as a safe UI
            # field without exposing request or response bodies.
            detail["retry_index"] = summary.get("attempt")
        if kind == "tool_call":
            detail["arguments"] = _safe_tool_arguments(summary.get("arguments"))
            result_count, products = _safe_product_summary(summary)
            detail["result_count"] = result_count
            detail["products"] = products
            detail["grounded_product_ids"] = [row["product_id"] for row in products if row.get("product_id")]
        detail["error"] = error
        detail.update({
            "event_type": event_type,
            "correlation_id": summary.get("correlation_id") or f"AR-{int(_value(event, 'run_id', 0)):08X}",
            "attempt": summary.get("attempt"),
            "provider": summary.get("provider_name"),
            "model": summary.get("model"),
            "tool_name": summary.get("tool_name"),
        })
        persisted_status = str(_value(event, "status") or "success")
        if persisted_status == "running" and event_type.endswith("_started"):
            # Start events are append-only audit facts.  Once a matching
            # terminal event exists, do not leave a completed Run looking as
            # if it were still active after reload.
            current_phase = _value(event, "phase")
            current_tool = summary.get("tool_name")
            for later in events[index + 1:]:
                later_type = str(_value(later, "event_type") or "")
                later_summary = _value(later, "safe_summary_json") if isinstance(_value(later, "safe_summary_json"), dict) else {}
                if _value(later, "phase") != current_phase:
                    continue
                if current_tool and later_summary.get("tool_name") != current_tool:
                    continue
                if later_type.endswith("_completed") or later_type.endswith("_failed"):
                    persisted_status = "success"
                    break
        steps.append({"id": f"event:{_value(event, 'id')}", "sequence": _value(event, "sequence"), "kind": kind, "phase": _value(event, "phase"), "phase_inferred": False, "title": _EVENT_TITLES.get(event_type, "执行事件"), "status": persisted_status if persisted_status in {"running", "success", "failed"} else "failed", "started_at": _value(event, "started_at"), "finished_at": _value(event, "completed_at"), "duration_ms": _value(event, "latency_ms"), "retryable": bool(summary.get("retryable", (error or {}).get("retryable", False))), "summary": "正在执行。" if persisted_status == "running" else ("已记录安全摘要。" if not error else (error or {}).get("safe_detail", "执行未完成。")), "detail_available": True, "detail": detail, "error": error, "error_code": (error or {}).get("code")})
    return steps


def _duration_ms(started_at: object, finished_at: object) -> int | None:
    if not started_at or not finished_at:
        return None
    try:
        return round((finished_at - started_at).total_seconds() * 1000)
    except (AttributeError, TypeError):
        return None


def _safe_tool_arguments(arguments: object) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        return {}
    return {key: arguments[key] for key in _TOOL_ARGUMENT_KEYS if key in arguments and isinstance(arguments[key], (str, int, float, bool))}


def _safe_product_summary(summary: object) -> tuple[int, list[dict[str, Any]]]:
    data = summary if isinstance(summary, dict) else {}
    try:
        result_count = max(0, int(data.get("result_count") or 0))
    except (TypeError, ValueError):
        result_count = 0
    products: list[dict[str, Any]] = []
    rows = data.get("products", data.get("top_matches", []))
    for row in rows[:10] if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        products.append(safe_historical_product_projection(row))
    return result_count, products


def _resolved_phase(call: object, index: int, provider_count: int, tool_count: int) -> tuple[str, bool]:
    phase = _value(call, "phase")
    if phase in _PHASE_TITLES and phase != "legacy_call":
        return phase, False

    # Older debug records used debug_manual as a request source. Infer only when
    # call cardinality makes the business stage unambiguous.
    if provider_count == 1 and tool_count == 0:
        return "final_generation", True
    if tool_count and index == 0:
        return "decision", True
    if tool_count and provider_count > 1 and index == provider_count - 1:
        return "final_generation", True
    return "legacy_call", True


def _provider_step(call: object, run: object, index: int, provider_count: int, tool_count: int, retry_index: int, safe_error: Callable[[str | None], dict | None]) -> dict[str, Any]:
    phase, phase_inferred = _resolved_phase(call, index, provider_count, tool_count)
    error = safe_error(_value(call, "error_code"))
    success = bool(_value(call, "success"))
    title = _PHASE_TITLES[phase]
    summary = "模型调用完成。" if success else (error or {}).get("message", "模型调用失败。")
    return {
        "id": f"provider:{_value(call, 'id', index + 1)}",
        "sequence": 0,
        "kind": "provider_call",
        "phase": phase,
        "phase_inferred": phase_inferred,
        "title": title,
        "status": "success" if success else "failed",
        "started_at": _value(call, "started_at"),
        "finished_at": _value(call, "finished_at"),
        "duration_ms": _value(call, "latency_ms"),
        "retryable": bool((error or {}).get("retryable", phase == "retry")),
        "summary": summary,
        "detail_available": True,
        "error": error,
        "detail": {
            "phase": phase,
            "provider": _value(call, "provider_preset"),
            "model": _value(call, "model"),
            "request_type": _value(call, "request_type"),
            "run_source": _value(run, "run_source"),
            "latency_ms": _value(call, "latency_ms"),
            "prompt_tokens": _value(call, "prompt_tokens") or 0,
            "completion_tokens": _value(call, "completion_tokens") or 0,
            "total_tokens": _value(call, "total_tokens") or 0,
            "finish_reason": _value(call, "finish_reason"),
            "tool_call_count": _value(call, "tool_call_count") or 0,
            "retry_index": retry_index,
            "settings_version": _value(run, "settings_version"),
            "credential_version": _value(call, "credential_version", _value(run, "credential_version")),
            "effective_prompt_hash": _value(run, "effective_prompt_hash"),
            "resolved_config_hash": _value(run, "resolved_config_hash"),
            "error": error,
            "retryable": bool((error or {}).get("retryable", phase == "retry")),
            "action": (error or {}).get("action"),
        },
    }


def _tool_step(call: object, index: int, safe_error: Callable[[str | None], dict | None]) -> dict[str, Any]:
    error = safe_error(_value(call, "error_code"))
    success = bool(_value(call, "success"))
    result_count, products = _safe_product_summary(_value(call, "result_summary_json"))
    title = "商品工具执行" if not error else error["message"]
    return {
        "id": f"tool:{_value(call, 'id', index + 1)}",
        "sequence": 0,
        "kind": "tool_call",
        "phase": None,
        "phase_inferred": False,
        "title": title,
        "status": "success" if success else "failed",
        "started_at": _value(call, "created_at"),
        "finished_at": None,
        "duration_ms": _value(call, "latency_ms"),
        "retryable": bool((error or {}).get("retryable", False)),
        "summary": "已执行受限的只读商品工具。" if success else (error or {}).get("safe_detail", "商品工具执行失败。"),
        "detail_available": True,
        "error": error,
        "detail": {
            "tool_name": normalize_historical_product_tool_name(_value(call, "tool_name")),
            "status": "success" if success else "failed",
            "duration_ms": _value(call, "latency_ms"),
            "retry_count": 0,
            "arguments": _safe_tool_arguments(_value(call, "arguments_json")),
            "result_count": result_count,
            "products": products,
            "grounded_product_ids": [row["product_id"] for row in products if row.get("product_id")],
            "error": error,
            "retryable": bool((error or {}).get("retryable", False)),
            "action": (error or {}).get("action"),
        },
    }


def build_execution_steps(run: object, providers: list[object], tools: list[object], safe_error: Callable[[str | None], dict | None], *, history_message_count: int | None = None, allowed_tool_count: int | None = None, item_attached: bool | None = None) -> list[dict[str, Any]]:
    """Build an ordered, detail-ready timeline without exposing raw payloads."""
    tool_product_ids = {
        row["product_id"]
        for tool in tools
        for row in _safe_product_summary(_value(tool, "result_summary_json"))[1]
        if row.get("product_id")
    }
    steps: list[dict[str, Any]] = [{
        "id": "context:build", "sequence": 0, "kind": "context_build", "phase": None,
        "phase_inferred": False, "title": "会话上下文构建", "status": "success",
        "started_at": None, "finished_at": None, "duration_ms": None, "retryable": False,
        "summary": "已准备当前会话的受限上下文与已验证商品依据。", "detail_available": True,
        "detail": {
            "history_message_count": history_message_count,
            "historical_run_count": None,
            "grounded_evidence_count": len(tool_product_ids),
            "trusted_product_id_count": len(tool_product_ids),
            "truncated": None,
            "truncation_reason": None,
            "token_budget_summary": "历史记录未保存精确 token 预算。" if history_message_count is None else "使用当前运行的受限上下文窗口。",
            "settings_version": _value(run, "settings_version"),
            "allowed_tool_count": allowed_tool_count,
            "item_attached": item_attached,
        },
    }]
    provider_steps = [_provider_step(call, run, index, len(providers), len(tools), sum(1 for previous in providers[:index] if _value(previous, "phase") == "retry"), safe_error) for index, call in enumerate(providers)]
    tool_steps = [_tool_step(call, index, safe_error) for index, call in enumerate(tools)]
    decision_index = next((index for index, step in enumerate(provider_steps) if step["phase"] == "decision"), None)
    insert_tools_after = decision_index if decision_index is not None else (0 if tool_steps and provider_steps else None)
    correction_inserted = False
    for index, step in enumerate(provider_steps):
        if step["phase"] == "output_correction" and not correction_inserted:
            steps.append(_validation_step(run, safe_error, correction_triggered=True, final=False))
            correction_inserted = True
        steps.append(step)
        if insert_tools_after == index:
            steps.extend(tool_steps)
    if tool_steps and not provider_steps:
        steps.extend(tool_steps)
    steps.append(_validation_step(run, safe_error, correction_triggered=correction_inserted, final=True))
    generated = _value(run, "status") in {"generated", "draft_pending"}
    run_error = safe_error(_value(run, "error_code"))
    steps.append({
        "id": "run:result", "sequence": 0, "kind": "run_result", "phase": None,
        "phase_inferred": False, "title": "Run 完成" if generated else "Run 失败",
        "status": "success" if generated else "failed", "started_at": _value(run, "started_at"),
        "finished_at": _value(run, "finished_at"), "duration_ms": _duration_ms(_value(run, "started_at"), _value(run, "finished_at")),
        "retryable": bool((run_error or {}).get("retryable", False)),
        "summary": "调试结果已生成，未创建待发送草稿。" if _value(run, "run_source") == "debug_console" and generated else ("运行已完成。" if generated else "运行已在相关失败步骤后结束。"),
        "detail_available": True,
        "detail": {"status": _value(run, "status"), "run_source": _value(run, "run_source"), "error": None, "retryable": bool((run_error or {}).get("retryable", False))},
    })
    for sequence, step in enumerate(steps, 1):
        step["sequence"] = sequence
    return steps


def _validation_step(run: object, safe_error: Callable[[str | None], dict | None], *, correction_triggered: bool, final: bool) -> dict[str, Any]:
    generated = _value(run, "status") in {"generated", "draft_pending"}
    run_error = safe_error(_value(run, "error_code")) if final and not generated else None
    validation_failed = _value(run, "status") == "validation_failed" or (run_error or {}).get("stage") == "output_validation"
    error = run_error if validation_failed else (safe_error("output_validation_failed") if correction_triggered and not final else None)
    success = generated if final else False
    summary = "回复文本已通过安全输出校验。" if success else ("首次候选未通过校验，已请求安全纠正。" if correction_triggered and not final else ((error or {}).get("message") or "因前置步骤失败，未生成可校验回复。"))
    return {
        "id": f"validation:{'final' if final else 'initial'}", "sequence": 0, "kind": "output_validation", "phase": None,
        "phase_inferred": False, "title": "输出安全校验", "status": "success" if success else "failed",
        "started_at": None, "finished_at": None, "duration_ms": None, "retryable": False,
        "summary": summary,
        "detail_available": True, "error": error if final else None,
        "detail": {
            "status": "success" if success else "failed", "plain_text_check": success, "markdown_check": success,
            "product_limit_check": success, "price_wording_check": success, "inventory_commitment_check": success,
            "internal_field_leak_check": success, "correction_triggered": correction_triggered,
            "correction_count": 1 if correction_triggered else 0, "error": error if final else None,
            "action": (error or {}).get("action") if final else "已要求 Provider 仅输出符合安全约束的纯文本。",
        },
    }

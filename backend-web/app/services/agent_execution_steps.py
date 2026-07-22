"""Privacy-safe execution-step projection for Agent debug runs."""
from __future__ import annotations

from collections.abc import Callable
import hashlib
from typing import Any
from common.agent.product_tools import (
    normalize_historical_product_tool_name,
    safe_historical_debug_message_content,
    safe_historical_product_projection,
)
from common.agent.policies import reconcile_safety_validation_checks, safety_validation_reason
from common.agent.runtime import (
    linked_item_search_grounding,
    sanitize_product_search_query,
    search_query_is_grounded,
)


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
    "request_received": "收到咨询请求", "user_scope_resolved": "运行环境加载", "configuration_resolved": "运行环境加载", "context_built": "上下文封装",
    "provider_decision_started": "Provider 决策开始", "provider_decision_completed": "Provider 决策完成", "provider_decision_failed": "Provider 决策失败",
    "tool_started": "工具调用", "tool_completed": "工具调用", "tool_failed": "工具调用", "tool_group_started": "工具调用", "tool_group_completed": "工具调用", "tool_group_failed": "工具调用", "price_intent_detected": "上下文封装", "quote_started": "工具调用", "quote_completed": "工具调用", "output_price_validation": "回复安全校验",
    "provider_final_started": "Provider 最终生成开始", "provider_final_completed": "Provider 最终生成完成", "provider_final_failed": "Provider 最终生成失败",
    "validation_completed": "回复安全校验", "output_validation_started": "回复安全校验", "output_validation_completed": "回复安全校验", "output_validation_failed": "回复安全校验", "final_answer_ready": "最终回答就绪", "run_failed": "最终回答就绪",
}


_REQUEST_EVENTS = frozenset({"request_received"})
_ENVIRONMENT_EVENTS = frozenset({"user_scope_resolved", "configuration_resolved"})
_CONTEXT_EVENTS = frozenset({"context_built", "price_intent_detected"})
_TERMINAL_EVENTS = {"provider_decision_completed", "provider_decision_failed", "provider_final_completed", "provider_final_failed", "tool_completed", "tool_failed", "tool_group_completed", "tool_group_failed", "output_validation_completed", "output_validation_failed"}


class AgentExecutionTraceProjector:
    """Turn append-only audit events into contiguous, human-readable steps.

    ``sequence`` is deliberately never used as the UI sequence: it is an
    immutable storage ordering that can include start/finish pairs and internal
    bookkeeping.  A projected step keeps that source range in ``detail``.
    """

    def __init__(
        self,
        safe_error: Callable[[str | None], dict | None],
        *,
        historical_messages: list[object] | None = None,
    ):
        self.safe_error = safe_error
        self._historical_message_content: dict[tuple[str, str], str] = {}
        for message in historical_messages or []:
            role = str(_value(message, "role") or "")
            content = str(_value(message, "content") or "")
            if role not in {"user", "assistant", "tool"} or not content:
                continue
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            self._historical_message_content[(role, digest)] = (
                safe_historical_debug_message_content(role, content)[:1000]
            )

    def _hydrate_history_messages(self, value: object) -> list[dict[str, Any]]:
        """Restore old Debug message bodies only when their persisted hash matches.

        Execution Events remain immutable.  Older events already persisted the
        role and SHA-256 content hash, so the owner-scoped conversation row can
        safely supply the display body without guessing which messages belonged
        to the historical context window.
        """
        hydrated: list[dict[str, Any]] = []
        for raw in value if isinstance(value, list) else []:
            if not isinstance(raw, dict):
                continue
            message = dict(raw)
            if not str(message.get("content") or ""):
                key = (str(message.get("role") or ""), str(message.get("content_hash") or ""))
                matched = self._historical_message_content.get(key)
                if matched:
                    message["content"] = matched
                    message["content_recovered"] = True
            safe_content = safe_historical_debug_message_content(
                message.get("role"),
                message.get("content"),
            )[:1000]
            if safe_content or "content" in message:
                message["content"] = safe_content
            else:
                message.pop("content", None)
            hydrated.append(message)
        return hydrated

    @staticmethod
    def _project_trace_messages(value: object) -> list[dict[str, Any]]:
        projected: list[dict[str, Any]] = []
        allowed = {
            "message_id", "role", "origin", "source", "content_hash",
            "content_length", "content_recovered", "created_at",
        }
        for raw in value[:12] if isinstance(value, list) else []:
            if not isinstance(raw, dict):
                continue
            role = str(raw.get("role") or "")
            if role not in {"user", "assistant", "tool"}:
                continue
            message = {key: raw.get(key) for key in allowed if key in raw}
            message["role"] = role
            message["content"] = safe_historical_debug_message_content(
                role,
                raw.get("content"),
            )[:1000]
            projected.append(message)
        return projected

    @staticmethod
    def _summary(event: object) -> dict[str, Any]:
        value = _value(event, "safe_summary_json")
        return dict(value) if isinstance(value, dict) else {}

    @staticmethod
    def _kind(event_type: str) -> str:
        if event_type in _REQUEST_EVENTS or event_type in _ENVIRONMENT_EVENTS or event_type in _CONTEXT_EVENTS or event_type in {"environment_loaded", "context_packaged"}:
            return "context_build"
        if event_type.startswith("provider_"):
            return "provider_call"
        if event_type.startswith("tool_argument_validation"):
            return "tool_validation"
        if event_type.startswith("tool_"):
            return "tool_call"
        if event_type.startswith("output_validation") or event_type == "validation_completed":
            return "output_validation"
        return "run_result"

    @staticmethod
    def _pair_key(event_type: str, phase: str | None, summary: dict[str, Any]) -> tuple[str, str, str, str, str]:
        if summary.get("span_id"):
            return ("span", str(summary["span_id"]), "", "", "")
        family = event_type.rsplit("_", 1)[0]
        operation_index = summary.get("operation_index") or summary.get("provider_call_index") or ""
        return (family, phase or "", str(summary.get("attempt") or 1), str(operation_index), str(summary.get("tool_name") or ""))

    @staticmethod
    def _title(event_type: str, phase: str | None, summary: dict[str, Any]) -> str:
        if event_type == "request_received": return "收到咨询请求"
        if event_type in _ENVIRONMENT_EVENTS or event_type == "environment_loaded": return "运行环境加载"
        if event_type in _CONTEXT_EVENTS or event_type == "context_packaged": return "上下文封装"
        if event_type.startswith("tool_argument_validation"):
            return "工具参数校验"
        if event_type.startswith("tool_"):
            return "工具调用"
        if event_type.startswith("output_validation") or event_type == "validation_completed": return "回复安全复验" if phase == "output_revalidation" or int(summary.get("attempt") or 1) > 1 else "回复安全校验"
        if event_type == "final_answer_ready": return "最终回答就绪"
        if event_type.startswith("provider_"): return "模型调用"
        return _EVENT_TITLES.get(event_type, "执行事件")

    @staticmethod
    def _provider_argument_guard(summary: dict[str, Any]) -> str | None:
        user_message = str(summary.get("user_message") or "")
        linked_item = summary.get("linked_item") if isinstance(summary.get("linked_item"), dict) else None
        grounding = str(summary.get("search_grounding") or "") or linked_item_search_grounding(user_message, linked_item)
        for call in summary.get("tool_calls") or []:
            if not isinstance(call, dict) or call.get("name") != "product.search_products":
                continue
            arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
            query = sanitize_product_search_query(arguments.get("query"), grounding)
            if not search_query_is_grounded(query, grounding):
                return "search_query_not_grounded"
        return None

    def _step(self, start: object, terminal: object | None = None) -> dict[str, Any]:
        event = terminal or start
        start_summary, end_summary = self._summary(start), self._summary(event)
        summary = {**start_summary, **end_summary}
        event_type = str(_value(event, "event_type") or "run_failed")
        phase = _value(event, "phase") or _value(start, "phase")
        kind = self._kind(event_type)
        if kind == "output_validation":
            reconciled_checks = reconcile_safety_validation_checks(
                summary.get("validation_checks") or summary.get("validation_rules"),
                validation_code=summary.get("validation_code"),
                failure_fragment=summary.get("failure_fragment"),
                failure_evidence=summary.get("failure_evidence"),
            )
            if reconciled_checks:
                summary["validation_checks"] = reconciled_checks
                summary["validation_rules"] = reconciled_checks
            summary["validation_reason"] = safety_validation_reason(
                summary.get("validation_code"),
                check_object=summary.get("failure_evidence"),
            )
        error = self.safe_error(_value(event, "error_code")) if _value(event, "error_code") else None
        start_sequence = _value(start, "sequence")
        end_sequence = _value(event, "sequence")
        status = str(_value(event, "status") or "success")
        if terminal is None and str(_value(start, "status")) == "running": status = "running"
        if status not in {"running", "success", "partial", "failed"}: status = "failed"
        detail = dict(summary)
        if kind == "tool_call":
            detail["arguments"] = _safe_tool_arguments(summary.get("arguments"))
            result_count, products = _safe_product_summary(summary)
            detail["result_count"], detail["products"] = result_count, products
            detail["grounded_product_ids"] = [row["product_id"] for row in products if row.get("product_id")]
            detail["child_calls"] = _safe_child_calls(summary.get("child_calls"))
        if kind == "provider_call":
            detail["safe_history"] = self._project_trace_messages(summary.get("safe_history"))
            decision_guard = self._provider_argument_guard(summary)
            if decision_guard:
                detail["decision_guard"] = decision_guard
        detail.update({
            "event_type": event_type, "event_sequence_start": start_sequence,
            "event_sequence_end": end_sequence, "raw_event_sequences": [start_sequence] if start_sequence == end_sequence else [start_sequence, end_sequence],
            "correlation_id": summary.get("correlation_id") or f"AR-{int(_value(event, 'run_id', 0)):08X}",
            "attempt": summary.get("attempt"), "provider": summary.get("provider_name"),
            "model": summary.get("model"), "tool_name": summary.get("tool_name"), "error": error,
        })
        text = (
            summary.get("validation_reason")
            if kind == "output_validation" and status == "failed" and summary.get("validation_reason")
            else (error or {}).get("safe_detail")
        )
        if not text:
            if event_type == "request_received":
                question = str(summary.get("user_message") or "")
                text = f"收到 {len(question)} 个字符的咨询问题。" if question else "收到本轮咨询请求。"
            elif event_type == "environment_loaded" or summary.get("operation_kind") == "environment_load":
                text = f"{summary.get('model') or '模型'} · {int(summary.get('allowed_tool_count') or 0)} 个授权工具"
            elif event_type == "context_packaged" or summary.get("operation_kind") == "context_build":
                history_count = int(summary.get("message_window_count") or 0)
                text = f"封装 {history_count} 条历史消息 + 本轮咨询 · 商品意图：{'是' if (summary.get('intent_details') or {}).get('product_intent') else '否'}"
            elif status == "running": text = "操作仍在执行。"
            elif kind == "provider_call" and detail.get("decision_guard") == "search_query_not_grounded":
                text = "搜索词超出买家原话，未执行工具并要求模型改用原词"
            elif kind == "provider_call" and (summary.get("decision_type") == "CALL_TOOL" or summary.get("tool_calls")):
                tool_names = [str(call.get("name")) for call in (summary.get("tool_calls") or []) if isinstance(call, dict) and call.get("name")]
                text = f"决定并行调用 {len(tool_names)} 个工具" if len(tool_names) > 1 else f"决定调用 {tool_names[0] if tool_names else '工具'}"
            elif kind == "provider_call" and summary.get("decision_type") == "CONTINUE":
                text = "评估当前结果并继续处理"
            elif kind == "provider_call" and phase == "output_correction":
                text = "根据校验结果修正回复"
            elif kind == "provider_call" and summary.get("assistant_content"):
                text = "生成用户回复"
            elif kind == "tool_call":
                child_calls = summary.get("child_calls") if isinstance(summary.get("child_calls"), list) else []
                tool_names = [str(child.get("tool_name")) for child in child_calls if isinstance(child, dict) and child.get("tool_name")]
                if child_calls:
                    common_name = tool_names[0] if tool_names and len(set(tool_names)) == 1 else "工具"
                    text = f"并行执行 {len(child_calls)} 个 {common_name}"
                else:
                    text = f"执行 {summary.get('tool_name') or '工具'} · 返回 {int(detail.get('result_count') or 0)} 条"
            elif kind == "output_validation" and summary.get("validation_code"):
                text = str(summary["validation_code"])
            elif kind == "output_validation":
                text = "逐条安全规则通过。"
            elif event_type == "final_answer_ready":
                text = "候选回复已通过服务端安全校验。"
            else: text = "操作成功。" if status == "success" else "操作失败。"
        why = {
            "request_received": "记录本轮调试实际收到的咨询问题，以及问题所针对的闲鱼商品。",
            "environment_loaded": "在调用模型前加载当前用户稳定配置、执行边界和授权能力。",
            "context_packaged": "封装本轮问题、关联商品快照、对话窗口、意图与输入预算。",
            "tool_call": "模型需要查询真实库存商品，避免根据语言模型记忆猜测品牌、型号和库存。",
            "tool_validation": "在商品工具执行前校验参数只来自买家原话或当前会话已确认商品依据。",
            "output_validation": "在回复展示给用户前，验证商品事实、价格、内部信息和 Prompt 安全约束。",
            "final_answer_ready": "服务端确认候选回复满足安全约束，允许在 Debug 中展示。",
        }
        if kind == "provider_call":
            why_text = (
                "模型给出的搜索参数含买家本轮未提供的词，服务端在工具执行前拒绝该参数，并触发一次受限的模型参数修正。"
                if detail.get("decision_guard") == "search_query_not_grounded"
                else {
                "decision": "判断是否需要调用商品工具，并选择下一项有证据的动作。",
                "final_generation": "根据用户问题、会话上下文和工具事实生成面向用户的候选回复。",
                "output_correction": "根据上一轮校验错误修正候选回复，不再次调用商品工具。",
                }.get(str(phase or ""), "评估当前安全上下文并决定下一动作。")
            )
        else:
            why_text = why.get(event_type) or why.get(kind) or "记录该串行操作的安全输入、处理结果和耗时。"
        detail["why"] = why_text
        flow_input = "服务端安全输入"
        if event_type == "request_received":
            flow_input = str(summary.get("user_message") or "咨询问题")
        elif event_type == "environment_loaded":
            flow_input = "当前用户、稳定配置与授权能力"
        elif event_type == "context_packaged":
            flow_input = "本轮问题、关联商品快照与会话窗口"
        elif kind == "provider_call":
            flow_input = f"{len(summary.get('safe_history') or [])} 条安全消息 · {len(summary.get('tool_names') or [])} 个工具 schema"
        elif kind in {"tool_call", "tool_validation"}:
            arguments = _safe_tool_arguments(summary.get("arguments"))
            flow_input = ", ".join(f"{key}={value}" for key, value in arguments.items()) or "已校验工具参数"
        elif kind == "output_validation":
            flow_input = f"候选回复 {len(str(summary.get('candidate_answer') or ''))} 字符"
        detail["data_flow"] = {
            "input": flow_input,
            "process": self._title(str(_value(start, "event_type") or event_type), phase, summary),
            "output": text,
        }
        duration_ms = _value(event, "latency_ms") or _value(start, "latency_ms")
        if event_type == "final_answer_ready" and summary.get("total_duration_ms") is not None:
            duration_ms = summary.get("total_duration_ms")
        if duration_ms is None and terminal is not None:
            measured = _duration_ms(
                _value(start, "started_at") or _value(start, "completed_at"),
                _value(event, "completed_at") or _value(event, "started_at"),
            )
            duration_ms = measured if measured and measured > 0 else None
        group = "request_context"
        if kind in {"provider_call", "tool_call", "tool_validation"} and phase not in {"final_generation", "output_correction"}:
            group = "model_tools"
        if kind in {"output_validation", "run_result"} or phase in {"final_generation", "output_correction", "output_revalidation"}:
            group = "final_reply"
        return {
            "id": f"logical:{start_sequence}:{end_sequence}", "step_id": f"logical-step-{start_sequence}",
            "sequence": 0, "display_order": 0, "group": group, "kind": kind, "phase": phase,
            "phase_inferred": False, "title": self._title(str(_value(start, "event_type") or event_type), phase, summary),
            "status": status, "started_at": _value(start, "started_at") or _value(start, "completed_at"),
            "finished_at": _value(event, "completed_at"), "duration_ms": duration_ms,
            "retryable": bool(summary.get("retryable", (error or {}).get("retryable", False))),
            "summary": text, "detail_available": True, "detail": detail, "error": error, "error_code": (error or {}).get("code"),
            "event_sequence_start": start_sequence, "event_sequence_end": end_sequence,
        }

    def _environment_step(self, events: list[object]) -> dict[str, Any]:
        first, last = events[0], events[-1]
        merged: dict[str, Any] = {}
        for event in events:
            merged.update(self._summary(event))
        synthetic = type("EnvironmentEvent", (), {
            "run_id": _value(first, "run_id"),
            "sequence": _value(last, "sequence"),
            "event_type": "environment_loaded",
            "phase": "environment_load",
            "status": "success",
            "safe_summary_json": {**merged, "operation_kind": "environment_load"},
            "started_at": _value(first, "started_at") or _value(first, "completed_at"),
            "completed_at": _value(last, "completed_at"),
            "latency_ms": _duration_ms(_value(first, "started_at") or _value(first, "completed_at"), _value(last, "completed_at")),
            "error_code": None,
        })()
        step = self._step(synthetic)
        step.update({
            "id": f"logical:{_value(first, 'sequence')}:{_value(last, 'sequence')}",
            "step_id": f"logical-step-{_value(first, 'sequence')}",
            "title": "运行环境加载",
            "kind": "context_build",
            "group": "request_context",
            "event_sequence_start": _value(first, "sequence"),
            "event_sequence_end": _value(last, "sequence"),
        })
        step["detail"].update({
            "event_type": "environment_loaded",
            "event_sequence_start": _value(first, "sequence"),
            "event_sequence_end": _value(last, "sequence"),
            "raw_event_sequences": [_value(event, "sequence") for event in events],
            "why": "在调用模型前加载当前用户稳定配置、执行边界和授权能力。",
        })
        return step

    def _context_step(self, events: list[object]) -> dict[str, Any]:
        first, last = events[0], events[-1]
        merged: dict[str, Any] = {}
        for event in events:
            merged.update(self._summary(event))
        synthetic = type("ContextEvent", (), {
            "run_id": _value(first, "run_id"),
            "sequence": _value(last, "sequence"),
            "event_type": "context_packaged",
            "phase": "context_build",
            "status": "success",
            "safe_summary_json": {**merged, "operation_kind": "context_build"},
            "started_at": _value(first, "started_at") or _value(first, "completed_at"),
            "completed_at": _value(last, "completed_at"),
            "latency_ms": _duration_ms(_value(first, "started_at") or _value(first, "completed_at"), _value(last, "completed_at")),
            "error_code": None,
        })()
        step = self._step(synthetic)
        step.update({
            "id": f"logical:{_value(first, 'sequence')}:{_value(last, 'sequence')}",
            "step_id": f"logical-step-{_value(first, 'sequence')}",
            "title": "上下文封装",
            "kind": "context_build",
            "group": "request_context",
            "event_sequence_start": _value(first, "sequence"),
            "event_sequence_end": _value(last, "sequence"),
        })
        step["detail"].update({
            "event_type": "context_packaged",
            "event_sequence_start": _value(first, "sequence"),
            "event_sequence_end": _value(last, "sequence"),
            "raw_event_sequences": [_value(event, "sequence") for event in events],
            "why": "封装本轮问题、关联商品快照、会话窗口、意图与输入预算。",
        })
        step["detail"]["history_messages"] = self._hydrate_history_messages(
            step["detail"].get("history_messages")
        )
        return step

    def project(self, events: list[object], *, run: object | None = None, request_message: object | None = None) -> list[dict[str, Any]]:
        pending: dict[tuple[str, str, str, str, str], list[object]] = {}
        steps: list[dict[str, Any]] = []
        environment_events: list[object] = []
        context_events: list[object] = []
        for event in events:
            event_type = str(_value(event, "event_type") or "run_failed")
            summary = self._summary(event)
            if event_type in _ENVIRONMENT_EVENTS:
                environment_events.append(event)
                continue
            if event_type in _CONTEXT_EVENTS:
                context_events.append(event)
                continue
            if event_type.endswith("_started"):
                pending.setdefault(self._pair_key(event_type, _value(event, "phase"), summary), []).append(event)
                continue
            if event_type in _TERMINAL_EVENTS:
                key = self._pair_key(event_type, _value(event, "phase"), summary)
                candidates = pending.get(key, [])
                start = candidates.pop(0) if candidates else None
                if not candidates:
                    pending.pop(key, None)
                if start is None:
                    family = event_type.rsplit("_", 1)[0]
                    compatible = next((pending_key for pending_key, values in pending.items() if values and pending_key[0] == family and (pending_key[1] == (_value(event, "phase") or "") or family == "output_validation")), None)
                    if compatible:
                        start = pending[compatible].pop(0)
                        if not pending[compatible]:
                            pending.pop(compatible, None)
                steps.append(self._step(start or event, event))
                continue
            # A historical runtime bug could persist ``*_started`` and then
            # only ``run_failed``. Close every still-pending operation with an
            # explicitly inferred failed terminal so the UI never reports a
            # terminal Run as still running. The immutable source sequences
            # remain visible and the inference is labeled in the safe detail.
            if event_type == "run_failed":
                for pending_key, values in list(pending.items()):
                    while values:
                        start = values.pop(0)
                        start_type = str(_value(start, "event_type") or "operation_started")
                        inferred_type = start_type.removesuffix("_started") + "_failed"
                        inferred_summary = {
                            **self._summary(start),
                            **summary,
                            "terminal_inferred": True,
                            "terminal_evidence": "Run 已结束为失败，但该操作缺少对应完成或失败事件；此终态由 Run 失败事实补全。",
                        }
                        terminal = type("InferredTerminalEvent", (), {
                            "run_id": _value(event, "run_id"),
                            "sequence": _value(event, "sequence"),
                            "event_type": inferred_type,
                            "phase": _value(start, "phase"),
                            "status": "failed",
                            "safe_summary_json": inferred_summary,
                            "started_at": _value(start, "started_at"),
                            "completed_at": _value(event, "completed_at") or _value(event, "started_at"),
                            "latency_ms": _value(event, "latency_ms"),
                            "error_code": _value(event, "error_code"),
                        })()
                        steps.append(self._step(start, terminal))
                    pending.pop(pending_key, None)
                continue
            # A standalone run_failed only summarizes the already attached
            # failed step and must not create a duplicate failure card.
            if event_type == "output_price_validation":
                continue
            steps.append(self._step(event))
        if environment_events:
            steps.append(self._environment_step(environment_events))
        if context_events:
            steps.append(self._context_step(context_events))
        for values in pending.values():
            steps.extend(self._step(event) for event in values)
        context_snapshot = _value(run, "context_snapshot_json", {}) if run is not None else {}
        linked_item = context_snapshot.get("linked_item") if isinstance(context_snapshot, dict) else None
        request_text = _value(request_message, "content") if request_message is not None else None
        for step in steps:
            if step["detail"].get("event_type") == "request_received":
                if run is not None:
                    step["detail"].setdefault("run_id", _value(run, "id"))
                    step["detail"].setdefault("request_id", _value(run, "source_message_id"))
                    step["detail"].setdefault("session_id", context_snapshot.get("debug_session_id") if isinstance(context_snapshot, dict) else None)
                    step["detail"].setdefault("received_at", step.get("started_at"))
                if request_text and not step["detail"].get("user_message"):
                    step["detail"]["user_message"] = str(request_text)
                    step["summary"] = f"收到 {len(str(request_text))} 个字符的咨询问题。"
                if linked_item and not step["detail"].get("linked_item"):
                    step["detail"]["linked_item"] = linked_item
            if step["detail"].get("event_type") == "context_packaged" and linked_item and not step["detail"].get("linked_item"):
                step["detail"]["linked_item"] = linked_item
        steps.sort(key=lambda step: (step["event_sequence_start"] or 0, step["event_sequence_end"] or 0))
        for index, step in enumerate(steps[:-1]):
            if step["detail"].get("decision_guard") != "search_query_not_grounded":
                continue
            next_step = steps[index + 1]
            if next_step.get("kind") == "tool_call":
                step["summary"] = "搜索词超出买家原话；该历史 Run 随后仍执行了工具"
                step["detail"]["why"] = (
                    "该历史 Run 已记录参数 grounding 不通过，但旧版在一次修正耗尽后仍继续执行工具。"
                    "当前 Runtime 已改为第二次不合格即 fail-closed。"
                )
                if isinstance(step["detail"].get("data_flow"), dict):
                    step["detail"]["data_flow"]["output"] = step["summary"]
        if _value(run, "error_code") == "tool_search_argument_grounding_failed":
            guarded_steps = [
                step for step in steps
                if step["detail"].get("decision_guard") == "search_query_not_grounded"
            ]
            if guarded_steps:
                terminal_guard = guarded_steps[-1]
                terminal_guard["summary"] = "搜索词再次超出买家原话，未执行工具并终止 Run"
                terminal_guard["detail"]["why"] = (
                    "第一次参数越界后 Runtime 已要求模型只使用买家原词；"
                    "第二次仍越界，因此服务端 fail-closed，未执行商品工具。"
                )
                if isinstance(terminal_guard["detail"].get("data_flow"), dict):
                    terminal_guard["detail"]["data_flow"]["output"] = terminal_guard["summary"]
        for display_order, step in enumerate(steps, 1):
            step["sequence"] = display_order
            step["display_order"] = display_order
        return steps


def _value(row: object, name: str, default: Any = None) -> Any:
    return getattr(row, name, default)


def build_persisted_execution_steps(
    events: list[object],
    safe_error: Callable[[str | None], dict | None],
    *,
    run: object | None = None,
    request_message: object | None = None,
    historical_messages: list[object] | None = None,
) -> list[dict[str, Any]]:
    """Project persisted facts; legacy records use ``build_execution_steps``."""
    return AgentExecutionTraceProjector(
        safe_error,
        historical_messages=historical_messages,
    ).project(events, run=run, request_message=request_message)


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


def _safe_child_calls(value: object) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for raw in value[:20] if isinstance(value, list) else []:
        if not isinstance(raw, dict):
            continue
        result_count, products = _safe_product_summary(raw.get("output"))
        try:
            latency_ms = max(0, int(raw.get("latency_ms") or 0))
        except (TypeError, ValueError):
            latency_ms = 0
        calls.append({
            "tool_call_id": str(raw.get("tool_call_id") or "")[:160],
            "tool_name": normalize_historical_product_tool_name(str(raw.get("tool_name") or "")),
            "arguments": _safe_tool_arguments(raw.get("arguments")),
            "output": {"result_count": result_count, "products": products},
            "latency_ms": latency_ms,
            "status": "success" if raw.get("status") == "success" else "failed",
            "error_code": str(raw.get("error_code") or "")[:120] or None,
            "span_id": str(raw.get("span_id") or "")[:160] or None,
            "parent_span_id": str(raw.get("parent_span_id") or "")[:160] or None,
        })
    return calls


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

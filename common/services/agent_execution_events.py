"""Append-only privacy-safe event writer for Agent runs."""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from common.models import AgentExecutionEvent

_SAFE_KEYS = frozenset({
    "message_window_count", "settings_version", "credential_version", "allowed_tool_count",
    "source_id", "source_version", "source_hash", "result_count", "tool_name", "arguments",
    "products", "provider_call_index", "attempt", "provider_name", "model", "request_schema",
    "response_schema", "token_budget", "prompt_tokens", "completion_tokens", "cached_prompt_tokens", "total_tokens",
    "validation", "validation_code", "final_answer_length", "error", "run_source", "quote_id",
    "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code",
    "correlation_id", "retryable",
    # Debug-only observability projections. These fields are intentionally
    # allowlisted by name and populated from already parsed values only.
    "user_message", "search_grounding", "safe_history", "tool_names", "tool_schema_summary",
    "system_prompt_hash", "temperature", "max_tokens", "tool_choice", "timeout_seconds",
    "assistant_content", "tool_calls", "finish_reason", "validation_rules",
    "correction_reason", "previous_candidate", "corrected_candidate", "candidate_answer", "debug_mode",
    "owner_isolation", "intent", "price_intent", "quote_requested", "context_hash",
    # Stable operation identity.  These values are deliberately stored in the
    # existing JSON projection so old databases need no destructive migration.
    "span_id", "parent_span_id", "operation_kind", "operation_index",
    # Debug data-flow snapshots.  They are built from server-side allowlists,
    # never from raw Provider or inventory response objects.
    "linked_item", "linked_item_snapshot_hash", "session_id", "request_id",
    "business_prompt", "prompt_version", "platform_prompt_version",
    "reply_contract_kind", "reply_contract_version", "reply_contract_hash",
    "reply_contract_title_count",
    "sales_policy_public", "selected_reply_policies",
    "prompt_composition", "safety_policy_version", "safety_policy_hash",
    "sales_policy_version", "sales_policy_hash",
    "credential_health", "max_tool_rounds", "pricing_status",
    "history_messages", "role_counts", "grounded_product_ids", "truncated",
    "summary_until_message_id", "recent_message_ids", "retrieved_history_message_ids",
    "message_origin_counts", "high_trust_commitment_message_ids",
    "external_history_count", "session_history_count", "deduplicated_count",
    "reply_group_count", "source_conversation",
    "truncation_reason", "intent_details", "decision_type", "provider_request_id",
    "validation_checks", "failure_fragment", "failure_evidence", "allow_correction",
    "correction_instruction", "product_source_name", "source_version_hash",
    "client_submitted_at", "server_received_at", "processing_started_at", "completed_at",
    "client_timestamp_valid", "client_to_server_latency_ms", "queue_duration_ms",
    "processing_duration_ms", "total_duration_ms", "parallel_group_id", "parallel",
    "parallel_call_count", "child_calls", "tool_call_id", "parent_operation",
})

_SPAN_TOKEN = re.compile(r"[^a-z0-9_.:-]+")


def _span_token(value: object, fallback: str) -> str:
    text = _SPAN_TOKEN.sub("-", str(value or "").strip().casefold()).strip("-")
    return text[:80] or fallback


def _operation_kind(event_type: str, phase: str | None) -> str:
    if event_type == "request_received":
        return "request"
    if event_type in {"user_scope_resolved", "configuration_resolved"}:
        return "environment_load"
    if event_type in {"context_built", "price_intent_detected"}:
        return "context_build"
    if event_type.startswith("tool_"):
        return "tool_execution"
    if event_type.startswith("output_validation"):
        return "output_revalidation" if phase == "output_revalidation" else "output_validation"
    if event_type.startswith("provider_"):
        return {
            "decision": "provider_decision",
            "final_generation": "provider_final_generation",
            "output_correction": "correction_generation",
        }.get(phase or "", "provider_call")
    if event_type == "final_answer_ready":
        return "final_answer_ready"
    return _span_token(event_type, "run_event")


def safe_event_summary(value: dict[str, Any] | None) -> dict[str, Any]:
    raw = value or {}
    output = {key: raw[key] for key in raw if key in _SAFE_KEYS}
    # Stored JSON must remain a projection, never a pass-through container for
    # a Provider payload.  Drop forbidden nested keys recursively as a second
    # line of defence against future call sites.
    forbidden = {"reasoning_content", "authorization", "cookie", "api_key", "raw_response", "raw_json", "system_prompt", "cost_price", "reference_price", "reported_quantity", "stock_quantity", "unit"}
    def sanitize(item: Any) -> Any:
        if isinstance(item, dict):
            return {str(key): sanitize(value) for key, value in item.items() if str(key).casefold() not in forbidden}
        if isinstance(item, list):
            return [sanitize(entry) for entry in item[:20]]
        if isinstance(item, str):
            return item[:4000]
        return item if isinstance(item, (int, float, bool)) or item is None else str(item)[:4000]
    output = {key: sanitize(value) for key, value in output.items()}
    # Do not accidentally accept nested raw response/prompt/reasoning keys.
    return output


class ExecutionEventWriter:
    def __init__(self, session: AsyncSession, *, platform_user_id: int, run_id: int, debug_session_id: str | None, config_snapshot_hash: str | None, context_hash: str | None):
        self.session = session
        self.platform_user_id = platform_user_id
        self.run_id = run_id
        self.debug_session_id = debug_session_id
        self.config_snapshot_hash = config_snapshot_hash
        self.context_hash = context_hash
        self.sequence = 0
        # Stable, non-secret identifier for correlating API diagnostics and
        # server logs after reload.  It deliberately contains no user/session
        # material and remains the same for every event in one Run.
        self.correlation_id = f"AR-{run_id:08X}"

    async def emit(self, event_type: str, *, phase: str | None = None, status: str = "success", summary: dict[str, Any] | None = None, started_at: datetime | None = None, completed_at: datetime | None = None, latency_ms: int | None = None, error_code: str | None = None) -> None:
        self.sequence += 1
        raw_summary = dict(summary or {})
        operation_kind = str(raw_summary.get("operation_kind") or _operation_kind(event_type, phase))
        attempt = max(1, int(raw_summary.get("attempt") or 1))
        operation_index = max(1, int(
            raw_summary.get("operation_index")
            or raw_summary.get("provider_call_index")
            or raw_summary.get("tool_call_index")
            or attempt
        ))
        if operation_kind == "environment_load":
            operation_index = 1
        span_id = str(raw_summary.get("span_id") or f"run-{self.run_id}:{_span_token(operation_kind, 'operation')}:{operation_index}:{attempt}")
        parent_span_id = raw_summary.get("parent_span_id")
        if parent_span_id is None and operation_kind != "request":
            parent_span_id = f"run-{self.run_id}:request:1:1"
        safe_summary = safe_event_summary({
            **raw_summary,
            "correlation_id": self.correlation_id,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "operation_kind": operation_kind,
            "operation_index": operation_index,
            "attempt": attempt,
        })
        self.session.add(AgentExecutionEvent(
            platform_user_id=self.platform_user_id, run_id=self.run_id, debug_session_id=self.debug_session_id,
            sequence=self.sequence, event_type=event_type, phase=phase, status=status,
            safe_summary_json=safe_summary, config_snapshot_hash=self.config_snapshot_hash,
            context_hash=self.context_hash, started_at=started_at, completed_at=completed_at or datetime.now(timezone.utc),
            latency_ms=latency_ms, error_code=error_code,
        ))
        await self.session.flush()

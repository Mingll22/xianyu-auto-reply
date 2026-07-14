"""Append-only privacy-safe event writer for Agent runs."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from common.models import AgentExecutionEvent

_SAFE_KEYS = frozenset({
    "message_window_count", "settings_version", "credential_version", "allowed_tool_count",
    "source_id", "source_version", "source_hash", "result_count", "tool_name", "arguments",
    "products", "provider_call_index", "attempt", "provider_name", "model", "request_schema",
    "response_schema", "token_budget", "prompt_tokens", "completion_tokens", "total_tokens",
    "validation", "validation_code", "final_answer_length", "error", "run_source", "quote_id",
    "approved_price_fen", "currency", "decision", "expires_at", "public_reason_code",
    "correlation_id", "retryable",
    # Debug-only observability projections. These fields are intentionally
    # allowlisted by name and populated from already parsed values only.
    "user_message", "safe_history", "tool_names", "tool_schema_summary",
    "system_prompt_hash", "temperature", "max_tokens", "tool_choice", "timeout_seconds",
    "assistant_content", "tool_calls", "finish_reason", "validation_rules",
    "correction_reason", "previous_candidate", "corrected_candidate", "candidate_answer", "debug_mode",
    "owner_isolation", "intent", "price_intent", "quote_requested", "context_hash",
})


def safe_event_summary(value: dict[str, Any] | None) -> dict[str, Any]:
    raw = value or {}
    output = {key: raw[key] for key in raw if key in _SAFE_KEYS}
    # Stored JSON must remain a projection, never a pass-through container for
    # a Provider payload.  Drop forbidden nested keys recursively as a second
    # line of defence against future call sites.
    forbidden = {"reasoning_content", "authorization", "cookie", "api_key", "raw_response", "raw_json", "system_prompt", "cost_price", "reference_price"}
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
        safe_summary = safe_event_summary({**(summary or {}), "correlation_id": self.correlation_id})
        self.session.add(AgentExecutionEvent(
            platform_user_id=self.platform_user_id, run_id=self.run_id, debug_session_id=self.debug_session_id,
            sequence=self.sequence, event_type=event_type, phase=phase, status=status,
            safe_summary_json=safe_summary, config_snapshot_hash=self.config_snapshot_hash,
            context_hash=self.context_hash, started_at=started_at, completed_at=completed_at or datetime.now(timezone.utc),
            latency_ms=latency_ms, error_code=error_code,
        ))
        await self.session.flush()

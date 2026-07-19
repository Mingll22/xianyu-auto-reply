"""Focused contracts for stable Debug idempotency, tracing, and safe fixtures."""
from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

import pytest

from app.api.routes.agent import DebugRunPayload, _safe_error, _tool_definition_response
from app.services.agent_debug_fixture_manager import AgentDebugFixtureManager, DebugFixtureError
from app.services.agent_execution_steps import build_persisted_execution_steps
from common.models import AgentExecutionEvent, AgentToolDefinition
from common.services.agent_execution_events import ExecutionEventWriter, safe_event_summary
from common.services.agent_provider_client import classify_provider_error
from common.services.product_source_router import ProductSourceError, ProductSourceRouter


class _Scalars:
    def __init__(self, value): self.value = value
    def scalar_one_or_none(self): return self.value


class _Session:
    def __init__(self, result=None):
        self.result = result
        self.added = []
    async def execute(self, _statement): return _Scalars(self.result)
    def add(self, value): self.added.append(value)
    async def flush(self): return None


def test_debug_request_id_is_stable_uuid_and_extra_runtime_controls_are_forbidden():
    payload = DebugRunPayload(message="hello")
    assert isinstance(payload.request_id, UUID)
    supplied = DebugRunPayload(message="hello", request_id="123e4567-e89b-12d3-a456-426614174000")
    assert str(supplied.request_id) == "123e4567-e89b-12d3-a456-426614174000"
    assert not hasattr(supplied, "runtime_mode")
    assert not hasattr(supplied, "adapter")


def test_stable_tool_response_projects_the_same_input_and_output_field_contract():
    tool = AgentToolDefinition(
        id=1,
        group_id=2,
        stable_tool_name="product.search_products",
        display_name="搜索商品",
        description="搜索商品",
        tool_kind="product_http_get_v1",
        read_only=True,
        method="GET",
        path_template="/api/products",
        parameter_mapping_json={"query": "q"},
        response_mapping_json={
            "items_path": "items",
            "fields": {
                "product_id": "id",
                "title": "fullname",
                "category_path": "matched_category_path_display",
                "unit": "ptypeunit",
            },
        },
        safe_output_schema_json={"schema": "product_search", "version": "v1"},
        input_schema_json={"type": "object", "properties": {}},
        output_schema_json={"type": "object", "properties": {}},
        field_mapping_json={
            "input": {"q": {"internal_name": "query", "mapped": True, "mappable": True}},
            "output": {
                "items.id": {"internal_name": "product_id", "mapped": True, "mappable": True},
                "items.fullname": {"internal_name": "title", "mapped": True, "mappable": True},
                "items.matched_category_path_display": {"internal_name": "category_path", "mapped": True, "mappable": True},
                "items.ptypeunit": {"internal_name": "unit", "mapped": True, "mappable": True},
            },
        },
        imported_from="openapi",
        timeout_seconds=8,
        enabled=True,
        version=1,
        last_test_status=None,
        last_tested_at=None,
    )

    response = _tool_definition_response(tool)

    assert response.model_visible_fields == ["category_path", "product_id", "title"]
    assert response.debug_visible_fields == response.model_visible_fields
    assert response.field_mapping_json["output"]["items.matched_category_path_display"]["internal_name"] == "category_path"
    assert response.field_mapping_json["output"]["items.ptypeunit"]["mapped"] is False
    assert response.field_mapping_json["output"]["items.ptypeunit"]["mappable"] is False


@pytest.mark.asyncio
async def test_execution_writer_adds_reload_stable_correlation_id_without_sensitive_fields():
    session = _Session()
    writer = ExecutionEventWriter(session, platform_user_id=7, run_id=42, debug_session_id="session", config_snapshot_hash="a" * 64, context_hash="b" * 64)
    await writer.emit("provider_decision_started", phase="decision", status="running", summary={"attempt": 1, "model": "deepseek-chat", "prompt": "hidden", "reasoning_content": "hidden"})

    event = session.added[0]
    assert isinstance(event, AgentExecutionEvent)
    assert event.safe_summary_json == {
        "attempt": 1,
        "model": "deepseek-chat",
        "correlation_id": "AR-0000002A",
        "span_id": "run-42:provider_decision:1:1",
        "parent_span_id": "run-42:request:1:1",
        "operation_kind": "provider_decision",
        "operation_index": 1,
    }
    assert "hidden" not in repr(event.safe_summary_json)


def test_persisted_event_projection_resolves_started_event_after_terminal_event():
    events = [
        SimpleNamespace(id=1, run_id=42, sequence=1, event_type="provider_decision_started", phase="decision", status="running", safe_summary_json={"attempt": 1, "correlation_id": "AR-0000002A"}, error_code=None, started_at=None, completed_at=None, latency_ms=None),
        SimpleNamespace(id=2, run_id=42, sequence=2, event_type="provider_decision_failed", phase="decision", status="failed", safe_summary_json={"attempt": 1, "retryable": True, "correlation_id": "AR-0000002A"}, error_code="provider_timeout", started_at=None, completed_at=None, latency_ms=1000),
    ]
    steps = build_persisted_execution_steps(events, _safe_error)

    assert [step["status"] for step in steps] == ["failed"]
    assert steps[0]["event_sequence_start"] == 1
    assert steps[0]["event_sequence_end"] == 2
    assert steps[0]["title"] == "模型调用"
    assert steps[0]["retryable"] is True
    assert steps[0]["detail"]["attempt"] == 1
    assert steps[0]["detail"]["correlation_id"] == "AR-0000002A"


def test_persisted_event_projection_keeps_in_flight_start_running():
    event = SimpleNamespace(id=1, run_id=42, sequence=1, event_type="provider_decision_started", phase="decision", status="running", safe_summary_json={"attempt": 1}, error_code=None, started_at=None, completed_at=None, latency_ms=None)

    assert build_persisted_execution_steps([event], _safe_error)[0]["status"] == "running"


@pytest.mark.asyncio
async def test_execution_writer_reuses_span_for_one_operation_and_separates_correction():
    session = _Session()
    writer = ExecutionEventWriter(session, platform_user_id=7, run_id=42, debug_session_id="session", config_snapshot_hash=None, context_hash=None)
    await writer.emit("output_validation_started", phase="output_validation", status="running", summary={"attempt": 1, "operation_index": 1})
    await writer.emit("output_validation_failed", phase="output_validation", status="failed", summary={"attempt": 1, "operation_index": 1}, error_code="output_validation_failed")
    await writer.emit("provider_final_started", phase="output_correction", status="running", summary={"attempt": 1, "operation_index": 2})
    await writer.emit("provider_final_completed", phase="output_correction", status="success", summary={"attempt": 1, "operation_index": 2})

    summaries = [event.safe_summary_json for event in session.added]
    assert summaries[0]["span_id"] == summaries[1]["span_id"]
    assert summaries[2]["span_id"] == summaries[3]["span_id"]
    assert summaries[0]["span_id"] != summaries[2]["span_id"]
    assert summaries[0]["operation_kind"] == "output_validation"
    assert summaries[2]["operation_kind"] == "correction_generation"
    assert all(summary["parent_span_id"] == "run-42:request:1:1" for summary in summaries)


def test_provider_error_classifier_uses_specific_safe_codes():
    assert classify_provider_error(401, {}) == "provider_auth_failed"
    assert classify_provider_error(429, {}) == "provider_rate_limited"
    assert classify_provider_error(404, {"error": {"message": "model missing"}}) == "provider_model_not_found"
    assert classify_provider_error(400, {"error": {"message": "tool schema invalid"}}) == "provider_schema_incompatible"
    assert classify_provider_error(503, {}) == "provider_upstream_5xx"


def test_safe_error_has_actionable_source_contract():
    timeout = _safe_error("source_timeout")
    schema = _safe_error("source_schema_invalid")
    assert timeout == {
        "code": "source_timeout", "message": "商品源响应超时", "stage": "tool_execution",
        "retryable": True, "action": "请稍后重试或检查商品源超时设置。", "safe_detail": "商品源响应超时",
    }
    assert schema["retryable"] is False
    assert schema["stage"] == "tool_execution"


@pytest.mark.asyncio
async def test_debug_fixture_modes_are_owner_scoped_and_open_no_network(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    source = SimpleNamespace(id=8, source_type="debug_fixture_v1")
    fixture = SimpleNamespace(mode="success")
    router = ProductSourceRouter(_Session(fixture), 7)

    body, status, _ = await router._debug_fixture_request(source, "search", {"query": "网球拍", "limit": 3})
    assert status == 200
    assert [row["id"] for row in body["items"]] == ["debug-racket-100", "debug-racket-98"]

    fixture.mode = "timeout"
    with pytest.raises(ProductSourceError, match="source_timeout"):
        await router._debug_fixture_request(source, "search", {"query": "网球拍"})
    fixture.mode = "schema_invalid"
    body, _, _ = await router._debug_fixture_request(source, "search", {})
    assert body == {"unexpected": "shape"}


@pytest.mark.asyncio
async def test_debug_fixture_is_hard_disabled_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(DebugFixtureError, match="debug_fixture_disabled"):
        await AgentDebugFixtureManager(_Session()).status(platform_user_id=1, namespace="safe")
    router = ProductSourceRouter(_Session(SimpleNamespace(mode="success")), 1)
    with pytest.raises(ProductSourceError, match="source_not_allowed"):
        await router._debug_fixture_request(SimpleNamespace(id=1, source_type="debug_fixture_v1"), "search", {})


def test_safe_event_summary_rejects_prompt_raw_response_and_credentials():
    summary = safe_event_summary({
        "correlation_id": "AR-00000001", "attempt": 2, "retryable": True,
        "prompt": "secret", "reasoning_content": "secret", "raw_response": {"token": "secret"},
        "authorization": "secret", "cookie": "secret",
    })
    assert summary == {"correlation_id": "AR-00000001", "attempt": 2, "retryable": True}


def test_safe_event_summary_recursively_removes_inventory_numbers_from_child_calls():
    summary = safe_event_summary({
        "child_calls": [{
            "tool_name": "product.search_products",
            "output": {
                "result_count": 1,
                "products": [{
                    "product_id": "safe-1",
                    "title": "Wilson Clash V3",
                    "availability_state": "in_stock",
                    "stock_quantity": 56,
                    "unit": "支",
                }],
            },
        }],
    })

    rendered = repr(summary)
    assert "Wilson Clash V3" in rendered
    assert "stock_quantity" not in rendered and "'unit'" not in rendered
    assert "56" not in rendered

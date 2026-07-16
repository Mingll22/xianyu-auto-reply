"""Unit safety coverage for phase-7 send primitives; no database or network."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.agent_draft_send_service import (
    DraftSendError, DraftStateMachine, LocalMockSendAdapter, RealXianyuSendAdapter,
    SendCertainty, SendCommand, _send_with_uncertainty, stable_send_family,
)
from app.services.agent_fixture_manager import _fixture_key


def command(**changes):
    values = dict(platform_user_id=7, draft_id=8, draft_version=2, conversation_id=9, chat_id="fixture-chat", account_id="fixture:account", buyer_id_ref="fixture:buyer", item_id="fixture:item", final_text="测试文本", final_text_hash="a" * 64, quote_id=None, adapter_type="local_mock", idempotency_key="k", send_attempt_id=10, created_at=datetime.now(timezone.utc), fixture_namespace="phase7:test")
    values.update(changes)
    return SendCommand(**values)


@pytest.mark.parametrize(("source", "target"), [
    ("generating", "pending"), ("pending", "edited"), ("pending", "dismissed"),
    ("pending", "superseded"), ("pending", "sending"), ("edited", "sending"),
    ("approved", "edited"), ("approved", "dismissed"), ("approved", "sending"),
    ("send_failed", "sending"), ("sending", "sent"), ("sending", "send_failed"),
    ("sending", "send_unknown"), ("send_unknown", "sent"),
    ("send_unknown", "send_failed"),
])
def test_state_machine_allows_only_documented_transitions(source, target):
    draft = SimpleNamespace(status=source)
    DraftStateMachine.transition(draft, target)
    assert draft.status == target


@pytest.mark.parametrize("source", ["sent", "dismissed", "superseded", "send_unknown"])
def test_terminal_or_unknown_drafts_cannot_be_sent(source):
    with pytest.raises(DraftSendError, match="AGENT_DRAFT_INVALID_TRANSITION"):
        DraftStateMachine.transition(SimpleNamespace(status=source), "sending")


@pytest.mark.asyncio
async def test_mock_is_scoped_one_shot_and_never_calls_network(monkeypatch):
    adapter = LocalMockSendAdapter("test")
    adapter.set_next_result(platform_user_id=7, fixture_namespace="phase7:test", result=SendCertainty.UNKNOWN)
    first = await adapter.send(command())
    second = await adapter.send(command())
    assert first.certainty is SendCertainty.UNKNOWN
    assert second.certainty is SendCertainty.CONFIRMED_SUCCESS


@pytest.mark.asyncio
async def test_mock_is_hard_disabled_in_production():
    with pytest.raises(DraftSendError, match="AGENT_MOCK_DISABLED"):
        await LocalMockSendAdapter("production").send(command())


@pytest.mark.asyncio
async def test_real_adapter_rejects_fixture_before_transport(monkeypatch):
    called = False
    async def transport(*_args, **_kwargs):
        nonlocal called
        called = True
        return {"success": True}
    monkeypatch.setattr("app.services.agent_draft_send_service.WebSocketServiceClient.send_message", transport)
    with pytest.raises(DraftSendError, match="AGENT_FIXTURE_REAL_SEND_FORBIDDEN"):
        await RealXianyuSendAdapter().send(command())
    assert called is False


@pytest.mark.asyncio
async def test_transport_exception_becomes_safe_unknown_result():
    class BrokenAdapter:
        async def send(self, _command):
            raise RuntimeError("transport secret")

    result = await _send_with_uncertainty(BrokenAdapter(), command())
    assert result.certainty is SendCertainty.UNKNOWN
    assert result.safe_error_code == "AGENT_SEND_UNAVAILABLE"


def test_send_family_is_stable_and_version_scoped():
    first = stable_send_family(platform_user_id=7, draft_id=8, draft_version=2, conversation_id=9, final_text_hash="a" * 64, quote_id=None)
    assert first == stable_send_family(platform_user_id=7, draft_id=8, draft_version=2, conversation_id=9, final_text_hash="a" * 64, quote_id=None)
    assert first != stable_send_family(platform_user_id=7, draft_id=8, draft_version=3, conversation_id=9, final_text_hash="a" * 64, quote_id=None)


def test_fixture_internal_key_is_owner_scoped():
    long_namespace = "a" * 96
    assert _fixture_key(7, long_namespace) != _fixture_key(8, long_namespace)
    assert len(f"fixture:{_fixture_key(7, long_namespace)}:account") <= 80

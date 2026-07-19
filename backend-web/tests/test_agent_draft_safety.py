"""草稿审批闭环的纯单元安全测试；不调用真实 DeepSeek 或闲鱼发送。"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.agent_draft_send_service import AgentDraftSendService
from app.api.routes.agent_drafts import CurrentConversation, ObservedBuyerMessage, _observed_source_ids
from common.agent.runtime import stable_source_message_id
from common.schemas.agent import AgentSettingsUpdate


def test_fallback_source_message_id_is_stable_and_scoped():
    first = stable_source_message_id(cookie_id="a", chat_id="c", item_id="i", sender_id="buyer", message_time="1", content="您好")
    assert first == stable_source_message_id(cookie_id="a", chat_id="c", item_id="i", sender_id="buyer", message_time="1", content="您好")
    assert first != stable_source_message_id(cookie_id="a", chat_id="other", item_id="i", sender_id="buyer", message_time="1", content="您好")
    assert first.startswith("fallback:")


@pytest.mark.parametrize(("payload", "success", "code"), [
    ({"success": True, "data": {"send_status": "success"}}, True, None),
    ({"success": True, "data": {"send_status": "failed", "send_fail_reason": "secret"}}, False, "AGENT_SEND_REJECTED"),
    ({"success": True, "data": {"send_status": "unknown"}}, False, "AGENT_SEND_UNCONFIRMED"),
    ({"success": False, "message": "Authorization secret"}, False, "AGENT_SEND_UNAVAILABLE"),
])
@pytest.mark.asyncio
async def test_send_adapter_maps_only_safe_state(monkeypatch, payload, success, code):
    seen = {}

    async def send(_self, account_id, chat_id, content, **kwargs):
        seen.update(account_id=account_id, chat_id=chat_id, content=content, **kwargs)
        return payload

    monkeypatch.setattr("app.services.agent_draft_send_service.WebSocketServiceClient.send_message", send)
    result = await AgentDraftSendService().send(account_id="account", chat_id="chat", content="reply", idempotency_key="idempotency")
    assert result.success is success
    assert result.code == code
    assert seen == {"account_id": "account", "chat_id": "chat", "content": "reply", "wait_result": True}
    assert "secret" not in str(result)


def test_trigger_mode_accepts_only_safe_values():
    assert AgentSettingsUpdate(trigger_mode="manual").trigger_mode == "manual"
    assert AgentSettingsUpdate(trigger_mode="incoming_draft").trigger_mode == "incoming_draft"
    with pytest.raises(ValueError):
        AgentSettingsUpdate(trigger_mode="auto_send")


def test_reply_mode_auto_remains_a_legacy_configuration_value_only():
    # 运行时只以新的 auto_send_enabled 决定发送；旧 reply_mode 不参与。
    assert AgentSettingsUpdate(reply_mode="auto").reply_mode == "auto"


def test_observed_buyer_tail_has_stable_source_ids_for_one_merged_run():
    payload = CurrentConversation(
        cookie_id="account-1",
        chat_id="chat-1",
        buyer_id="buyer-1",
        observed_buyer_messages=[
            ObservedBuyerMessage(content="有现货吗", sent_at=datetime(2026, 7, 18, 2, 0, tzinfo=timezone.utc)),
            ObservedBuyerMessage(source_message_id="remote-2", content="两支多少钱", sent_at=datetime(2026, 7, 18, 2, 1, tzinfo=timezone.utc)),
        ],
    )
    first = _observed_source_ids(payload)
    assert first == _observed_source_ids(payload)
    assert "remote-2" in first
    assert len(first) == 2


def test_auto_send_flag_is_independent_from_legacy_reply_mode():
    update = AgentSettingsUpdate(auto_send_enabled=True, reply_mode="draft")
    assert update.auto_send_enabled is True
    assert update.reply_mode == "draft"

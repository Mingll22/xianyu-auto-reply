"""草稿审批闭环的纯单元安全测试；不调用真实 DeepSeek 或闲鱼发送。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.agent_draft_send_service import AgentDraftSendService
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
    # 运行时不以 reply_mode 决定发送；该字段仅允许读取旧配置。
    assert AgentSettingsUpdate(reply_mode="auto").reply_mode == "auto"

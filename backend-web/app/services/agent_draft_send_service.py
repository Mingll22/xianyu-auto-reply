"""人工批准 Agent 草稿的唯一发送适配层。

这里不实现闲鱼协议，只封装既有 backend-web -> websocket 内部发送接口，
并把底层响应收敛为稳定、无敏感信息的结果。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.services.websocket_client import WebSocketServiceClient


@dataclass(frozen=True)
class AgentDraftSendResult:
    success: bool
    code: str | None = None


class AgentDraftSendService:
    async def send(self, *, account_id: str, chat_id: str, content: str, idempotency_key: str) -> AgentDraftSendResult:
        # idempotency_key 由草稿状态机持久化；当前 websocket 内部接口不记录它，
        # 因此不能向下游透传任何 Cookie、Token、设备信息或原始响应。
        response = await WebSocketServiceClient().send_message(
            account_id, chat_id, content, wait_result=True,
        )
        if not isinstance(response, dict) or not response.get("success"):
            return AgentDraftSendResult(False, "AGENT_SEND_UNAVAILABLE")
        data = response.get("data") if isinstance(response.get("data"), dict) else {}
        if data.get("send_status") == "failed":
            return AgentDraftSendResult(False, "AGENT_SEND_REJECTED")
        # wait_result=True 时内部接口只会给 success/failed；保守处理未知结果，避免
        # 将不能确认的发送写成 sent。
        if data.get("send_status") != "success":
            return AgentDraftSendResult(False, "AGENT_SEND_UNCONFIRMED")
        return AgentDraftSendResult(True)

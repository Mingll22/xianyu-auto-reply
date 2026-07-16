"""Read-only adapter from the existing Goofish IM client into the sync domain."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from app.services.chat_new.im_session_manager import get_im_session_manager
from common.utils.xianyu_message_parser import interpret_content, load_content_json
from common.services.conversation_sync import (
    ConversationSyncError,
    RemoteConversation,
    RemoteMessage,
    RemotePage,
)


def _timestamp(value) -> datetime:
    numeric = int(value or 0)
    if numeric > 10_000_000_000:
        numeric = numeric / 1000
    return datetime.fromtimestamp(numeric, tz=timezone.utc).replace(tzinfo=None)


def _json_object(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _conversation_facts(raw: dict, myid: str) -> dict | None:
    single = _json_object(raw.get("singleChatConversation"))
    cid = str(single.get("cid") or "").split("@")[0]
    if not cid:
        return None
    first = str(single.get("pairFirst") or "").split("@")[0]
    second = str(single.get("pairSecond") or "").split("@")[0]
    counterparty = second if first == myid else first
    if not counterparty or counterparty == "0":
        return None
    return {"cid": cid, "counterparty_id": counterparty, "changed_at": raw.get("modifyTime")}


def _message_facts(raw: dict, myid: str) -> dict | None:
    message = _json_object(raw.get("message"))
    extension = _json_object(message.get("extension"))
    sender_id = str(extension.get("senderUserId") or "").split("@")[0]
    content = _json_object(message.get("content"))
    custom = _json_object(content.get("custom"))
    decoded = load_content_json(custom.get("data") or "")
    text = ""
    images: list[str] = []
    message_type = "system"
    if decoded is not None:
        text, images, detected = interpret_content(decoded)
        message_type = detected or ("card" if "title" in decoded or "template" in decoded else "unknown")
        if message_type == "card" and not text:
            text = str(decoded.get("title") or decoded.get("template") or "[卡片消息]")
    if not text:
        text = str(custom.get("summary") or ("[图片]" if images else "[非文本消息]"))
    return {
        "message_id": str(message.get("messageId") or "") or None,
        "client_message_id": str(message.get("uuid") or extension.get("clientMessageId") or "") or None,
        "sender_id": sender_id or None,
        "is_self": sender_id == myid,
        "type": message_type,
        "text": text,
        "images": images,
        "time": message.get("createAt") or message.get("time"),
    }


class GoofishConversationSyncProvider:
    def __init__(self, account_id: str):
        self.account_id = account_id

    async def _client(self):
        try:
            return await get_im_session_manager().get_or_connect(self.account_id)
        except Exception as exc:
            raise ConversationSyncError(
                "CONVERSATION_SYNC_REMOTE_UNAVAILABLE", "在线聊天只读连接不可用"
            ) from exc

    async def list_conversations(self, *, cursor: str | None, limit: int) -> RemotePage:
        client = await self._client()
        body = await client.get_conversations(
            start_timestamp=int(cursor) if cursor else None, limit=limit
        )
        if not isinstance(body, dict) or body.get("code"):
            raise ConversationSyncError("CONVERSATION_SYNC_REMOTE_ERROR", "会话列表读取失败")
        items = []
        for wrapped in body.get("userConvs", []):
            raw = wrapped.get("singleChatUserConversation", wrapped)
            parsed = _conversation_facts(raw, client.myid)
            if not parsed:
                continue
            changed = _timestamp(parsed.get("changed_at"))
            items.append(
                RemoteConversation(
                    platform_conversation_id=parsed["cid"],
                    counterparty_id=parsed.get("counterparty_id"),
                    remote_updated_at=changed,
                    last_message_at=changed,
                )
            )
        next_cursor = body.get("nextCursor")
        return RemotePage(tuple(items), str(next_cursor) if next_cursor else None, bool(body.get("hasMore")))

    async def list_messages(
        self, *, platform_conversation_id: str, cursor: str | None, limit: int
    ) -> RemotePage:
        client = await self._client()
        body = await client.get_messages(
            platform_conversation_id,
            start_timestamp=int(cursor) if cursor else None,
            limit=limit,
        )
        if not isinstance(body, dict) or body.get("code"):
            raise ConversationSyncError("CONVERSATION_SYNC_REMOTE_ERROR", "聊天记录读取失败")
        items = []
        for raw in body.get("userMessageModels", []):
            parsed = _message_facts(raw, client.myid)
            if not parsed:
                continue
            images = parsed.get("images") or []
            fingerprints = tuple(
                hashlib.sha256(str(url).encode("utf-8")).hexdigest()[:16] for url in images
            )
            sender_role = "seller" if parsed.get("is_self") else "buyer"
            items.append(
                RemoteMessage(
                    platform_conversation_id=platform_conversation_id,
                    platform_message_id=parsed.get("message_id") or None,
                    client_message_id=parsed.get("client_message_id") or None,
                    sender_platform_id=parsed.get("sender_id") or None,
                    sender_role=sender_role,
                    direction="outbound" if parsed.get("is_self") else "inbound",
                    message_type=parsed.get("type") or "unknown",
                    content=parsed.get("text") or ("[图片]" if images else "[非文本消息]"),
                    created_at=_timestamp(parsed.get("time")),
                    attachment_count=len(images),
                    attachment_fingerprints=fingerprints,
                )
            )
        next_cursor = body.get("nextCursor")
        return RemotePage(tuple(items), str(next_cursor) if next_cursor else None, bool(body.get("hasMore")))

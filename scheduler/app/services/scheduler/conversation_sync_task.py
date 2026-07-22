"""Scheduled read-only conversation synchronization delegated to backend-web."""
from __future__ import annotations

from loguru import logger

from app.core.config import get_settings
from app.core.http_client import get_http_client


class ConversationSyncTaskService:
    async def execute(self) -> None:
        settings = get_settings()
        token = settings.conversation_sync_service_token
        if not token:
            logger.warning("[会话同步] 服务令牌未配置，任务按 fail-closed 跳过")
            return
        result = await get_http_client().post(
            f"{settings.backend_web_service_url.rstrip('/')}/api/v1/admin/agent/conversation-sync/internal/scheduled",
            headers={"X-Conversation-Sync-Token": token},
        )
        if not result.get("success"):
            logger.warning("[会话同步] 周期任务失败 code={}", result.get("code", "unknown"))
            return
        data = result.get("data") or {}
        logger.info(
            "[会话同步] 周期任务已入队 accounts={} queued={} already_running={} deferred={}",
            data.get("accounts", 0),
            data.get("queued", 0),
            data.get("already_running", 0),
            data.get("deferred", 0),
        )


conversation_sync_task_service = ConversationSyncTaskService()

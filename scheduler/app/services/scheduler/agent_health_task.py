"""Agent 依赖服务主动健康检查任务。"""
from __future__ import annotations

from loguru import logger

from common.services.agent_global_service import (
    run_deepseek_active_probe,
    run_product_intelligence_active_probe,
)


class AgentHealthTaskService:
    async def probe_deepseek(self) -> None:
        try:
            await run_deepseek_active_probe()
        except Exception:
            # 明细已由共享服务安全地写入健康表；调度日志不带凭据或上游正文。
            logger.exception("[Agent健康检查] DeepSeek 主动检查执行失败")

    async def probe_product_intelligence(self) -> None:
        try:
            await run_product_intelligence_active_probe()
        except Exception:
            logger.exception("[Agent健康检查] 商品服务主动检查执行失败")


agent_health_task_service = AgentHealthTaskService()

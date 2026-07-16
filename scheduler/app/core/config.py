"""
Scheduler服务配置模块

功能：
1. 继承common配置基类
2. 添加Scheduler服务特定配置
3. 从.env文件读取配置
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field

from common.core.config import BaseConfig


class SchedulerConfig(BaseConfig):
    """
    Scheduler服务配置类
    
    包含Scheduler服务特定配置：
    - 服务端口
    - 服务间通信URL
    """

    # 服务配置
    project_name: str = Field(default="Xianyu Scheduler Service")
    service_port: int = Field(default=8091, alias="SCHEDULER_PORT")
    
    # 服务间通信URL
    websocket_service_url: str = Field(
        default="http://localhost:8090",
        alias="WEBSOCKET_SERVICE_URL"
    )
    backend_web_service_url: str = Field(
        default="http://localhost:8089", alias="BACKEND_WEB_SERVICE_URL"
    )

    # 开发 reload 模式只保留无业务副作用的 Agent 健康探测，避免每次保存代码触发订单、
    # 备份、私信等旧定时任务。生产默认 False，保持现有行为。
    dev_health_only: bool = Field(default=False, alias="SCHEDULER_DEV_HEALTH_ONLY")


@lru_cache
def get_settings() -> SchedulerConfig:
    """返回缓存的配置实例"""
    return SchedulerConfig()

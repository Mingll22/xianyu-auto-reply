"""管理员全局 Agent 配置与可观测性 API。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from common.models import User
from common.schemas.agent import (
    AgentObservabilityMetricsResponse,
    AgentProviderFailureResponse,
    AgentRuntimeStatusResponse,
    AgentSettingsAdminResponse,
    AgentSettingsUpdate,
)
from common.schemas.common import ApiResponse
from common.services.agent_global_service import (
    AgentGlobalSettingsService,
    AgentHealthService,
    AgentObservabilityService,
    get_agent_public_status,
)

admin_settings_router = APIRouter(prefix="/agent-settings", tags=["Agent设置"])
admin_observability_router = APIRouter(prefix="/agent-observability", tags=["Agent可观测性"])
status_router = APIRouter(prefix="/agent", tags=["Agent状态"])


@admin_settings_router.get("", response_model=AgentSettingsAdminResponse)
async def get_agent_settings(
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentSettingsAdminResponse:
    """仅管理员可读取完整 Key；此路由不能复用普通系统设置接口。"""
    service = AgentGlobalSettingsService(session)
    setting = await service.get_or_create()
    return service.to_admin_response(setting)


@admin_settings_router.put("", response_model=AgentSettingsAdminResponse)
async def update_agent_settings(
    payload: AgentSettingsUpdate,
    current_admin: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentSettingsAdminResponse:
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=422, detail="请至少提交一项 Agent 设置")
    service = AgentGlobalSettingsService(session)
    setting, key_changed = await service.update(update_data, current_admin.id)
    await session.commit()
    await session.refresh(setting)

    # 凭据变更后立即进行一次轻量 /models 检查；无 Key 时只记录 unconfigured，绝不发 HTTP。
    if key_changed:
        await AgentHealthService(session).test_deepseek(setting, check_type="manual_test")
        await session.commit()
        await session.refresh(setting)
    return service.to_admin_response(setting)


@admin_settings_router.post("/test", response_model=ApiResponse)
async def test_agent_settings(
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> ApiResponse:
    setting = await AgentGlobalSettingsService(session).get_or_create()
    check = await AgentHealthService(session).test_deepseek(setting, check_type="manual_test")
    await session.commit()
    if check.success:
        return ApiResponse(success=True, message="DeepSeek 连接测试成功", data={"status": check.status, "latency_ms": check.latency_ms})
    return ApiResponse(
        success=False,
        message="DeepSeek 尚不可用" if check.status != "unconfigured" else "尚未配置 DeepSeek Key",
        data={"status": check.status, "http_status": check.http_status},
    )


@admin_observability_router.get("/metrics", response_model=AgentObservabilityMetricsResponse)
async def get_agent_observability_metrics(
    range: Literal["24h", "7d", "30d"] = Query("24h"),
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentObservabilityMetricsResponse:
    return await AgentObservabilityService(session).metrics(range)


@admin_observability_router.get("/failures", response_model=list[AgentProviderFailureResponse])
async def get_agent_observability_failures(
    limit: int = Query(50, ge=1, le=100),
    _: User = Depends(deps.get_current_admin_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> list[AgentProviderFailureResponse]:
    return await AgentObservabilityService(session).failures(limit)


@status_router.get("/status", response_model=AgentRuntimeStatusResponse)
async def get_agent_status(
    _: User = Depends(deps.get_current_active_user),
    session: AsyncSession = Depends(deps.get_db_session),
) -> AgentRuntimeStatusResponse:
    """普通用户安全状态：没有 Key、提示词、内部错误或上游响应。"""
    return await get_agent_public_status(session)

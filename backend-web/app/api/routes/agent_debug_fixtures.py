"""Admin-only lifecycle for the lightweight Agent Debug product fixture."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.services.agent_debug_fixture_manager import AgentDebugFixtureManager, DebugFixtureError
from common.models import User


router = APIRouter(prefix="/agent-debug/fixture", tags=["Agent调试数据"])


class FixtureNamespacePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    namespace: str = Field(min_length=1, max_length=96)


class FixtureModePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["success", "timeout", "schema_invalid", "upstream_500"]


async def _safe(awaitable):
    try:
        return await awaitable
    except DebugFixtureError as exc:
        status = 404 if exc.code == "debug_fixture_not_found" else 403 if exc.code == "debug_fixture_disabled" else 409
        raise HTTPException(status, detail={"error_code": exc.code}) from exc


@router.post("/initialize")
async def initialize(payload: FixtureNamespacePayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _safe(AgentDebugFixtureManager(session).initialize(platform_user_id=current.id, namespace=payload.namespace))


@router.get("/{namespace}")
async def status(namespace: str, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _safe(AgentDebugFixtureManager(session).status(platform_user_id=current.id, namespace=namespace, missing_ok=True))


@router.post("/{namespace}/mode")
async def set_mode(namespace: str, payload: FixtureModePayload, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _safe(AgentDebugFixtureManager(session).set_mode(platform_user_id=current.id, namespace=namespace, mode=payload.mode))


@router.post("/{namespace}/cleanup")
async def cleanup(namespace: str, current: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _safe(AgentDebugFixtureManager(session).cleanup(platform_user_id=current.id, namespace=namespace))

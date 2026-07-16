"""Admin-only development/test API for isolated Agent fixtures."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.services.agent_fixture_manager import AgentFixtureManager, FixtureError
from common.models import User

router = APIRouter(prefix="/agent/fixtures", tags=["Agent Fixture"])

class Namespace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    namespace: str = Field(min_length=1, max_length=96)

class Mock(Namespace):
    result: str

async def _call(fn):
    try: return await fn
    except FixtureError as exc: raise HTTPException(403 if exc.code == "AGENT_FIXTURE_DISABLED" else 409, detail={"code": exc.code}) from exc

@router.post("/initialize")
async def initialize(payload: Namespace, current_user: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _call(AgentFixtureManager(session).initialize(platform_user_id=current_user.id, namespace=payload.namespace))

@router.post("/status")
async def status(payload: Namespace, current_user: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _call(AgentFixtureManager(session).status(platform_user_id=current_user.id, namespace=payload.namespace))

@router.post("/mock-next")
async def mock_next(payload: Mock, current_user: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _call(AgentFixtureManager(session).set_mock_result(platform_user_id=current_user.id, namespace=payload.namespace, result=payload.result))

@router.post("/cleanup")
async def cleanup(payload: Namespace, current_user: User = Depends(deps.get_current_admin_user), session: AsyncSession = Depends(deps.get_db_session)):
    return await _call(AgentFixtureManager(session).cleanup(platform_user_id=current_user.id, namespace=payload.namespace))

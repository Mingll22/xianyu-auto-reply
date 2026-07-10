from __future__ import annotations
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api import deps
from app.services.websocket_client import WebSocketServiceClient
from common.agent.runtime import AgentRuntime
from common.models import AgentApprovalAction, AgentConversation, AgentReplyDraft, AgentRun, User, XYAccount
from common.utils.auth_scope import is_admin_user
router=APIRouter(prefix="/agent",tags=["Agent草稿"])
class Edit(BaseModel): model_config=ConfigDict(extra="forbid"); content:str=Field(min_length=1,max_length=500)
class CurrentConversation(BaseModel):
    model_config=ConfigDict(extra="forbid")
    cookie_id:str=Field(min_length=1,max_length=80); chat_id:str=Field(min_length=1,max_length=128); buyer_id:str|None=Field(default=None,max_length=80); item_id:str|None=Field(default=None,max_length=80)
async def conversation_for_user(session,conversation_id,user):
    c=await session.get(AgentConversation,conversation_id)
    if not c: raise HTTPException(404,"会话不存在")
    if not is_admin_user(user):
        account=(await session.execute(select(XYAccount).where(XYAccount.account_id==c.cookie_id,XYAccount.owner_id==user.id))).scalar_one_or_none()
        if not account: raise HTTPException(403,"无权操作该会话")
    return c
def view(d): return {"id":d.id,"conversation_id":d.conversation_id,"agent_run_id":d.agent_run_id,"content":d.content,"edited_content":d.edited_content,"effective_content":d.edited_content or d.content,"status":d.status,"created_at":d.created_at,"updated_at":d.updated_at}
@router.get("/drafts/pending")
async def pending(current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    stmt=select(AgentReplyDraft,AgentConversation).join(AgentConversation,AgentConversation.id==AgentReplyDraft.conversation_id).where(AgentReplyDraft.status.in_(["pending","edited"]))
    if not is_admin_user(current_user):stmt=stmt.join(XYAccount,XYAccount.account_id==AgentConversation.cookie_id).where(XYAccount.owner_id==current_user.id)
    return [view(x[0]) for x in (await session.execute(stmt.order_by(AgentReplyDraft.updated_at.desc()))).all()]
@router.post("/drafts/current")
async def current_draft(payload:CurrentConversation,current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    account=(await session.execute(select(XYAccount).where(XYAccount.account_id==payload.cookie_id))).scalar_one_or_none()
    if not account or (not is_admin_user(current_user) and account.owner_id!=current_user.id):raise HTTPException(403,"无权访问该账号")
    c=(await session.execute(select(AgentConversation).where(AgentConversation.cookie_id==payload.cookie_id,AgentConversation.chat_id==payload.chat_id).order_by(AgentConversation.updated_at.desc()))).scalars().first()
    if not c:return None
    d=(await session.execute(select(AgentReplyDraft).where(AgentReplyDraft.conversation_id==c.id,AgentReplyDraft.status.in_(["pending","edited"])).order_by(AgentReplyDraft.id.desc()))).scalars().first();return view(d) if d else None
@router.post("/drafts/generate-current")
async def generate_current(payload:CurrentConversation,current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    account=(await session.execute(select(XYAccount).where(XYAccount.account_id==payload.cookie_id))).scalar_one_or_none()
    if not account or (not is_admin_user(current_user) and account.owner_id!=current_user.id):raise HTTPException(403,"无权访问该账号")
    existing=(await session.execute(select(AgentConversation).where(AgentConversation.cookie_id==payload.cookie_id,AgentConversation.chat_id==payload.chat_id).order_by(AgentConversation.updated_at.desc()))).scalars().first()
    result=await AgentRuntime(session).generate(cookie_id=payload.cookie_id,chat_id=payload.chat_id,buyer_id=(existing.buyer_id if existing else payload.buyer_id),item_id=(existing.item_id if existing else payload.item_id),source_message_id=f"manual:{datetime.now(timezone.utc).timestamp()}",content="请根据当前会话生成一条安全、简洁的回复草稿。",force=True);await session.commit()
    if result.status!="draft_pending":raise HTTPException(409,detail={"code":result.error_code or result.status,"message":"草稿生成失败"})
    d=(await session.execute(select(AgentReplyDraft).where(AgentReplyDraft.agent_run_id==result.run_id))).scalar_one();return view(d)
@router.get("/conversations/{conversation_id}/draft")
async def draft(conversation_id:int,current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    await conversation_for_user(session,conversation_id,current_user); d=(await session.execute(select(AgentReplyDraft).where(AgentReplyDraft.conversation_id==conversation_id,AgentReplyDraft.status.in_(["pending","edited"])).order_by(AgentReplyDraft.id.desc()))).scalars().first(); return view(d) if d else None
@router.post("/conversations/{conversation_id}/generate-draft")
async def generate(conversation_id:int,current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    c=await conversation_for_user(session,conversation_id,current_user); result=await AgentRuntime(session).generate(cookie_id=c.cookie_id,chat_id=c.chat_id,buyer_id=c.buyer_id,item_id=c.item_id,source_message_id=f"manual:{datetime.now(timezone.utc).timestamp()}",content="请根据当前会话生成一条安全、简洁的回复草稿。",force=True); await session.commit()
    if result.status!="draft_pending":raise HTTPException(409,detail={"code":result.error_code or result.status,"message":"草稿生成失败"})
    d=(await session.execute(select(AgentReplyDraft).where(AgentReplyDraft.agent_run_id==result.run_id))).scalar_one();return view(d)
@router.put("/drafts/{draft_id}")
async def edit(draft_id:int,payload:Edit,current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    d=await session.get(AgentReplyDraft,draft_id)
    if not d:raise HTTPException(404,"草稿不存在")
    await conversation_for_user(session,d.conversation_id,current_user)
    if d.status not in {"pending","edited"}:raise HTTPException(409,"草稿不可编辑")
    before=d.edited_content or d.content;d.edited_content=payload.content.strip();d.status="edited";session.add(AgentApprovalAction(draft_id=d.id,actor_user_id=current_user.id,action="edit",before_content=before,after_content=d.edited_content));await session.commit();return view(d)
@router.post("/drafts/{draft_id}/dismiss")
async def dismiss(draft_id:int,current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    d=await session.get(AgentReplyDraft,draft_id)
    if not d:raise HTTPException(404,"草稿不存在")
    await conversation_for_user(session,d.conversation_id,current_user)
    if d.status not in {"pending","edited"}:raise HTTPException(409,"草稿不可忽略")
    d.status="dismissed";session.add(AgentApprovalAction(draft_id=d.id,actor_user_id=current_user.id,action="dismiss",before_content=d.edited_content or d.content,after_content=None));await session.commit();return view(d)
@router.post("/drafts/{draft_id}/approve")
async def approve(draft_id:int,current_user:User=Depends(deps.get_current_active_user),session:AsyncSession=Depends(deps.get_db_session)):
    d=await session.get(AgentReplyDraft,draft_id)
    if not d:raise HTTPException(404,"草稿不存在")
    c=await conversation_for_user(session,d.conversation_id,current_user)
    if d.status not in {"pending","edited"}:raise HTTPException(409,"草稿已处理")
    text=(d.edited_content or d.content).strip(); d.status="approved"; await session.flush()
    response=await WebSocketServiceClient().send_message(c.cookie_id,c.chat_id,text)
    if not response.get("success"): d.status="edited" if d.edited_content else "pending"; await session.commit();raise HTTPException(502,detail={"code":"AGENT_SEND_FAILED","message":"发送失败，请人工重试"})
    d.status="sent"; run=await session.get(AgentRun,d.agent_run_id)
    if run:run.status="sent"
    session.add(AgentApprovalAction(draft_id=d.id,actor_user_id=current_user.id,action="approve",before_content=text,after_content=text));await session.commit();return view(d)

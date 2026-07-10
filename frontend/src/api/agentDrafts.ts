import { post, put } from '@/utils/request'
const PREFIX='/api/v1/agent'
export interface AgentDraft { id:number; conversation_id:number; agent_run_id:number; content:string; edited_content:string|null; effective_content:string; status:string }
export interface AgentConversationInput { cookie_id:string; chat_id:string; buyer_id?:string; item_id?:string }
export const getCurrentDraft=(payload:AgentConversationInput)=>post<AgentDraft|null>(`${PREFIX}/drafts/current`,payload)
export const generateCurrentDraft=(payload:AgentConversationInput)=>post<AgentDraft>(`${PREFIX}/drafts/generate-current`,payload)
export const updateAgentDraft=(id:number,content:string)=>put<AgentDraft>(`${PREFIX}/drafts/${id}`,{content})
export const approveAgentDraft=(id:number)=>post<AgentDraft>(`${PREFIX}/drafts/${id}/approve`)
export const dismissAgentDraft=(id:number)=>post<AgentDraft>(`${PREFIX}/drafts/${id}/dismiss`)

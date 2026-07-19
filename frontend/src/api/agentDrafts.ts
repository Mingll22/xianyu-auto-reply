import { get, post, put } from '@/utils/request'
const PREFIX='/api/v1/agent'
export interface AgentDraft { id:number; conversation_id:number; agent_run_id:number; content:string; edited_content:string|null; effective_content:string; version:number; status:'pending'|'edited'|'approved'|'sending'|'sent'|'dismissed'|'expired'|'superseded'|'send_failed'|'send_unknown'; chat_id?:string|null; account_id?:string|null; quote_id?:string|null; created_at?:string; updated_at?:string }
export interface ObservedBuyerMessage { source_message_id?:string; content:string; sent_at:string }
export interface AgentConversationInput { cookie_id:string; chat_id:string; buyer_id?:string; item_id?:string; regenerate?:boolean; observed_buyer_messages?:ObservedBuyerMessage[] }
export interface AgentRuntimeStatus { enabled:boolean; auto_send_enabled:boolean; configured:boolean; available:boolean; health_status:string; default_model:string; trigger_mode:'manual'|'incoming_draft' }
export const getCurrentDraft=(payload:AgentConversationInput)=>post<AgentDraft|null>(`${PREFIX}/drafts/current`,payload)
export const generateCurrentDraft=(payload:AgentConversationInput)=>post<AgentDraft>(`${PREFIX}/drafts/generate-current`,payload)
export const updateAgentDraft=(id:number,content:string,version:number)=>put<AgentDraft>(`${PREFIX}/drafts/${id}`,{content,version})
export const approveAgentDraft=(id:number)=>post<AgentDraft>(`${PREFIX}/drafts/${id}/approve`)
export const dismissAgentDraft=(id:number)=>post<AgentDraft>(`${PREFIX}/drafts/${id}/dismiss`)
export const reconcileAgentDraft=(id:number,sent:boolean,reason:string)=>post<AgentDraft>(`${PREFIX}/drafts/${id}/reconcile`,{sent,reason})
export const getPendingAgentDrafts=()=>get<AgentDraft[]>(`${PREFIX}/drafts/pending`)
export const getAgentRuntimeStatus=()=>get<AgentRuntimeStatus>(`${PREFIX}/status`)

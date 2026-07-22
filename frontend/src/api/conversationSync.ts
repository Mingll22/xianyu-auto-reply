import { get, patch, post } from '@/utils/request'

const SYNC = '/api/v1/admin/agent/conversation-sync'
const POLICY = '/api/v1/admin/agent/reply-policies'

export interface SyncStatus {
  account_id: string
  scope: 'conversations' | 'messages'
  platform_conversation_id?: string | null
  remote_cursor?: string | null
  backfill_completed: boolean
  active_window_start_at?: string | null
  active_window_end_at?: string | null
  watermark_at?: string | null
  last_success_at?: string | null
  last_attempt_at?: string | null
  consecutive_failures: number
  last_error_code?: string | null
  cursor_version: number
}

export interface SyncRun {
  sync_run_id: string
  batch_id?: string | null
  retry_of_sync_run_id?: string | null
  attempt: number
  account_id: string
  scope: string
  trigger_source: string
  sync_mode: 'batch' | 'initial_backfill' | 'resume_backfill' | 'resume_window' | 'incremental_day'
  window_start_at?: string | null
  window_end_at?: string | null
  platform_conversation_id?: string | null
  status: string
  started_at: string
  finished_at?: string | null
  heartbeat_at?: string | null
  current_scope?: string | null
  current_conversation_id?: string | null
  processed_count: number
  total_count: number
  fetched_count: number
  inserted_count: number
  updated_count: number
  deduplicated_count: number
  ambiguous_count: number
  page_count: number
  truncated: boolean
  error_code?: string | null
  diagnostic?: SyncDiagnostic | null
}

export interface SyncDiagnostic {
  code: string
  title: string
  message: string
  action: string
  retryable: boolean
  severity: 'info' | 'warning' | 'error'
}

export interface SyncQueueItem extends SyncRun {
  account_display_name: string
  account_connected: boolean
  queue_position?: number | null
  progress_percent: number
  duration_seconds: number
  stalled: boolean
}

export interface SyncQueuePage {
  summary: { queued: number; running: number; failed: number; completed: number }
  items: SyncQueueItem[]
}

export interface SyncQueueDetail {
  job: SyncQueueItem
  children: { total: number; completed: number; partial: number; failed: number }
  failures: SyncRun[]
  recent_children: SyncRun[]
}

export interface SyncOverviewAccount {
  account_id: string
  display_name: string
  account_status: string
  account_connected: boolean
  sync_state: 'never' | 'running' | 'completed' | 'partial' | 'failed'
  conversation_total: number
  conversation_pending: number
  message_total: number
  message_cursor_total: number
  message_backfill_completed: number
  resumable_scope_count: number
  failed_scope_count: number
  last_success_at?: string | null
  last_attempt_at?: string | null
  latest_run?: SyncRun | null
}

export interface SyncOverview {
  summary: {
    account_total: number
    account_completed: number
    account_attention: number
    conversation_total: number
    message_total: number
  }
  items: SyncOverviewAccount[]
}

export interface AccountsSyncResult {
  batch_id: string
  started_at: string
  status: 'queued' | 'already_running' | 'deferred'
  account_total: number
  account_queued: number
  account_already_running: number
  account_deferred: number
}

export interface CanonicalConversation {
  id: number
  account_id: string
  platform_conversation_id: string
  counterparty_name?: string | null
  item_id?: string | null
  item_title?: string | null
  last_message_preview?: string | null
  status: string
  needs_message_sync: boolean
  message_count: number
  remote_updated_at?: string | null
  last_message_at?: string | null
  message_sync?: {
    backfill_completed: boolean
    resumable: boolean
    last_success_at?: string | null
    last_attempt_at?: string | null
    last_error_code?: string | null
  } | null
}

export interface CanonicalMessage {
  id: number
  conversation_id: number
  platform_message_id?: string | null
  sender_platform_id?: string | null
  sender_role: string
  direction: string
  message_type: string
  content: string
  content_origin: string
  dispatch_origin: string
  reply_type: string
  origin_confidence: string
  reconciliation_status: string
  remote_created_at?: string | null
  remote_updated_at?: string | null
  ingested_at?: string | null
  attachment_summary?: Record<string, unknown>
  origin_evidence?: Record<string, unknown>
  delivery_status?: string | null
  is_recalled: boolean
  is_edited: boolean
  revision: number
}

export interface PolicyCandidate {
  id: number
  candidate_type: string
  intent: string
  scope: Record<string, unknown>
  support_count: number
  conflict_count: number
  confidence: number
  risk_level: string
  status: string
  proposed_rule?: string
  response_guideline?: string
  prohibited_behavior?: string[]
  required_tools?: string[]
  manual_review_conditions?: string[]
  source_message_ids: number[]
  evidence?: Array<{
    message_id: number
    buyer_question_context?: string | null
    seller_reply: string
    content_origin: string
    origin_confidence: string
  }>
  unanswered_review?: UnansweredReview | null
}

export interface UnansweredReview {
  id: number
  agent_run_id: number
  agent_conversation_id: number
  canonical_conversation_id?: number | null
  run_source: string
  buyer_message: string
  failure_code: string
  failure_stage: string
  status: 'open' | 'candidate_created' | 'dismissed'
  linked_candidate_id?: number | null
  resolution_note?: string | null
  created_at: string
  resolved_at?: string | null
  context_messages?: Array<{
    role: string
    content: string
    sent_at?: string | null
    origin?: string | null
    external_message_id?: string | null
  }>
  product_evidence?: Array<Record<string, unknown>>
  context_snapshot?: Record<string, unknown>
}

export interface ReviewedPolicy {
  id: number
  policy_key: string
  version: number
  status: string
  priority: number
  scope: Record<string, unknown>
  instructions: string
  effective_from?: string | null
  effective_until?: string | null
  source_candidate_id?: number | null
}

const query = (values: Record<string, string | number | undefined | null>) => {
  const params = new URLSearchParams()
  Object.entries(values).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  })
  return params.toString()
}

export const getSyncStatus = (accountId?: string) =>
  get<{ items: SyncStatus[] }>(`${SYNC}/status?${query({ account_id: accountId })}`)
export const getSyncOverview = () => get<SyncOverview>(`${SYNC}/overview`)
export const getSyncRuns = (accountId?: string) =>
  get<{ items: SyncRun[] }>(`${SYNC}/runs?${query({ account_id: accountId })}`)
export const getSyncQueue = (status: 'all' | 'active' | 'failed' | 'completed' = 'all') =>
  get<SyncQueuePage>(`${SYNC}/queue?${query({ status })}`)
export const getSyncQueueDetail = (syncRunId: string) =>
  get<SyncQueueDetail>(`${SYNC}/queue/${encodeURIComponent(syncRunId)}`)
export const retrySyncQueueJob = (syncRunId: string) =>
  post<SyncQueueItem>(`${SYNC}/queue/${encodeURIComponent(syncRunId)}/retry`, {})
export const syncAccounts = (accountIds?: string[]) =>
  post<AccountsSyncResult>(`${SYNC}/accounts/sync`, { account_ids: accountIds?.length ? accountIds : null })
export const syncConversationList = (accountId: string) =>
  post<SyncRun>(`${SYNC}/conversations/sync`, { account_id: accountId })
export const syncConversationMessages = (accountId: string, platformConversationId: string) =>
  post<SyncRun>(`${SYNC}/messages/sync`, { account_id: accountId, platform_conversation_id: platformConversationId })
export const listCanonicalConversations = (accountId?: string, limit = 50, offset = 0) =>
  get<{ total: number; items: CanonicalConversation[] }>(`${SYNC}/conversations?${query({ account_id: accountId, limit, offset })}`)
export const listCanonicalMessages = (conversationId: number) =>
  get<{ conversation_id: number; items: CanonicalMessage[] }>(`${SYNC}/conversations/${conversationId}/messages`)
export const listAmbiguousMessages = () => get<{ items: CanonicalMessage[] }>(`${SYNC}/messages-ambiguous`)
export const refreshConversationSummary = (conversationId: number) =>
  post<{ status: string; summary_until_message_id?: number | null }>(`${SYNC}/conversations/${conversationId}/summary-refresh`, {})
export const correctMessageOrigin = (messageId: number, note: string) =>
  patch<CanonicalMessage>(`${SYNC}/messages/${messageId}/origin`, {
    content_origin: 'human', dispatch_origin: 'human_action', reply_type: 'human', note,
  })

export const listPolicyCandidates = (status?: string, limit = 50, offset = 0) =>
  get<{ total: number; items: PolicyCandidate[] }>(`${POLICY}/candidates?${query({ status, limit, offset })}`)
export const getPolicyCandidate = (candidateId: number) => get<PolicyCandidate>(`${POLICY}/candidates/${candidateId}`)
export const generatePolicyCandidates = (conversationIds: number[]) =>
  post<{ created_count: number; items: PolicyCandidate[] }>(`${POLICY}/candidates/generate`, { conversation_ids: conversationIds })
export const approvePolicyCandidate = (candidateId: number, data: { instructions?: string; priority?: number; scope?: Record<string, unknown>; merge_policy_key?: string }) =>
  post<ReviewedPolicy>(`${POLICY}/candidates/${candidateId}/approve`, data)
export const rejectPolicyCandidate = (candidateId: number, note: string, oneTime = false) =>
  post<{ status: string }>(`${POLICY}/candidates/${candidateId}/reject`, { note, disposition: oneTime ? 'one_time_exception' : 'rejected' })
export const listReviewedPolicies = (status?: string) =>
  get<{ items: ReviewedPolicy[] }>(`${POLICY}/policies?${query({ status })}`)
export const disableReviewedPolicy = (policyId: number) => post<ReviewedPolicy>(`${POLICY}/policies/${policyId}/disable`, {})
export const reviseReviewedPolicy = (policyId: number, instructions: string) =>
  post<ReviewedPolicy>(`${POLICY}/policies/${policyId}/revise`, { instructions })
export const listUnansweredReviews = (status = 'open', limit = 50, offset = 0) =>
  get<{ total: number; items: UnansweredReview[] }>(`${POLICY}/unanswered?${query({ status, limit, offset })}`)
export const getUnansweredReview = (reviewId: number) =>
  get<UnansweredReview>(`${POLICY}/unanswered/${reviewId}`)
export const createCandidateFromUnanswered = (
  reviewId: number,
  data: { response_guideline: string; intent?: string; required_tools?: string[] },
) => post<{ review: UnansweredReview; candidate: PolicyCandidate }>(`${POLICY}/unanswered/${reviewId}/candidate`, data)
export const dismissUnansweredReview = (reviewId: number, note: string) =>
  post<UnansweredReview>(`${POLICY}/unanswered/${reviewId}/dismiss`, { note })

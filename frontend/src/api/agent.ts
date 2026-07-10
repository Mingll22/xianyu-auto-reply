import { get, post, put } from '@/utils/request'
import type { ApiResponse } from '@/types'

const ADMIN_SETTINGS_PREFIX = '/api/v1/admin/agent-settings'
const OBSERVABILITY_PREFIX = '/api/v1/admin/agent-observability'

export type AgentHealthStatus = 'unconfigured' | 'unknown' | 'healthy' | 'degraded' | 'unavailable' | 'disabled'
export type MetricsRange = '24h' | '7d' | '30d'

export interface AgentSettings {
  id: number
  enabled: boolean
  provider_preset: 'deepseek_official'
  base_url: string
  api_key: string
  credential_version: number
  default_model: string
  thinking_enabled: boolean
  reasoning_effort: 'low' | 'medium' | 'high' | null
  system_prompt: string
  reply_mode: 'draft' | 'auto'
  max_tool_rounds: number
  request_timeout_seconds: number
  allowed_tools: string[]
  updated_by: number | null
  created_at: string
  updated_at: string
}

export interface HealthCheckSummary {
  service_type: string
  status: AgentHealthStatus
  checked_at: string | null
  last_success_at: string | null
  last_error_at: string | null
  error_message_summary: string | null
  credential_version: number | null
}

export interface MetricsBucket {
  start_at: string
  provider_calls: number
  provider_success_count: number
  provider_failed_count: number
  provider_success_rate: number | null
  agent_runs: number
  agent_success_count: number
  agent_failed_count: number
  agent_success_rate: number | null
  tool_calls: number
  tool_success_rate: number | null
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  average_latency_ms: number | null
}

export interface AgentMetrics extends MetricsBucket {
  range: MetricsRange
  last_success_at: string | null
  last_error_at: string | null
  buckets: MetricsBucket[]
  health: {
    deepseek: HealthCheckSummary
    product_intelligence: HealthCheckSummary
  }
}

export interface AgentProviderFailure {
  id: number
  started_at: string
  model: string
  error_type: string | null
  http_status: number | null
  latency_ms: number | null
  request_type: string
  credential_version: number
}

export interface AgentLogPage<T> {
  page: number
  page_size: number
  total: number
  items: T[]
}

export interface AgentRunLog {
  id: number
  conversation_id: number
  source_message_id: string
  status: string
  model: string
  credential_version: number
  provider_call_count: number
  tool_call_count: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  error_code: string | null
  error_message_summary: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
}

export interface AgentProviderCallLog {
  id: number
  agent_run_id: number | null
  model: string
  request_type: string
  success: boolean
  http_status: number | null
  error_type: string | null
  error_code: string | null
  latency_ms: number | null
  prompt_tokens: number | null
  completion_tokens: number | null
  total_tokens: number | null
  tool_call_count: number
  credential_version: number
  started_at: string
}

export interface AgentToolCallLog {
  id: number
  agent_run_id: number
  sequence_no: number
  tool_name: string
  success: boolean
  error_code: string | null
  latency_ms: number | null
  created_at: string
}

export const getAgentSettings = () => get<AgentSettings>(ADMIN_SETTINGS_PREFIX)
export const updateAgentSettings = (payload: Partial<AgentSettings>) => put<AgentSettings>(ADMIN_SETTINGS_PREFIX, payload)
export const testAgentSettings = () => post<ApiResponse>(`${ADMIN_SETTINGS_PREFIX}/test`)
export const getAgentMetrics = (range: MetricsRange) => get<AgentMetrics>(`${OBSERVABILITY_PREFIX}/metrics?range=${range}`)
export const getAgentFailures = () => get<AgentProviderFailure[]>(`${OBSERVABILITY_PREFIX}/failures`)
export const getAgentRuns = () => get<AgentLogPage<AgentRunLog>>(`${OBSERVABILITY_PREFIX}/runs?page=1&page_size=50`)
export const getAgentProviderCalls = () => get<AgentLogPage<AgentProviderCallLog>>(`${OBSERVABILITY_PREFIX}/provider-calls?page=1&page_size=50`)
export const getAgentToolCalls = () => get<AgentLogPage<AgentToolCallLog>>(`${OBSERVABILITY_PREFIX}/tool-calls?page=1&page_size=50`)

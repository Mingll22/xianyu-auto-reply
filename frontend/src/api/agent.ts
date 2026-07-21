import { get, post, put } from '@/utils/request'
import type { ApiResponse } from '@/types'

const ADMIN_SETTINGS_PREFIX = '/api/v1/admin/agent-settings'
const OBSERVABILITY_PREFIX = '/api/v1/admin/agent-observability'

export type AgentHealthStatus = 'unconfigured' | 'unknown' | 'healthy' | 'degraded' | 'unavailable' | 'disabled'
export type MetricsRange = '24h' | '7d' | '30d'

export interface AgentSettings {
  id: number
  settings_version: number
  prompt_version: number
  enabled: boolean
  auto_send_enabled: boolean
  provider_preset: 'deepseek_official'
  base_url: string
  active_credential_id: number | null
  active_product_source_id: number | null
  // 兼容旧页面的临时字段；后端不返回、也不用于保存。
  api_key?: string
  credential_version?: number
  default_model: string
  temperature: number
  max_tokens: number
  thinking_enabled: boolean
  reasoning_effort: 'low' | 'medium' | 'high' | null
  system_prompt: string
  reply_mode: 'draft' | 'auto'
  trigger_mode: 'manual' | 'incoming_draft'
  max_tool_rounds: number
  request_timeout_seconds: number
  allowed_tools: string[]
  product_intelligence_enabled: boolean
  product_intelligence_base_url: string
  product_timeout_seconds: number
  product_retry_policy: string
  max_grounded_products: number
  product_last_test_status: AgentHealthStatus | null
  product_last_test_at: string | null
  product_last_test_latency_ms: number | null
  product_last_test_error_code: string | null
  updated_by: number | null
  created_at: string
  updated_at: string
}
export interface AgentCredential { id:number; name:string; masked_key:string; enabled:boolean; active:boolean; credential_version:number; last_test_status:string|null; last_test_at:string|null; last_success_at:string|null }
export type AgentCredentialDetail = AgentCredential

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
  end_at: string | null
  provider_calls: number
  provider_success_count: number
  provider_failed_count: number
  provider_success_rate: number | null
  agent_runs: number
  agent_success_count: number
  agent_failed_count: number
  agent_success_rate: number | null
  tool_calls: number
  tool_success_count: number
  tool_failed_count: number
  tool_success_rate: number | null
  tool_result_count: number
  tool_name_summary: Record<string,number>
  prompt_tokens: number
  completion_tokens: number
  cached_prompt_tokens: number
  cache_rate: number | null
  total_tokens: number
  average_latency_ms: number | null
  provider_average_latency_ms:number|null
  tool_average_latency_ms:number|null
  agent_average_latency_ms:number|null
  agent_p95_latency_ms:number|null
  provider_p95_latency_ms:number|null
  tool_p95_latency_ms:number|null
  agent_last_completed_at:string|null
  provider_last_completed_at:string|null
  tool_last_completed_at:string|null
  last_completed_at:string|null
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
  run_source: 'message' | 'debug_console'
  debug_session_id?: string | null
  model: string
  credential_version: number
  provider_call_count: number
  tool_call_count: number
  prompt_tokens: number
  completion_tokens: number
  cached_prompt_tokens: number
  total_tokens: number
  error_code: string | null
  error_message_summary: string | null
  started_at: string | null
  finished_at: string | null
  client_submitted_at:string|null
  server_received_at:string|null
  processing_started_at:string|null
  completed_at:string|null
  client_to_server_latency_ms:number|null
  queue_duration_ms:number|null
  processing_duration_ms:number|null
  total_duration_ms:number|null
  created_at: string
}

export interface AgentProviderCallLog {
  id: number
  agent_run_id: number | null
  conversation_id: number | null
  debug_session_id: string | null
  provider_preset: string
  model: string
  request_type: string
  phase: string | null
  attempt: number
  success: boolean
  http_status: number | null
  finish_reason: string | null
  error_type: string | null
  error_code: string | null
  latency_ms: number | null
  prompt_tokens: number | null
  completion_tokens: number | null
  cached_prompt_tokens: number | null
  total_tokens: number | null
  tool_call_count: number
  credential_version: number
  started_at: string
  finished_at: string
}

export interface AgentToolCallLog {
  id: number
  agent_run_id: number
  conversation_id: number | null
  debug_session_id: string | null
  sequence_no: number
  attempt: number
  tool_name: string
  tool_group: string | null
  success: boolean
  error_code: string | null
  latency_ms: number | null
  result_count: number | null
  created_at: string
}

export interface AgentErrorInfo {
  code: string
  message: string
  stage: string
  retryable: boolean
  action: string
  safe_detail: string
}

export type DebugStepKind = 'context_build' | 'provider_call' | 'tool_call' | 'tool_validation' | 'output_validation' | 'run_result' | 'preflight' | 'run_failed'
export type ProductAvailabilityState = 'in_stock'|'out_of_stock'|'recorded'|'unknown'
export interface DebugLinkedItem { catalog_id:number; item_id:string; title:string; status:string; image_url?:string|null; category?:string|null; linked_product_id?:string|null; detail_path:string; snapshot_hash:string }
export interface DebugSourceConversation { id:number; buyer_name:string; account_name:string; item_title:string|null; last_message_preview:string|null; last_message_at:string|null; message_count:number; linked_item:DebugLinkedItem|null }
export interface DebugPromptBlock { key:'BASE'|'CUSTOM'|'POLICY'|'SALES';title:string;version:string|number;content_visibility:'hash_only'|'safe_content';content_hash?:string;content?:string;character_count:number;rule_count?:number;summary:string }
export interface DebugTraceMessage { message_id?:string|null;role:string;content?:string;origin?:string|null;source?:string|null;content_hash?:string;content_length?:number;content_recovered?:boolean;created_at?:string|null }
export interface DebugStepDetail {
  phase?: string | null; provider?: string | null; model?: string | null; request_type?: string | null; run_source?: string | null; attempt?: number | null
  latency_ms?: number | null; prompt_tokens?: number | null; completion_tokens?: number | null; cached_prompt_tokens?:number|null; total_tokens?: number | null; finish_reason?: string | null; tool_call_count?: number | null; retry_index?: number | null; effective_prompt_hash?: string | null; resolved_config_hash?: string | null
  tool_name?: string | null; status?: string | null; retry_count?: number | null; arguments?: Record<string, string | number | boolean>; result_count?: number | null
  products?: Array<{ product_id:string; title:string; brand:string|null; model?:string|null; sku?:string|null; model_or_sku:string|null; category_path:string|null; availability_state:ProductAvailabilityState; image_available:boolean; updated_at:string|null; specification?:string|null }>; grounded_product_ids?: string[]
  history_message_count?: number | null; message_window_count?: number | null; historical_run_count?: number | null; grounded_evidence_count?: number | null; trusted_product_id_count?: number | null; truncated?: boolean | null; truncation_reason?: string | null; token_budget_summary?: string | null; token_budget?: number | null; allowed_tool_count?: number | null; settings_version?: number | null; credential_version?: number | null; source_id?: number | null; source_version?: number | null; source_hash?: string | null; item_attached?: boolean | null
  plain_text_check?: boolean; markdown_check?: boolean; product_limit_check?: boolean; price_wording_check?: boolean; inventory_commitment_check?: boolean; internal_field_leak_check?: boolean; correction_triggered?: boolean; correction_count?: number; validation_code?: string | null
  error?: AgentErrorInfo | null; retryable?: boolean; action?: string | null; event_type?: string | null; correlation_id?: string | null
  user_message?: string; safe_history?: DebugTraceMessage[]; tool_names?: string[]; tool_schema_summary?: string; system_prompt_hash?: string; temperature?: number; max_tokens?: number; tool_choice?: string; timeout_seconds?: number
  assistant_content?: string; tool_calls?: Array<{name:string;arguments:Record<string, string|number|boolean>}>; candidate_answer?: string; validation_rules?: Array<{code?:string;name:string;status:'PASS'|'FAIL'|'SKIPPED'|'NOT_APPLICABLE';check_object?:string;grounded_evidence?:string[];failure_fragment?:string|null;error_code?:string|null;allow_correction?:boolean}>; correction_reason?: string; owner_isolation?: string; debug_mode?: boolean; price_intent?: boolean; quote_requested?: boolean
  validation?: string; context_hash?: string; event_sequence_start?: number; event_sequence_end?: number; raw_event_sequences?: number[]
  why?: string; data_flow?: {input?:string;process?:string;output?:string}; linked_item?:DebugLinkedItem|null; linked_item_snapshot_hash?:string|null; session_id?:string|null; request_id?:string|null; run_id?:number|null; received_at?:string|null
  business_prompt?:string; prompt_version?:number; platform_prompt_version?:string; credential_health?:string; max_tool_rounds?:number; pricing_status?:string
  prompt_composition?:DebugPromptBlock[]; safety_policy_version?:number; safety_policy_hash?:string; sales_policy_version?:number; sales_policy_hash?:string
  sales_policy_public?:Record<string,unknown>; selected_reply_policies?:Array<{policy_id:number;version:number;instructions:string;safety_constraints:string[]}>
  history_messages?:DebugTraceMessage[]; role_counts?:Record<string,number>; intent_details?:Record<string, string|number|boolean|null>; decision_type?:'CALL_TOOL'|'ANSWER'|'CONTINUE'|'CORRECT_ANSWER'
  validation_checks?:Array<{code?:string;name:string;status:'PASS'|'FAIL'|'SKIPPED'|'NOT_APPLICABLE';check_object?:string;grounded_evidence?:string[];failure_fragment?:string|null;error_code?:string|null;allow_correction?:boolean}>; failure_fragment?:string|null; failure_evidence?:string|null; validation_reason?:string|null; allow_correction?:boolean
  correction_instruction?:string|null; previous_candidate?:string|null; corrected_candidate?:string|null; operation_kind?:string; operation_index?:number; span_id?:string; parent_span_id?:string
  terminal_inferred?:boolean; terminal_evidence?:string|null
  child_calls?:Array<{tool_call_id:string;tool_name:string;arguments:Record<string,unknown>;output:Record<string,unknown>;latency_ms:number;status:'success'|'failed';error_code?:string|null;span_id?:string;parent_span_id?:string}>
  client_submitted_at?:string|null;server_received_at?:string|null;processing_started_at?:string|null;completed_at?:string|null;client_to_server_latency_ms?:number|null;queue_duration_ms?:number|null;processing_duration_ms?:number|null;total_duration_ms?:number|null
}
export interface DebugTraceEvent {
  id?: string
  sequence: number
  step_id?: string
  display_order?: number
  group?: 'request_context' | 'model_tools' | 'final_reply'
  kind?: DebugStepKind
  type?: DebugStepKind | 'context_built' | 'run_completed'
  phase?: string | null
  phase_inferred?: boolean
  status: 'running' | 'success' | 'partial' | 'failed'
  title: string
  summary: string
  duration_ms?: number | null
  latency_ms?: number | null
  started_at?: string | null
  finished_at?: string | null
  created_at?: string
  retryable?: boolean
  detail_available?: boolean
  detail?: DebugStepDetail
  event_sequence_start?: number
  event_sequence_end?: number
  provider_call_index?: number
  model?: string
  finish_reason?: string
  prompt_tokens?: number
  completion_tokens?: number
  total_tokens?: number
  tool_name?: string
  arguments_summary?: string
  result_count?: number
  success?: boolean
  error_code?: string
  error?: AgentErrorInfo | null
  query?: string
  top_matches?: Array<{ product_id:string; title:string; brand:string|null; model?:string|null; sku?:string|null; model_or_sku:string|null; category_path:string|null; availability_state:ProductAvailabilityState; image_available:boolean; updated_at:string|null }>
  history_message_count?: number
  item_attached?: boolean
  allowed_tool_count?: number
}
export interface DebugSessionListItem { session_id:string; title:string; archived:boolean; item_id:string|null; linked_item?:DebugLinkedItem|null; source_conversation?:DebugSourceConversation|null; message_count:number; run_count:number; last_run_status:string|null; last_message_preview:string; last_active_at:string; created_at:string }
export interface DebugSessionList { items:DebugSessionListItem[]; page:number; page_size:number; total:number }
export interface DebugRunHistory { run_id:number; status:string; source_message_id:string; source_run_id:number|null; model:string; credential_id:number|null; credential_name:string|null; credential_version:number; provider_call_count:number; tool_call_count:number; prompt_tokens:number; completion_tokens:number; cached_prompt_tokens:number; total_tokens:number; elapsed_ms:number|null; total_duration_ms:number|null; retry_count:number; failure_phase:string|null; final_reply:string|null; error_code:string|null; error:AgentErrorInfo|null; error_message_summary:string|null; started_at:string|null; finished_at:string|null; created_at:string }
export interface DebugRunHistoryPage { items:DebugRunHistory[]; page:number; page_size:number; total:number }
export interface DebugHistoricalTrace { run:{ id:number; status:string; source_run_id:number|null; model:string; provider?:string|null; product_source?:string|null; credential_name:string|null; credential_version:number; provider_call_count:number; tool_call_count:number; prompt_tokens:number; completion_tokens:number; cached_prompt_tokens:number; total_tokens:number; retry_count:number; correlation_id:string; failure_step?:number|null; failure_step_title?:string|null; linked_item?:DebugLinkedItem|null; started_at:string|null; finished_at:string|null; elapsed_ms:number|null; client_submitted_at:string|null; server_received_at:string|null; processing_started_at:string|null; completed_at:string|null; client_to_server_latency_ms:number|null; queue_duration_ms:number|null; processing_duration_ms:number|null; total_duration_ms:number|null; final_reply:string|null; error_code:string|null; error:AgentErrorInfo|null; error_message_summary:string|null }; trace:DebugTraceEvent[] }
export interface DebugRunResult {
  session_id: string
  run_id: number | null
  status: string
  duplicate?: boolean
  reply_text: string | null
  usage: { provider_calls:number; tool_calls:number; prompt_tokens:number; completion_tokens:number; cached_prompt_tokens:number; total_tokens:number; elapsed_ms:number }
  trace: DebugTraceEvent[]
}
export interface DebugSession {
  session_id: string
  archived: boolean
  item_id: string | null
  linked_item?: DebugLinkedItem | null
  source_conversation?: DebugSourceConversation | null
  messages: Array<{ id:number; role:'user'|'assistant'|'tool'|'system'; content:string; agent_run_id:number|null; created_at:string; reply_group?:{reply_group_id:string;segments:string[];segment_count:number;delimiter_version:string}|null }>
  page:number
  page_size:number
  total_messages:number
  runs: Array<{ id:number; status:string; run_source:string; provider_call_count:number; tool_call_count:number; total_tokens:number; created_at:string }>
}
export type DebugFixtureMode = 'success' | 'timeout' | 'schema_invalid' | 'upstream_500'
export interface DebugFixtureStatus {
  namespace: string
  mode: DebugFixtureMode
  active: boolean
  product_source: { id:number; name:string; status:string|null } | null
  tools: string[]
  notice: string
}
export interface PromptComposition {
  platform_prompt_version:string; platform_prompt:string; safety_registry_version:string; safety_policy_version:number; safety_policy_hash:string
  dynamic_safety_prompt:string; dynamic_rules:Array<{code:string;name:string;hard_rule:boolean;enabled:boolean;instruction:string}>
  business_prompt:string; business_prompt_version:number; sales_policy_version:number; sales_policy_hash:string; dynamic_sales_prompt:string; public_sales_policy:Record<string,unknown>; effective_prompt:string; effective_prompt_hash:string; settings_version:number
  duplicate_markers:Array<{rule_code:string;rule_name:string;matched_text:string;message:string}>
  duplicate_warnings:Array<{rule_code:string;rule_name:string;matched_text:string;message:string}>
}
export interface ProductSource { id:number; name:string; source_type:'http_product_v1'; base_url:string; enabled:boolean; active:boolean; version:number; categories_endpoint:string; search_endpoint:string; detail_endpoint:string; parameter_mapping_json:Record<string, Record<string,string>>; response_mapping_json:Record<string, unknown>; protected_price_mapping_json:Record<string,string>; authentication_type:'none'|'bearer_token_reference'|'api_key_header_reference'; credential_configured:boolean; timeout_seconds:number; last_test_status:string|null; last_test_error_code:string|null; last_tested_at:string|null; created_at:string; updated_at:string }
export interface ProductSourceInput { name:string; source_type:'http_product_v1'; base_url:string; enabled:boolean; categories_endpoint:string; search_endpoint:string; detail_endpoint:string; parameter_mapping_json:Record<string, Record<string,string>>; response_mapping_json:Record<string, unknown>; protected_price_mapping_json:Record<string,string>; authentication_type:'none'|'bearer_token_reference'|'api_key_header_reference'; credential_reference?:string|null; timeout_seconds:number }
export interface ProductSourceTestResult { success:boolean; status:string; error_code:string|null; latency_ms:number; result_count:number; sample:Array<Record<string, unknown>>; source_version:number; source_hash:string }
export interface AgentToolFieldMapping { internal_name:string;mapped:boolean;mappable?:boolean;description?:string }
export interface AgentToolDefinition { id:number;group_id:number;stable_tool_name:string;display_name:string;description:string;tool_kind:string;read_only:boolean;method:'GET';path_template:string;parameter_mapping_json:Record<string,string>;response_mapping_json:Record<string,unknown>;safe_output_schema_json:Record<string,unknown>;input_schema_json:Record<string,any>;debug_input_schema_json:Record<string,any>;output_schema_json:Record<string,any>;model_visible_fields:string[];debug_visible_fields:string[];field_mapping_json:{input?:Record<string,AgentToolFieldMapping>;output?:Record<string,AgentToolFieldMapping>};imported_from:string|null;timeout_seconds:number;enabled:boolean;version:number;last_test_status:string|null;last_tested_at:string|null }
export interface AgentToolGroup { id:number;name:string;group_type:string;provider_source_id:number|null;enabled:boolean;active:boolean;version:number;runtime_mode:string;safety_class:string;allow_all:boolean;tool_overrides:Record<string,boolean>;tools:AgentToolDefinition[] }
export interface AgentToolDebugResult { success:boolean; status:string; error_code:string|null; latency_ms:number; input:Record<string, unknown>; output:Record<string, unknown>; source_version:number; source_hash:string }
export interface ProductCatalogSourceHealth { id:number; name:string; version:number; config_hash:string; last_test_status:string|null; last_test_error_code:string|null; last_tested_at:string|null }
export interface ProductCatalogHealth { status:'healthy'; source:ProductCatalogSourceHealth }
export interface ProductCatalogCategory { category_id:string; category_name:string; parent_id:string|null; path:string|null; level:number|null; child_count:number; direct_product_count:number; subtree_product_count:number; children:ProductCatalogCategory[] }
export interface ProductCatalogItem { product_id:string; title:string; display_name:string|null;brand:string|null; model:string|null; sku:string|null; model_or_sku:string|null; category_id:string|null; category_name:string|null; category_path:string|null;primary_category:string|null;secondary_category:string|null; availability_state:ProductAvailabilityState; stock_quantity?:number|null; unit?:string|null; wholesale_price_yuan?:string|null; specification:string|null; description:string|null; image_available:boolean; updated_at:string|null }
export interface ProductCatalogPage { items:ProductCatalogItem[]; total:number; limit:number; offset:number; has_more:boolean }
export interface ProductCatalogFilters { q?:string; category_re?:string; brand?:string; usercode?:string; fullname?:string; category_typeid?:string; include_children?:boolean; only_in_stock?:boolean; only_updated?:boolean; updated_after?:string; sort?:string; limit?:number; offset?:number }
export interface LegacyConfigSummary {
  legacy_global_settings_exists: boolean
  legacy_credential_exists: boolean
  legacy_credential_unowned: boolean
  current_user_has_settings: boolean
  already_claimed: boolean
  claimable: boolean
  enabled: boolean
  trigger_mode: 'manual' | 'incoming_draft'
  credential_version: number | null
}

export const getAgentSettings = () => get<AgentSettings>(ADMIN_SETTINGS_PREFIX)
export const updateAgentSettings = (payload: Partial<AgentSettings>) => put<AgentSettings>(ADMIN_SETTINGS_PREFIX, payload)
export const testAgentSettings = () => post<ApiResponse>(`${ADMIN_SETTINGS_PREFIX}/test`)
export const testProductIntelligenceSettings = () => post<ApiResponse>(`${ADMIN_SETTINGS_PREFIX}/product-intelligence/test`)
export const getProductSources = () => get<ProductSource[]>('/api/v1/admin/agent-product-sources')
export const createProductSource = (payload:ProductSourceInput) => post<ProductSource>('/api/v1/admin/agent-product-sources', payload)
export const updateProductSource = (id:number, payload:ProductSourceInput) => put<ProductSource>(`/api/v1/admin/agent-product-sources/${id}`, payload)
export const activateProductSource = (id:number) => post<ProductSource>(`/api/v1/admin/agent-product-sources/${id}/activate`)
export const enableProductSource = (id:number) => post<ProductSource>(`/api/v1/admin/agent-product-sources/${id}/enable`)
export const disableProductSource = (id:number) => post<ProductSource>(`/api/v1/admin/agent-product-sources/${id}/disable`)
export const deleteProductSource = (id:number) => import('@/utils/request').then(({del}) => del<void>(`/api/v1/admin/agent-product-sources/${id}`))
export const testProductSource = (id:number, capability:'connection'|'categories'|'search'|'detail'|'protected_price', probe: {query?:string;product_id?:string} = {}) => post<ProductSourceTestResult>(`/api/v1/admin/agent-product-sources/${id}/test`, { capability, ...probe })
export const getAgentToolGroups = () => get<AgentToolGroup[]>('/api/v1/admin/agent-tool-groups')
export const updateAgentToolPermission = (groupId:number, payload:{allow_all:boolean;tool_overrides:Record<string,boolean>}) => put<AgentToolGroup>(`/api/v1/admin/agent-tool-groups/${groupId}/permission`, payload)
export type AgentToolDefinitionUpdate = Pick<AgentToolDefinition,'display_name'|'description'|'read_only'|'method'|'path_template'|'parameter_mapping_json'|'response_mapping_json'|'timeout_seconds'|'enabled'>
export const updateAgentToolDefinition = (groupId:number, toolId:number, payload:AgentToolDefinitionUpdate) => put<AgentToolDefinition>(`/api/v1/admin/agent-tool-groups/${groupId}/tools/${toolId}`, payload)
export const updateAgentToolFields = (groupId:number, toolId:number, payload:Pick<AgentToolDefinition,'input_schema_json'|'output_schema_json'|'field_mapping_json'>) => put<AgentToolDefinition>(`/api/v1/admin/agent-tool-groups/${groupId}/tools/${toolId}/fields`, payload)
export const debugAgentTool = (groupId:number, toolId:number, argumentsJson:Record<string, unknown>) => post<AgentToolDebugResult>(`/api/v1/admin/agent-tool-groups/${groupId}/tools/${toolId}/debug`, { arguments: argumentsJson })
export const previewOpenAPI = (document:Record<string,unknown>) => post<{operations:Array<{operation_id:string;display_name:string;description:string;method:string;path_template:string;input_schema_json:Record<string,any>;output_schema_json:Record<string,any>}>}>('/api/v1/admin/agent-product-sources/openapi/preview', document)
export const importOpenAPI = (payload:{name:string;base_url:string;mode:'new'|'append';source_id?:number|null;selected_operation_ids:string[];capability_operation_ids:{categories:string;search:string;detail:string};document:Record<string,unknown>}) => post<ProductSource>('/api/v1/admin/agent-product-sources/openapi/import', payload)
const PRODUCT_CATALOG_PREFIX = '/api/v1/admin/agent-product-sources/catalog'
const catalogQuery = (filters:ProductCatalogFilters) => new URLSearchParams(Object.entries(filters).filter(([,value]) => value !== undefined && value !== null && value !== '').map(([key,value]) => [key, String(value)])).toString()
export const getProductCatalogHealth = () => get<ProductCatalogHealth>(`${PRODUCT_CATALOG_PREFIX}/health`)
export const getProductCatalogCategories = () => get<{items:ProductCatalogCategory[]}>(`${PRODUCT_CATALOG_PREFIX}/categories`)
export const getProductCatalogProducts = (filters:ProductCatalogFilters) => get<ProductCatalogPage>(`${PRODUCT_CATALOG_PREFIX}/products?${catalogQuery(filters)}`)
export const getProductCatalogProduct = (productId:string) => get<ProductCatalogItem>(`${PRODUCT_CATALOG_PREFIX}/products/${encodeURIComponent(productId)}`)
export type ProtectedCostField = 'recprice'|'costprice'|'dprecprice'|'preprice'
export interface PricingPolicy { id:number; platform_user_id:number; enabled:boolean; currency:'CNY';pricing_basis_mode:'legacy_gross_margin_v1'|'cost_markup_v1';selected_cost_fields_json:ProtectedCostField[];cost_aggregation_rule:'max_positive';cost_mapping_name:'cost_price'|'protected_cost_candidates_v1'|null;minimum_profit_rate_bps:number|null;target_profit_rate_min_bps:number|null;target_profit_rate_max_bps:number|null;shipping_cost_fen:number|null;shipping_included:boolean;min_absolute_profit_fen:number;initial_target_margin_bps:number;counter_target_margin_bps:number;final_target_margin_bps:number;initial_markup_bps:number|null;counter_markup_bps:number|null;final_markup_bps:number|null;max_auto_negotiation_rounds:number;below_floor_action:'reject'|'manual_review';invalid_price_action:'manual_review';shipping_policy:'unconfirmed'|'free_shipping'|'buyer_paid'|'seller_paid';shipping_bearer:'unconfirmed'|'buyer'|'seller';fixed_shipping_fen:number|null;dispatch_policy:'unconfirmed'|'same_day'|'within_24h'|'within_48h'|'within_72h';after_sales_policy:'manual_confirmation'|'standard_support'|'seven_day_support'|'warranty_support';return_policy:'manual_confirmation'|'seven_day_no_reason'|'quality_issue_only'|'not_supported';quote_ttl_seconds:number;price_freshness_seconds:number;max_quantity:number;version:number;created_at:string;updated_at:string }
export type PricingPolicyInput = Omit<PricingPolicy, 'id'|'platform_user_id'|'version'|'created_at'|'updated_at'>
export const getPricingPolicy = () => get<PricingPolicy | null>('/api/v1/admin/agent-pricing/policy')
export const updatePricingPolicy = (payload:PricingPolicyInput) => put<PricingPolicy>('/api/v1/admin/agent-pricing/policy', payload)
export interface SafetyDetectionContract { layer:string;checker_types:string[];input_sources:string[];match_method:string }
export interface SafetyPolicyRule { code:string;name:string;description:string;example:string;scope:string;severity:'error'|'warning';hard_rule:boolean;enabled:boolean;value?:number;min_value?:number;max_value?:number;required_model_instruction?:string;model_instruction_template?:string;effective_model_instruction?:string;rule_group:'content_detection'|'runtime_guardrail';detection_contract:SafetyDetectionContract;parameter_constraints:Record<string,{min:number;max:number}>;editable_fields:string[];system_required_keywords:string[];owner_keywords:string[];effective_keywords:string[] }
export interface SafetyPolicy { platform_user_id:number;version:number;registry_version:string;policy_hash:string;rules:SafetyPolicyRule[] }
export const getSafetyPolicy = () => get<SafetyPolicy>('/api/v1/admin/agent-settings/safety-policy')
export type SafetyPolicyOverride = {rule_code:string;enabled?:boolean;severity?:'error'|'warning';value?:number;min_value?:number;max_value?:number;owner_keywords?:string[]}
export const updateSafetyPolicy = (expectedVersion:number, overrides:SafetyPolicyOverride[]) => put<SafetyPolicy>('/api/v1/admin/agent-settings/safety-policy', { expected_version:expectedVersion, overrides })
export interface SafetyCheckResult {status:'PASS'|'WARN'|'FAIL'|'SKIPPED';rule_code:string;checker_id:string;checker_type:string;checker_path:string;error_code:string|null;blocking:boolean;safe_reason:string;check_object:string|null;expected_summary:string|null;actual_summary:string|null;safe_failure_fragments:string[];missing_fragments:string[];correction_directive:string|null;evidence_visibility:'public_exact'|'redacted'|'count'|'derived'}
export interface SafetyPolicySimulation {status:'PASS'|'WARN'|'FAIL';normalized_answer:string;source_run_id:number|null;checks:SafetyCheckResult[];correction_prompt:string|null}
export const simulateSafetyPolicy = (payload:{buyer_message:string;candidate_answer:string;confirmed_user_messages?:string[];source_run_id?:number}) => post<SafetyPolicySimulation>('/api/v1/admin/agent-settings/safety-policy/simulate',payload)
export interface SafetyRuleObservationStats { total_count:number;success_count:number;failed_count:number;warning_count:number;success_rate:number|null;evaluated_count:number;pass_count:number;violation_count:number;skipped_count:number;pass_rate:number|null }
export interface SafetyRuleObservationItem { event_id:number;run_id:number;run_source:string;debug_session_id:string|null;model:string;safety_policy_version:number|null;attempt:number|null;status:'PASS'|'WARN'|'FAIL'|'SKIPPED';consultation:string|null;candidate_answer:string|null;failure_fragment:string|null;check_object:string|null;failure_reason:string|null;validation_code:string|null;error_code:string|null;created_at:string }
export interface SafetyRuleObservability { rule_code:string;stats:SafetyRuleObservationStats;page:number;page_size:number;total:number;items:SafetyRuleObservationItem[] }
export interface SafetyPolicyObservability { rules:Array<{rule_code:string;stats:SafetyRuleObservationStats}> }
export const getSafetyPolicyObservability = () => get<SafetyPolicyObservability>('/api/v1/admin/agent-settings/safety-policy/observability')
export const getSafetyRuleObservability = (ruleCode:string, filters:{page?:number;page_size?:number;status?:'FAIL'|'WARN'|'PASS'|'ALL'}={}) => {
  const query = new URLSearchParams(Object.entries(filters).filter(([,value])=>value!==undefined).map(([key,value])=>[key,String(value)])).toString()
  return get<SafetyRuleObservability>(`/api/v1/admin/agent-settings/safety-policy/rules/${encodeURIComponent(ruleCode)}/observability?${query}`)
}
export const getAgentMetrics = (range: MetricsRange) => get<AgentMetrics>(`${OBSERVABILITY_PREFIX}/metrics?range=${range}`)
export const getAgentFailures = () => get<AgentProviderFailure[]>(`${OBSERVABILITY_PREFIX}/failures`)
export const getAgentCredentials = () => get<AgentCredential[]>(`${ADMIN_SETTINGS_PREFIX}/credentials`)
export const getAgentCredential = (id:number) => get<AgentCredentialDetail>(`${ADMIN_SETTINGS_PREFIX}/credentials/${id}`)
export const createAgentCredential = (payload:{name:string;api_key:string;enabled:boolean}) => post<AgentCredential>(`${ADMIN_SETTINGS_PREFIX}/credentials`,payload)
export const updateAgentCredential = (id:number,payload:Partial<{name:string;api_key:string;enabled:boolean}>) => put<AgentCredential>(`${ADMIN_SETTINGS_PREFIX}/credentials/${id}`,payload)
export const deleteAgentCredential = (id:number) => import('@/utils/request').then(({del})=>del<void>(`${ADMIN_SETTINGS_PREFIX}/credentials/${id}`))
export const activateAgentCredential = (id:number) => post<AgentCredential>(`${ADMIN_SETTINGS_PREFIX}/credentials/${id}/activate`)
export const testAgentCredential = (id:number) => post<ApiResponse>(`${ADMIN_SETTINGS_PREFIX}/credentials/${id}/test`)
export const getAgentRuns = (filters: {page?:number;page_size?:number;status?:string;source?:string;start_time?:string;end_time?:string;q?:string} = {}) => {
  const query = new URLSearchParams(Object.entries({page:1,page_size:20,...filters}).filter(([,value]) => value !== undefined && value !== '') as Array<[string,string]>).toString()
  return get<AgentLogPage<AgentRunLog>>(`${OBSERVABILITY_PREFIX}/runs?${query}`)
}
const logQuery = (filters:Record<string,string|number|undefined>) => new URLSearchParams(Object.entries({page:1,page_size:20,...filters}).filter(([,value]) => value !== undefined && String(value).length > 0).map(([key,value]) => [key,String(value)])).toString()
export const getAgentProviderCalls = (filters:Record<string,string|number|undefined>={}) => get<AgentLogPage<AgentProviderCallLog>>(`${OBSERVABILITY_PREFIX}/provider-calls?${logQuery(filters)}`)
export const getAgentToolCalls = (filters:Record<string,string|number|undefined>={}) => get<AgentLogPage<AgentToolCallLog>>(`${OBSERVABILITY_PREFIX}/tool-calls?${logQuery(filters)}`)
export const getAgentPromptPreview = () => get<PromptComposition>(`${ADMIN_SETTINGS_PREFIX}/prompt-preview`)
export const getBusinessPromptTemplate = () => get<{template:string;template_version:string}>(`${ADMIN_SETTINGS_PREFIX}/business-prompt-template`)
export const getLegacyConfigSummary = () => get<LegacyConfigSummary>(`${ADMIN_SETTINGS_PREFIX}/legacy-config`)
export const claimLegacyConfig = () => post<{ settings_id:number; settings_version:number; credential_id:number; enabled:boolean; trigger_mode:string }>(`${ADMIN_SETTINGS_PREFIX}/legacy-config/claim`, { confirm: true })
export const runAgentDebug = (payload:{ session_id?:string; message:string; item_id?:string; source_conversation_id?:number; request_id:string;client_submitted_at?:string }) => post<DebugRunResult>('/api/v1/admin/agent-debug/run', { client_submitted_at:new Date().toISOString(), ...payload })
export const getAgentDebugSession = (sessionId:string, page = 1, pageSize = 30) => get<DebugSession>(`/api/v1/admin/agent-debug/sessions/${encodeURIComponent(sessionId)}?page=${page}&page_size=${pageSize}`)
export const deleteAgentDebugSession = (sessionId:string) => import('@/utils/request').then(({ del }) => del<void>(`/api/v1/admin/agent-debug/sessions/${encodeURIComponent(sessionId)}`))
export const cleanupOrphanedAgentDebugTraces = () => import('@/utils/request').then(({ del }) => del<{ runs:number; events:number; provider_calls:number; tool_calls:number }>('/api/v1/admin/agent-debug/orphaned-traces'))
export const listAgentDebugSessions = (params:{page?:number;page_size?:number;query?:string;status?:string;archived?:boolean}={}) => get<DebugSessionList>(`/api/v1/admin/agent-debug/sessions?${new URLSearchParams(Object.entries(params).filter(([,v]) => v != null && v !== '').map(([k,v]) => [k,String(v)]))}`)
export const getAgentDebugRuns = (sessionId:string, params:{page?:number;page_size?:number;status?:string}={}) => get<DebugRunHistoryPage>(`/api/v1/admin/agent-debug/sessions/${encodeURIComponent(sessionId)}/runs?${new URLSearchParams(Object.entries(params).filter(([,v]) => v != null && v !== '').map(([k,v]) => [k,String(v)]))}`)
export const getAgentDebugTrace = (runId:number) => get<DebugHistoricalTrace>(`/api/v1/admin/agent-debug/runs/${runId}/trace`)
export const searchAgentDebugItems = (query = '', limit = 20) => get<{items:DebugLinkedItem[]}>(`/api/v1/admin/agent-debug/items?${new URLSearchParams({query,limit:String(limit)})}`)
export const searchAgentDebugSourceConversations = (query = '', limit = 30) => get<{items:DebugSourceConversation[]}>(`/api/v1/admin/agent-debug/source-conversations?${new URLSearchParams({query,limit:String(limit)})}`)
export const updateAgentDebugSessionLinkedItem = (sessionId:string, itemId:string|null) => put<{session_id:string;item_id:string|null;linked_item:DebugLinkedItem|null}>(`/api/v1/admin/agent-debug/sessions/${encodeURIComponent(sessionId)}/linked-item`, { item_id:itemId })
export const renameAgentDebugSession = (sessionId:string, title:string) => put<{session_id:string;title:string;archived:boolean}>(`/api/v1/admin/agent-debug/sessions/${encodeURIComponent(sessionId)}/name`, { title })
export const archiveAgentDebugSession = (sessionId:string) => post<{session_id:string;archived:boolean}>(`/api/v1/admin/agent-debug/sessions/${encodeURIComponent(sessionId)}/archive`, {})
export const rerunAgentDebugRun = (runId:number, requestId:string) => post<DebugRunResult & {source_run_id:number}>(`/api/v1/admin/agent-debug/runs/${runId}/rerun`, { request_id: requestId, client_submitted_at:new Date().toISOString() })
export const initializeAgentDebugFixture = (namespace:string) => post<DebugFixtureStatus>('/api/v1/admin/agent-debug/fixture/initialize', { namespace })
export const getAgentDebugFixture = (namespace:string) => get<DebugFixtureStatus>(`/api/v1/admin/agent-debug/fixture/${encodeURIComponent(namespace)}`)
export const setAgentDebugFixtureMode = (namespace:string, mode:DebugFixtureMode) => post<{namespace:string;mode:DebugFixtureMode}>(`/api/v1/admin/agent-debug/fixture/${encodeURIComponent(namespace)}/mode`, { mode })
export const cleanupAgentDebugFixture = (namespace:string) => post<{namespace:string;already_clean:boolean;removed:{sources:number;fixtures:number}}>(`/api/v1/admin/agent-debug/fixture/${encodeURIComponent(namespace)}/cleanup`, {})

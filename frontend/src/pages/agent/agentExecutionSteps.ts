import type { DebugTraceEvent } from '@/api/agent'

const kindTitles: Record<string, string> = { context_build: '上下文封装', context_built: '上下文封装', tool_call: '工具调用', output_validation: '回复安全校验', run_completed: '最终回答就绪', run_failed: '最终回答就绪' }
const eventTitles: Record<string, string> = {
  request_received: '收到咨询请求', environment_loaded: '运行环境加载', user_scope_resolved: '运行环境加载', configuration_resolved: '运行环境加载', context_built: '上下文封装', context_packaged:'上下文封装',
  provider_decision_started: '模型调用', provider_decision_completed: '模型调用', provider_decision_failed: '模型调用',
  provider_final_started: '模型调用', provider_final_completed: '模型调用', provider_final_failed: '模型调用',
  tool_started: '工具调用', tool_completed: '工具调用', tool_failed: '工具调用', tool_group_started:'工具调用',tool_group_completed:'工具调用',tool_group_failed:'工具调用',
  validation_completed: '回复安全校验', output_validation_started: '回复安全校验', output_validation_completed: '回复安全校验', output_validation_failed: '回复安全校验',
  final_answer_ready: '最终回答就绪', run_failed: '运行失败',
}

export function executionStepTitle(step: Pick<DebugTraceEvent, 'kind' | 'type' | 'phase' | 'title' | 'detail'>) {
  const eventType = step.detail?.event_type
  if ((step.kind || step.type) === 'provider_call') return '模型调用'
  if ((step.kind || step.type) === 'output_validation' && (step.phase === 'output_revalidation' || Number(step.detail?.attempt || 1) > 1)) return '回复安全复验'
  if ((step.kind || step.type) === 'tool_call') return '工具调用'
  if (eventType && eventTitles[eventType]) return eventTitles[eventType]
  return step.title || kindTitles[step.kind || step.type || ''] || '未知执行步骤'
}

export function executionStepDuration(step: Pick<DebugTraceEvent, 'duration_ms' | 'latency_ms'>) {
  const duration = step.duration_ms ?? step.latency_ms
  if (duration == null) return '—'
  return duration >= 1000 ? `${(duration / 1000).toFixed(duration >= 10000 ? 1 : 2)}s` : `${duration}ms`
}

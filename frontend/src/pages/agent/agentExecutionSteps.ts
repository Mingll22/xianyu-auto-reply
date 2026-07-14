import type { DebugTraceEvent } from '@/api/agent'

const providerTitles: Record<string, string> = { decision: '模型决策', final_generation: '最终回答生成', output_correction: '回答修正生成', retry: '模型重试', health_check: '模型健康检查', legacy_call: '历史模型调用' }
const kindTitles: Record<string, string> = { context_build: '运行环境已加载', context_built: '运行环境已加载', tool_call: '商品工具执行', output_validation: '回复安全校验', run_completed: '运行完成', run_failed: '运行失败' }
const eventTitles: Record<string, string> = {
  request_received: '收到咨询请求', environment_loaded: '运行环境已加载', user_scope_resolved: '运行环境已加载', configuration_resolved: '运行环境已加载', context_built: '运行环境已加载',
  provider_decision_started: '模型决策', provider_decision_completed: '模型决策', provider_decision_failed: '模型决策',
  provider_final_started: '最终回答生成', provider_final_completed: '最终回答生成', provider_final_failed: '最终回答生成',
  tool_started: '商品工具执行', tool_completed: '商品工具执行', tool_failed: '商品工具执行',
  validation_completed: '回复安全校验', output_validation_started: '回复安全校验', output_validation_completed: '回复安全校验', output_validation_failed: '回复安全校验',
  final_answer_ready: '最终回答就绪', run_failed: '运行失败',
}

export function executionStepTitle(step: Pick<DebugTraceEvent, 'kind' | 'type' | 'phase' | 'title' | 'detail'>) {
  const eventType = step.detail?.event_type
  if ((step.kind || step.type) === 'provider_call') {
    if (step.title && ['工具结果评估', '模型决策重试'].includes(step.title)) return step.title
    return providerTitles[step.phase || ''] || '历史模型调用'
  }
  if ((step.kind || step.type) === 'output_validation' && (step.phase === 'output_revalidation' || Number(step.detail?.attempt || 1) > 1)) return '回复安全复验'
  if ((step.kind || step.type) === 'tool_call' && step.title && ['商品分类查询', '商品搜索', '商品详情查询'].includes(step.title)) return step.title
  if (eventType && eventTitles[eventType]) return eventTitles[eventType]
  return step.title || kindTitles[step.kind || step.type || ''] || '未知执行步骤'
}

export function executionStepDuration(step: Pick<DebugTraceEvent, 'duration_ms' | 'latency_ms'>) {
  const duration = step.duration_ms ?? step.latency_ms
  if (duration == null) return '—'
  return duration >= 1000 ? `${(duration / 1000).toFixed(duration >= 10000 ? 1 : 2)}s` : `${duration}ms`
}

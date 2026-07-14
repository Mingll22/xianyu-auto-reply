import type { DebugTraceEvent } from '@/api/agent'

const providerTitles: Record<string, string> = { decision: '模型决策', final_generation: '最终回答生成', output_correction: '回答纠正', retry: '模型重试', health_check: '模型健康检查', legacy_call: '历史模型调用' }
const kindTitles: Record<string, string> = { context_build: '会话上下文构建', context_built: '会话上下文构建', tool_call: '商品工具执行', output_validation: '回复安全校验', run_completed: '运行完成', run_failed: '运行失败' }
const eventTitles: Record<string, string> = {
  request_received: '收到调试请求', user_scope_resolved: '用户作用域已确认', configuration_resolved: '运行配置已解析', context_built: '会话上下文已构建',
  provider_decision_started: '模型决策', provider_decision_completed: '模型决策', provider_decision_failed: '模型决策',
  provider_final_started: '最终回答生成', provider_final_completed: '最终回答生成', provider_final_failed: '最终回答生成',
  tool_started: '商品工具执行', tool_completed: '商品工具执行', tool_failed: '商品工具执行',
  validation_completed: '回复安全校验', output_validation_started: '回复安全校验', output_validation_completed: '回复安全校验', output_validation_failed: '回复安全校验',
  final_answer_ready: '最终回答', run_failed: '运行失败',
}

export function executionStepTitle(step: Pick<DebugTraceEvent, 'kind' | 'type' | 'phase' | 'title' | 'detail'>) {
  const eventType = step.detail?.event_type
  if (eventType && eventTitles[eventType]) return eventTitles[eventType]
  if ((step.kind || step.type) === 'provider_call') return providerTitles[step.phase || ''] || '历史模型调用'
  return kindTitles[step.kind || step.type || ''] || step.title || '未知执行步骤'
}

export function executionStepDuration(step: Pick<DebugTraceEvent, 'duration_ms' | 'latency_ms'>) {
  const duration = step.duration_ms ?? step.latency_ms
  return duration == null ? '未记录' : `${duration} ms`
}

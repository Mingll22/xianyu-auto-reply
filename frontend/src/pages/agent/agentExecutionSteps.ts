import type { DebugTraceEvent } from '@/api/agent'

const providerTitles: Record<string, string> = { decision: 'Provider 决策', final_generation: 'Provider 最终生成', output_correction: 'Provider 输出纠正', retry: 'Provider 重试', health_check: 'Provider 健康检查', legacy_call: '历史 Provider 调用' }
const kindTitles: Record<string, string> = { context_build: '会话上下文构建', context_built: '会话上下文构建', tool_call: '商品工具执行', output_validation: '输出安全校验', run_completed: 'Run 完成', run_failed: 'Run 失败' }

export function executionStepTitle(step: Pick<DebugTraceEvent, 'kind' | 'type' | 'phase' | 'title'>) {
  if ((step.kind || step.type) === 'provider_call') return providerTitles[step.phase || ''] || '历史 Provider 调用'
  return kindTitles[step.kind || step.type || ''] || step.title || '未知执行步骤'
}

export function executionStepDuration(step: Pick<DebugTraceEvent, 'duration_ms' | 'latency_ms'>) {
  const duration = step.duration_ms ?? step.latency_ms
  return duration == null ? '未记录' : `${duration} ms`
}

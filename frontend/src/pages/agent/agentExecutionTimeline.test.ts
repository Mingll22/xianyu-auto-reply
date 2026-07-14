import { describe, expect, it } from 'vitest'
import type { DebugTraceEvent } from '@/api/agent'
import { filterExecutionSteps, groupExecutionSteps, mergeExecutionSteps } from './agentExecutionTimeline'

const events: DebugTraceEvent[] = [
  { sequence: 1, kind: 'provider_call', phase: 'decision', status: 'running', title: '模型决策开始', summary: '开始', detail: { event_type: 'provider_decision_started', attempt: 1 } },
  { sequence: 2, kind: 'provider_call', phase: 'decision', status: 'success', title: '模型决策完成', summary: '完成', detail: { event_type: 'provider_decision_completed', attempt: 1, correlation_id: 'AR-1' } },
  { sequence: 3, kind: 'tool_call', status: 'failed', title: '商品查询失败', summary: '超时', error_code: 'source_timeout', detail: { event_type: 'tool_failed', tool_name: 'product.search_products' } },
  { sequence: 4, kind: 'run_result', status: 'failed', title: '运行失败', summary: '结束', detail: { event_type: 'run_failed' } },
]

describe('commercial execution timeline', () => {
  it('pairs started/completed events while preserving real sequences', () => {
    const merged = mergeExecutionSteps(events)
    expect(merged).toHaveLength(3)
    expect(merged[0].sequence).toBe(1)
    expect((merged[0].detail as { related_sequences?: number[] }).related_sequences).toEqual([1, 2])
  })

  it('filters by category and searches safe technical identifiers', () => {
    expect(filterExecutionSteps(events, 'tool', '')).toHaveLength(1)
    expect(filterExecutionSteps(events, 'all', 'source_timeout')).toHaveLength(1)
    expect(filterExecutionSteps(events, 'all', 'AR-1')).toHaveLength(1)
  })

  it('attaches failures to their business group without a failure-root group', () => {
    const grouped = groupExecutionSteps(mergeExecutionSteps(events))
    expect(grouped.get('execution')?.map(step => step.sequence)).toEqual([1, 3])
    expect(grouped.get('final')?.map(step => step.sequence)).toEqual([4])
  })

  it('filters a 300-event persisted trace without dropping safe identifiers', () => {
    const largeTrace: DebugTraceEvent[] = Array.from({ length: 300 }, (_, index) => ({
      sequence: index + 1,
      kind: index % 3 === 0 ? 'tool_call' : 'context_build',
      status: 'success',
      title: `步骤 ${index + 1}`,
      summary: '已记录安全摘要。',
      detail: index % 3 === 0
        ? { event_type: 'tool_completed', tool_name: 'product.search_products', correlation_id: `AR-${index + 1}` }
        : { event_type: 'context_built', correlation_id: `AR-${index + 1}` },
    }))
    expect(filterExecutionSteps(largeTrace, 'all', '')).toHaveLength(300)
    expect(filterExecutionSteps(largeTrace, 'tool', '')).toHaveLength(100)
    expect(filterExecutionSteps(largeTrace, 'all', 'AR-300')).toHaveLength(1)
  })
})

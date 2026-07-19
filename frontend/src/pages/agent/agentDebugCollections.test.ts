import { describe, expect, it } from 'vitest'
import type { DebugTraceEvent } from '@/api/agent'
import {
  appendUniquePage,
  collapseSupersededRunMessages,
  mergeLatestPage,
  visibleSegment,
} from './agentDebugCollections'
import { filterExecutionSteps, groupExecutionSteps } from './agentExecutionTimeline'

describe('Agent Debug large dataset collections', () => {
  it('paginates and deduplicates 50 Sessions', () => {
    const sessions = Array.from({ length: 50 }, (_, index) => ({ session_id: `perf-session-${index + 1}`, title: `性能会话 ${index + 1}` }))
    const firstPage = sessions.slice(0, 30)
    const combined = appendUniquePage(firstPage, sessions.slice(30), item => item.session_id)
    expect(combined).toHaveLength(50)
    expect(combined.filter(item => item.title.includes('性能会话 5'))).toHaveLength(2)
    expect(appendUniquePage(combined, sessions.slice(30), item => item.session_id)).toHaveLength(50)
  })

  it('keeps page-two selection while refreshing the latest page of 100 Runs', () => {
    const runs = Array.from({ length: 100 }, (_, index) => ({ run_id: index + 1, status: index % 4 === 0 ? 'failed' : 'generated' }))
    const loaded = appendUniquePage(runs.slice(0, 50), runs.slice(50), item => item.run_id)
    const refreshed = mergeLatestPage(loaded, runs.slice(0, 50).map(item => ({ ...item, status: 'generated' })), item => item.run_id)
    expect(refreshed).toHaveLength(100)
    expect(refreshed.some(item => item.run_id === 88)).toBe(true)
    expect(refreshed.filter(item => item.status === 'failed')).toHaveLength(12)
  })

  it('filters, groups and incrementally renders 300 safe Events', () => {
    const events: DebugTraceEvent[] = Array.from({ length: 300 }, (_, index) => ({
      id: `perf-event-${index + 1}`,
      sequence: index + 1,
      kind: index % 3 === 0 ? 'provider_call' : index % 3 === 1 ? 'tool_call' : 'output_validation',
      phase: index % 3 === 0 ? 'decision' : undefined,
      status: index === 299 ? 'failed' : 'success',
      title: `安全事件 ${index + 1}`,
      summary: '仅包含脱敏摘要',
      error_code: index === 299 ? 'provider_timeout' : undefined,
      detail: index % 3 === 1 ? { tool_name: 'product.search_products' } : {},
    }))
    expect(visibleSegment(events, 120)).toHaveLength(120)
    expect(visibleSegment(events, 240)).toHaveLength(240)
    expect(visibleSegment(events, 360)).toHaveLength(300)
    expect(filterExecutionSteps(events, 'tool', 'product.search')).toHaveLength(100)
    expect(filterExecutionSteps(events, 'failed', 'provider_timeout')).toHaveLength(1)
    expect(Array.from(groupExecutionSteps(events).values()).flat()).toHaveLength(300)
  })

  it('replaces a failed Run message with its latest rerun in the conversation projection', () => {
    const messages = [
      { id: 1, role: 'user', content: '同一个问题', agent_run_id: 429 },
      { id: 2, role: 'user', content: '同一个问题', agent_run_id: 430 },
      { id: 3, role: 'assistant', content: '重新运行后的回答', agent_run_id: 430 },
      { id: 4, role: 'system', content: '独立消息', agent_run_id: null },
    ]
    const projected = collapseSupersededRunMessages(messages, [
      { run_id: 430, source_run_id: 429 },
      { run_id: 429, source_run_id: null },
    ])

    expect(projected.map(message => message.id)).toEqual([2, 3, 4])
  })

  it('keeps only the latest attempt across a rerun chain', () => {
    const messages = [
      { id: 1, agent_run_id: 429 },
      { id: 2, agent_run_id: 430 },
      { id: 3, agent_run_id: 431 },
    ]
    const projected = collapseSupersededRunMessages(messages, [
      { run_id: 431, source_run_id: 430 },
      { run_id: 430, source_run_id: 429 },
      { run_id: 429, source_run_id: null },
    ])

    expect(projected.map(message => message.id)).toEqual([3])
  })

  it('does not hide a source message until the rerun message has loaded', () => {
    const messages = [{ id: 1, agent_run_id: 429 }]
    const projected = collapseSupersededRunMessages(messages, [
      { run_id: 430, source_run_id: 429 },
      { run_id: 429, source_run_id: null },
    ])

    expect(projected.map(message => message.id)).toEqual([1])
  })

  it('preserves unrelated repeated questions', () => {
    const messages = [
      { id: 1, content: '同一个问题', agent_run_id: 429 },
      { id: 2, content: '同一个问题', agent_run_id: 500 },
    ]
    const projected = collapseSupersededRunMessages(messages, [
      { run_id: 500, source_run_id: null },
      { run_id: 429, source_run_id: null },
    ])

    expect(projected.map(message => message.id)).toEqual([1, 2])
  })
})

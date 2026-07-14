import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { DebugTraceEvent } from '@/api/agent'
import { AgentExecutionStepDrawer } from './AgentExecutionStepDrawer'
import { AgentExecutionStepTimeline } from './AgentExecutionStepTimeline'
import { AgentPageHeader, AgentPageShell } from './AgentPageLayout'
import { presentAgentError } from './agentErrorPresentation'

describe('Agent debug workspace contracts', () => {
  it('uses a full-width shared shell for ordinary and workspace pages', () => {
    const ordinary = renderToStaticMarkup(<AgentPageShell><div>content</div></AgentPageShell>)
    const workspace = renderToStaticMarkup(<AgentPageShell workspace><div>content</div></AgentPageShell>)

    expect(ordinary).toContain('max-w-none')
    expect(ordinary).not.toContain('max-w-[1440px]')
    expect(workspace).toContain('min-w-0')
    expect(workspace).toContain('h-[calc(100vh-150px)]')
  })

  it('uses Agent management breadcrumbs and the canonical page title', () => {
    const markup = renderToStaticMarkup(<AgentPageHeader eyebrow="Agent 管理" title="Agent 调试" description="隔离调试"/>)
    expect(markup).toContain('aria-label="面包屑"')
    expect(markup).toContain('Agent 管理')
    expect(markup).toContain('aria-current="page"')
    expect(markup).toContain('Agent 调试')
  })

  it('distinguishes running, success and failed persisted events', () => {
    const steps: DebugTraceEvent[] = [
      { id: 'zero', sequence: 0, kind: 'context_build', status: 'success', title: 'scope', summary: '已记录安全摘要。', detail: { event_type: 'user_scope_resolved' } },
      { id: 'one', sequence: 1, kind: 'provider_call', phase: 'decision', status: 'running', title: 'start', summary: '正在执行。', detail: { attempt: 1, event_type: 'provider_decision_started' } },
      { id: 'two', sequence: 2, kind: 'tool_call', status: 'success', title: 'tool', summary: '已记录安全摘要。', detail: { tool_name: 'product.search_products' } },
      { id: 'three', sequence: 3, kind: 'provider_call', phase: 'final_generation', status: 'failed', title: 'failed', summary: '模型请求超时', error_code: 'provider_timeout', retryable: true, detail: { attempt: 2, correlation_id: 'AR-0000002A' } },
    ]
    const markup = renderToStaticMarkup(<AgentExecutionStepTimeline steps={steps} onSelect={() => undefined}/>)

    expect(markup).toContain('进行中')
    expect(markup).toContain('已完成')
    expect(markup).toContain('失败')
    expect(markup).toContain('用户作用域已确认')
    expect(markup).toContain('模型决策')
    expect(markup).not.toContain('Provider 决策')
    expect(markup).toContain('第 2 次尝试')
    expect(markup).toContain('provider_timeout')
  })

  it('shows phase, attempt, remediation and correlation without secret fields', () => {
    const step: DebugTraceEvent = {
      sequence: 3, kind: 'provider_call', phase: 'decision', status: 'failed', title: '模型决策请求超时',
      summary: 'Provider 未在限定时间内完成响应。', error_code: 'provider_timeout', retryable: true,
      detail: { attempt: 1, correlation_id: 'AR-0000002A', error: presentAgentError('provider_timeout') },
    }
    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('失败阶段')
    expect(markup).toContain('Attempt')
    expect(markup).toContain('Correlation ID')
    expect(markup).toContain('AR-0000002A')
    expect(markup).toContain('检查网络、模型服务状态或稍后重试')
    expect(markup).not.toContain('reasoning_content')
    expect(markup).not.toContain('Authorization')
  })

  it('presents provider and product failures with backend-owned retryability', () => {
    expect(presentAgentError('provider_timeout')?.retryable).toBe(true)
    expect(presentAgentError('provider_schema_incompatible')?.retryable).toBe(false)
    expect(presentAgentError('source_timeout')?.stage).toBe('tool_execution')
    expect(presentAgentError('source_schema_invalid')?.action).toContain('响应映射')
  })
})

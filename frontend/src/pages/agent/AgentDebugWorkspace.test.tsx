import { readFileSync } from 'node:fs'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { DebugTraceEvent } from '@/api/agent'
import { AgentExecutionStepDrawer } from './AgentExecutionStepDrawer'
import { AgentExecutionStepTimeline, executionStepVisual } from './AgentExecutionStepTimeline'
import { AgentPageHeader, AgentPageShell } from './AgentPageLayout'
import { presentAgentError } from './agentErrorPresentation'
import { blockedCandidateFromTrace } from './AgentDebugPage'

describe('Agent debug workspace contracts', () => {
  it('keeps the three-column workspace inside one constrained grid row', () => {
    const styles = readFileSync(new URL('./agentDesignTokens.css', import.meta.url), 'utf8')

    expect(styles).toMatch(
      /\.agent-workspace-grid\s*\{[^}]*grid-template-rows:\s*minmax\(0,\s*1fr\)/s,
    )
  })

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

  it('uses consistent type icons and required semantic colours', () => {
    const steps: DebugTraceEvent[] = [
      { id: 'zero', sequence: 0, kind: 'context_build', status: 'success', title: 'scope', summary: '已记录安全摘要。', detail: { event_type: 'user_scope_resolved' } },
      { id: 'one', sequence: 1, kind: 'provider_call', phase: 'decision', status: 'running', title: 'start', summary: '正在执行。', detail: { attempt: 1, event_type: 'provider_decision_started' } },
      { id: 'two', sequence: 2, kind: 'tool_call', status: 'success', title: 'tool', summary: '已记录安全摘要。', detail: { tool_name: 'product.search_products' } },
      { id: 'two-validation', sequence: 2.5, kind: 'tool_validation', status: 'failed', title: 'tool validation', summary: '搜索词缺少买家依据。', detail: { event_type: 'tool_argument_validation_failed' } },
      { id: 'three', sequence: 3, kind: 'provider_call', phase: 'final_generation', status: 'failed', title: 'failed', summary: '模型请求超时', error_code: 'provider_timeout', retryable: true, detail: { attempt: 2, correlation_id: 'AR-0000002A' } },
      { id: 'four', sequence: 4, kind: 'output_validation', status: 'success', title: 'validation', summary: '逐条安全规则通过。', detail: { event_type: 'output_validation_completed' } },
      { id: 'five', sequence: 5, kind: 'run_result', status: 'success', title: 'final', summary: '回答就绪。', detail: { event_type: 'final_answer_ready' } },
    ]
    const markup = renderToStaticMarkup(<AgentExecutionStepTimeline steps={steps} onSelect={() => undefined}/>)

    expect(markup).toContain('border-slate-300')
    expect(markup).toContain('border-emerald-200')
    expect(markup).toContain('border-rose-200')
    expect(markup).not.toContain('进行中')
    expect(markup).not.toContain('已完成')
    expect(markup).not.toContain('用户作用域已确认')
    expect(markup).toContain('运行环境加载')
    expect(markup).toContain('模型调用')
    expect(markup).not.toContain('Provider 决策')
    expect(markup).toContain('Attempt 2')
    expect(markup).toContain('provider_timeout')
    expect(markup).toContain('lucide-settings2')
    expect(markup).toContain('lucide-brain-circuit')
    expect(markup).toContain('lucide-wrench')
    expect(markup).toContain('text-sky-600')
    expect(markup).toContain('text-violet-600')
    expect(markup).toContain('text-teal-600')
    expect(markup).toContain('text-amber-600')
    expect(markup).toContain('text-orange-600')
    expect(markup).toContain('text-emerald-600')

    expect(executionStepVisual({ sequence: 5, kind: 'output_validation', status: 'success', title: '回复安全校验', summary: '通过', detail: {} }).key).toBe('validation')
    expect(executionStepVisual({ sequence: 5.5, kind: 'tool_validation', status: 'failed', title: '工具参数校验', summary: '失败', detail: { event_type: 'tool_argument_validation_failed' } }).key).toBe('tool-validation')
    expect(executionStepVisual({ sequence: 6, kind: 'run_result', status: 'success', title: '最终回答就绪', summary: '就绪', detail: { event_type: 'final_answer_ready' } }).key).toBe('final')
  })

  it('shows failure evidence, remediation and correlation without generic empty fields', () => {
    const step: DebugTraceEvent = {
      sequence: 3, kind: 'provider_call', phase: 'decision', status: 'failed', title: '模型决策请求超时',
      summary: 'Provider 未在限定时间内完成响应。', error_code: 'provider_timeout', retryable: true,
      detail: {
        attempt: 2,
        correlation_id: 'AR-0000002A',
        why: '判断是否需要调用商品工具。',
        error: presentAgentError('provider_timeout'),
      },
    }
    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('失败 · provider_timeout')
    expect(markup).toContain('Attempt')
    expect(markup).toContain('Attempt 2')
    expect(markup).toContain('AR-0000002A')
    expect(markup).toContain('检查网络、模型服务状态或稍后重试')
    expect(markup).toContain('追踪信息')
    expect(markup).not.toContain('未记录')
    expect(markup).not.toContain('reasoning_content')
    expect(markup).not.toContain('Authorization')
  })

  it('presents provider and product failures with backend-owned retryability', () => {
    expect(presentAgentError('provider_timeout')?.retryable).toBe(true)
    expect(presentAgentError('provider_schema_incompatible')?.retryable).toBe(false)
    expect(presentAgentError('source_timeout')?.stage).toBe('tool_execution')
    expect(presentAgentError('source_schema_invalid')?.action).toContain('响应映射')
  })

  it('projects the latest non-empty blocked candidate into the failed run card', () => {
    const steps: DebugTraceEvent[] = [
      { sequence: 1, status: 'failed', title: '回复安全校验', summary: '候选回复为空', detail: { candidate_answer: '' } },
      { sequence: 2, status: 'failed', title: '回复安全复验', summary: '片段过多', detail: { candidate_answer: '商品一；商品二；商品三；商品四' } },
    ]

    expect(blockedCandidateFromTrace(steps)).toBe('商品一；商品二；商品三；商品四')
  })
})

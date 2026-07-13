import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { DebugStepKind, DebugTraceEvent } from '@/api/agent'
import { AgentExecutionStepDrawer } from './AgentExecutionStepDrawer'

function renderDrawer(kind: DebugStepKind) {
  const step: DebugTraceEvent = {
    sequence: 1,
    kind,
    status: 'success',
    title: '测试步骤',
    summary: '安全摘要',
    detail: {},
  }
  return renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)
}

describe('AgentExecutionStepDrawer safe fields', () => {
  it.each(['provider_call', 'tool_call', 'output_validation'] as const)('always shows safe error fields for %s', kind => {
    const markup = renderDrawer(kind)

    expect(markup).toContain('安全错误码')
    expect(markup).toContain('中文错误说明')
    expect(markup).toContain('失败阶段')
    expect(markup).toContain('Correlation ID')
    expect(markup).toContain('是否可重试')
    expect(markup).toContain('操作建议')
  })
})

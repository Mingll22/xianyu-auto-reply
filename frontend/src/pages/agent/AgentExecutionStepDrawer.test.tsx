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
  it.each(['provider_call', 'tool_call', 'output_validation'] as const)('hides empty fields for successful %s steps', kind => {
    const markup = renderDrawer(kind)

    expect(markup).toContain('Step 1')
    expect(markup).toContain('技术信息')
    expect(markup).not.toContain('未记录')
    expect(markup).not.toContain('失败与处置')
  })
})

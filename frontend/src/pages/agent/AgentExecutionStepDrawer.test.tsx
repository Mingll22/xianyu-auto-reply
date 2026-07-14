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

  it('renders request-specific linked item and actual question data', () => {
    const step: DebugTraceEvent = {
      sequence: 1,
      kind: 'context_build',
      status: 'success',
      title: '收到咨询请求',
      summary: '已收到问题',
      detail: {
        event_type: 'request_received',
        why: '记录本轮调试实际收到的咨询问题，以及问题所针对的闲鱼商品。',
        user_message: '这款拍子适合什么样的球友？',
        linked_item: {
          catalog_id: 1,
          item_id: '1053784492565',
          title: 'V98 Pro 网球拍',
          status: '在售',
          linked_product_id: 'product-1',
          detail_path: '/product-management/1053784492565',
          snapshot_hash: 'snapshot-hash',
        },
      },
    }
    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('咨询商品')
    expect(markup).toContain('V98 Pro 网球拍')
    expect(markup).toContain('1053784492565')
    expect(markup).toContain('这款拍子适合什么样的球友？')
    expect(markup).not.toContain('未记录')
  })

  it('renders provider input/output and validation checks from persisted safe data', () => {
    const provider: DebugTraceEvent = {
      sequence: 3,
      kind: 'provider_call',
      phase: 'decision',
      status: 'success',
      title: '模型决策',
      summary: '请求商品搜索',
      detail: {
        why: '判断是否需要调用工具。',
        safe_history: [{ role: 'user', content: '有哪些 Wilson 网球拍？' }],
        decision_type: 'CALL_TOOL',
        assistant_content: '',
        tool_calls: [{ name: 'product.search_products', arguments: { query: 'Wilson', limit: 3 } }],
      },
    }
    const validation: DebugTraceEvent = {
      sequence: 7,
      kind: 'output_validation',
      status: 'failed',
      title: '回复安全校验',
      error_code: 'CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM',
      summary: '商品声明缺少证据',
      detail: {
        validation_checks: [{
          name: '商品事实是否有工具证据', status: 'FAIL', check_object: '候选回复',
          grounded_evidence: ['grounded_product_ids=[]'], failure_fragment: '适合进阶球友',
          error_code: 'CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM', allow_correction: true,
        }],
      },
    }
    const providerMarkup = renderToStaticMarkup(<AgentExecutionStepDrawer step={provider} onClose={() => undefined}/>)
    const validationMarkup = renderToStaticMarkup(<AgentExecutionStepDrawer step={validation} onClose={() => undefined}/>)

    expect(providerMarkup).toContain('模型输入')
    expect(providerMarkup).toContain('有哪些 Wilson 网球拍？')
    expect(providerMarkup).toContain('CALL_TOOL')
    expect(providerMarkup).toContain('product.search_products')
    expect(validationMarkup).toContain('商品事实是否有工具证据')
    expect(validationMarkup).toContain('CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM')
    expect(validationMarkup).toContain('适合进阶球友')
    expect(validationMarkup).not.toContain('reasoning_content')
  })
})

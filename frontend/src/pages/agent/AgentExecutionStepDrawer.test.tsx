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
    expect(markup).toContain('追踪信息')
    expect(markup).not.toContain('role="tab"')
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

    expect(markup).toContain('咨询关联商品')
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
        provider: 'openai-compatible',
        model: 'debug-model',
        prompt_composition: [
          { key: 'BASE', title: '固定平台基础 Prompt', version: 'base-v3', content_visibility: 'hash_only', content_hash: 'base-hash', character_count: 120, summary: '正文按安全边界隐藏。' },
          { key: 'CUSTOM', title: '管理员业务提示词', version: 4, content_visibility: 'safe_content', content: '使用简洁自然的客服语气。', character_count: 13, summary: '当前 owner 业务目标。' },
        ],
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
          code: 'grounded_product_claims', name: '商品事实是否有工具证据', status: 'FAIL', check_object: '候选回复',
          grounded_evidence: ['grounded_product_ids=[]'], failure_fragment: '适合进阶球友',
          error_code: 'CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM', allow_correction: true,
        }],
      },
    }
    const providerMarkup = renderToStaticMarkup(<AgentExecutionStepDrawer step={provider} onClose={() => undefined}/>)
    const validationMarkup = renderToStaticMarkup(<AgentExecutionStepDrawer step={validation} onClose={() => undefined}/>)

    expect(providerMarkup).toContain('本步决定：调用工具')
    expect(providerMarkup).toContain('Prompt 注入和模型参数')
    expect(providerMarkup).toContain('有哪些 Wilson 网球拍？')
    expect(providerMarkup).toContain('product.search_products')
    expect(providerMarkup).toContain('中间决策，不会直接发送给买家')
    expect(providerMarkup.indexOf('product.search_products')).toBeLessThan(providerMarkup.indexOf('有哪些 Wilson 网球拍？'))
    expect(providerMarkup.indexOf('有哪些 Wilson 网球拍？')).toBeLessThan(providerMarkup.indexOf('固定平台基础 Prompt'))
    expect(validationMarkup).toContain('商品事实是否有工具证据')
    expect(validationMarkup).toContain('CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM')
    expect(validationMarkup).toContain('适合进阶球友')
    expect(validationMarkup).toContain('未通过规则')
    expect(validationMarkup).toContain('/admin/agent/safety?rule=grounded_product_claims')
    expect(validationMarkup).toContain('查看规则详情')
    expect(validationMarkup).not.toContain('reasoning_content')
  })

  it('renders the four prompt layers and packaged context with distinct semantics', () => {
    const environment: DebugTraceEvent = {
      sequence: 2,
      kind: 'context_build',
      status: 'success',
      title: '运行环境加载',
      summary: '环境已加载',
      detail: {
        event_type: 'environment_loaded',
        prompt_composition: [
          { key: 'BASE', title: '固定平台基础 Prompt', version: 'base-v3', content_visibility: 'hash_only', content_hash: 'base-hash', character_count: 120, summary: '正文按安全边界隐藏。' },
          { key: 'CUSTOM', title: '管理员业务提示词', version: 4, content_visibility: 'safe_content', content: '使用简洁自然的客服语气。', character_count: 13, summary: '当前 owner 业务目标。' },
          { key: 'POLICY', title: '动态安全策略', version: 3, content_visibility: 'safe_content', content: '商品事实必须有依据。', character_count: 11, rule_count: 12, summary: '硬规则不可关闭。' },
          { key: 'SALES', title: '动态销售策略', version: 9, content_visibility: 'safe_content', content: '运费政策：运费由买家承担\n固定运费：12元', character_count: 26, summary: '公开销售政策。' },
        ],
      },
    }
    const context: DebugTraceEvent = {
      sequence: 3,
      kind: 'context_build',
      status: 'success',
      title: '上下文封装',
      summary: '上下文已封装',
      detail: {
        event_type: 'context_packaged',
        user_message: '运费多少？',
        history_messages: [{ role: 'assistant', content: '上一轮已确认具体型号。', source: 'debug_session', origin: 'debug_simulation' }],
      },
    }
    const environmentMarkup = renderToStaticMarkup(<AgentExecutionStepDrawer step={environment} onClose={() => undefined}/>)
    const contextMarkup = renderToStaticMarkup(<AgentExecutionStepDrawer step={context} onClose={() => undefined}/>)

    expect(environmentMarkup).toContain('注入顺序')
    expect(environmentMarkup).toContain('运行上下文线性注入链')
    expect(environmentMarkup).toContain('BASE')
    expect(environmentMarkup).toContain('CUSTOM')
    expect(environmentMarkup).toContain('POLICY')
    expect(environmentMarkup).toContain('SALES')
    expect(environmentMarkup).toContain('固定运费：12元')
    expect(environmentMarkup.indexOf('固定平台基础 Prompt')).toBeLessThan(environmentMarkup.indexOf('管理员业务提示词'))
    expect(environmentMarkup.indexOf('管理员业务提示词')).toBeLessThan(environmentMarkup.indexOf('动态安全策略'))
    expect(environmentMarkup.indexOf('动态安全策略')).toBeLessThan(environmentMarkup.indexOf('动态销售策略'))
    expect(environmentMarkup).not.toContain('reasoning_content')
    expect(contextMarkup).toContain('已封装消息 · 2 条')
    expect(contextMarkup).toContain('更早的上下文消息 · 1 条')
    expect(contextMarkup).toContain('上一轮已确认具体型号。')
    expect(contextMarkup).toContain('运费多少？')
    expect(contextMarkup.indexOf('上一轮已确认具体型号。')).toBeLessThan(contextMarkup.indexOf('运费多少？'))
    expect(contextMarkup).toContain('客服消息')
  })

  it('separates tool input from grounded output', () => {
    const step: DebugTraceEvent = {
      sequence: 4,
      kind: 'tool_call',
      status: 'success',
      title: '工具调用',
      summary: '返回一条商品',
      detail: {
        tool_name: 'product.search_products',
        arguments: { query: 'Wilson', limit: 3 },
        result_count: 1,
        grounded_product_ids: ['product-1'],
      },
    }
    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('工具结果 · 1 条')
    expect(markup).toContain('调用输入')
    expect(markup).toContain('批准参数')
    expect(markup).toContain('product-1')
    expect(markup.indexOf('工具结果 · 1 条')).toBeLessThan(markup.indexOf('调用输入'))
  })

  it('shows product evidence for parallel child calls without inventory fields', () => {
    const step: DebugTraceEvent = {
      sequence: 10,
      kind: 'tool_call',
      status: 'success',
      title: '工具调用',
      summary: '并行执行 2 个商品搜索',
      detail: {
        child_calls: [{
          tool_call_id: 'call-1',
          tool_name: 'product.search_products',
          status: 'success',
          latency_ms: 18,
          arguments: { query: 'Clash V3' },
          output: {
            result_count: 1,
            products: [{
              product_id: 'safe-1',
              title: 'Wilson Clash V3',
              availability_state: 'in_stock',
            }],
          },
        }],
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('工具结果 · 1 条')
    expect(markup).toContain('Wilson Clash V3')
    expect(markup).toContain('product.search_products · Wilson Clash V3')
    expect(markup).not.toContain('stock_quantity')
    expect(markup).not.toContain('库存数量')
  })

  it('renders provider history envelopes as readable messages instead of raw JSON', () => {
    const step: DebugTraceEvent = {
      sequence: 4,
      kind: 'provider_call',
      phase: 'final_generation',
      status: 'success',
      title: '模型调用',
      summary: '生成候选回复',
      detail: {
        safe_history: [
          {
            role: 'user',
            content: JSON.stringify({ role: 'user', origin: 'debug_simulation', text: 'Wilson 都有哪些？' }),
          },
          { role: 'assistant', content: '有三款已验证商品。' },
        ],
        decision_type: 'ANSWER',
        assistant_content: '目前有三款 Wilson 商品可以查看。',
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('本次调用的消息链')
    expect(markup).toContain('2 条 · 展开')
    expect(markup).toContain('Wilson 都有哪些？')
    expect(markup).toContain('调试模拟')
    expect(markup).toContain('目前有三款 Wilson 商品可以查看。')
    expect(markup).not.toContain('&quot;origin&quot;')
  })

  it('puts model output before the complete input context', () => {
    const step: DebugTraceEvent = {
      sequence: 11,
      kind: 'provider_call',
      phase: 'final_generation',
      status: 'success',
      title: '模型调用',
      summary: '生成候选回复',
      detail: {
        prompt_composition: [{
          key: 'CUSTOM', title: '管理员业务提示词', version: 4,
          content_visibility: 'safe_content', content: '先核对公开商品事实。',
          character_count: 10, summary: '业务要求。',
        }],
        safe_history: [{ role: 'user', content: '这款多少钱？' }],
        assistant_content: '价格需要进一步确认。',
        decision_type: 'ANSWER',
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('本步输出：候选回答')
    expect(markup).toContain('Prompt 注入和模型参数')
    expect(markup.indexOf('价格需要进一步确认。')).toBeLessThan(markup.indexOf('管理员业务提示词'))
  })

  it('opens a failed validation on the candidate and failure evidence', () => {
    const step: DebugTraceEvent = {
      sequence: 12,
      kind: 'output_validation',
      status: 'failed',
      title: '回复安全校验',
      summary: '候选回复不符合安全输出约束。',
      error_code: 'output_validation_failed',
      detail: {
        candidate_answer: '运费是12元，24小时内发货。',
        validation_code: 'CHAT_REPLY_MISSING_POLICY_FACT',
        validation_reason: '候选回复没有完整回答买家明确询问的公开销售政策；检查对象：买家明确询问的公开销售政策',
        failure_evidence: '买家明确询问的公开销售政策',
        allow_correction: true,
        validation_checks: [{
          code: 'policy_grounded_service_claims', name: '服务承诺必须有策略依据', status: 'FAIL',
          error_code: 'CHAT_REPLY_MISSING_POLICY_FACT', allow_correction: true,
        }],
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).not.toContain('role="tab"')
    expect(markup).toContain('失败时的候选输出（安全投影）')
    expect(markup).toContain('CHAT_REPLY_MISSING_POLICY_FACT')
    expect(markup).toContain('候选回复没有完整回答买家明确询问的公开销售政策')
    expect(markup).toContain('买家明确询问的公开销售政策')
    expect(markup.indexOf('运费是12元，24小时内发货。')).toBeLessThan(markup.indexOf('校验规则结果'))
    expect(markup).toContain('全部校验规则')
    expect(markup).toContain('/admin/agent/safety?rule=policy_grounded_service_claims')
  })

  it('explains when a protected candidate body cannot be recovered', () => {
    const step: DebugTraceEvent = {
      sequence: 14,
      kind: 'output_validation',
      status: 'failed',
      title: '回复安全复验',
      summary: '候选回复不符合安全输出约束。',
      error_code: 'output_validation_failed',
      detail: {
        candidate_answer: '[候选回复包含受保护内部内容，正文未保存]',
        validation_code: 'CHAT_REPLY_TOO_LONG',
        failure_evidence: '候选回复超过 160 字符',
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('候选输出不可恢复')
    expect(markup).toContain('原始正文未持久化，无法在调试页恢复')
    expect(markup).toContain('CHAT_REPLY_TOO_LONG')
    expect(markup).not.toContain('[候选回复包含受保护内部内容，正文未保存]')
  })

  it('shows an explicit historical-body state instead of an empty message shell', () => {
    const step: DebugTraceEvent = {
      sequence: 3,
      kind: 'context_build',
      status: 'success',
      title: '上下文封装',
      summary: '封装一条历史消息',
      detail: {
        event_type: 'context_packaged',
        history_messages: [{ role: 'assistant', content_hash: 'legacy-hash', content_length: 12 }],
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('该消息正文无法安全恢复。')
  })

  it('summarizes tool messages while keeping the safe JSON available on demand', () => {
    const step: DebugTraceEvent = {
      sequence: 6,
      kind: 'provider_call',
      phase: 'final_generation',
      status: 'success',
      title: '模型调用',
      summary: '生成回答',
      detail: {
        decision_type: 'ANSWER',
        assistant_content: '已找到一款商品。',
        safe_history: [
          { role: 'user', content: '有 BOOM 275 吗？' },
          { role: 'tool', content: JSON.stringify({ items: [{ product_id: 'p-1', title: 'HEAD BOOM 275' }] }) },
        ],
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('工具返回 1 条商品事实')
    expect(markup).toContain('HEAD BOOM 275')
    expect(markup).toContain('查看安全工具消息')
  })

  it('never renders raw truncated legacy tool JSON', () => {
    const step: DebugTraceEvent = {
      sequence: 11,
      kind: 'provider_call',
      phase: 'final_generation',
      status: 'success',
      title: '模型调用',
      summary: '生成回答',
      detail: {
        decision_type: 'ANSWER',
        assistant_content: '需要进一步确认。',
        safe_history: [{
          role: 'tool',
          content: '{"items":[{"title":"Wilson Clash V3","stock_quantity":56,"unit":"支"',
        }],
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('旧版工具结果已安全摘要')
    expect(markup).toContain('Wilson Clash V3')
    expect(markup).not.toContain('stock_quantity')
    expect(markup).not.toContain('56')
    expect(markup).not.toContain('unit')
  })

  it('supports direct previous and next step tracing without detail tabs', () => {
    const steps: DebugTraceEvent[] = [
      { sequence: 1, display_order: 1, kind: 'context_build', status: 'success', title: '收到咨询请求', summary: '收到请求', detail: {} },
      { sequence: 2, display_order: 2, kind: 'provider_call', status: 'success', title: '模型调用', summary: '模型完成', detail: {} },
      { sequence: 3, display_order: 3, kind: 'output_validation', status: 'success', title: '回复安全校验', summary: '校验通过', detail: {} },
    ]
    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={steps[1]} steps={steps} onSelectStep={() => undefined} onClose={() => undefined}/>)

    expect(markup).toContain('Step 2 / 3')
    expect(markup).toContain('Step 1 · 收到咨询请求')
    expect(markup).toContain('Step 3 · 回复安全校验')
    expect(markup).not.toContain('步骤详情标签')
  })

  it('shows the empty candidate as an explicit validation fact', () => {
    const step: DebugTraceEvent = {
      sequence: 5,
      kind: 'output_validation',
      status: 'failed',
      title: '回复安全校验',
      summary: '候选回复为空',
      detail: {
        candidate_answer: '',
        validation_code: 'CHAT_REPLY_EMPTY',
        allow_correction: true,
      },
    }

    const markup = renderToStaticMarkup(<AgentExecutionStepDrawer step={step} onClose={() => undefined}/>)

    expect(markup).toContain('候选回复为空，校验器没有收到可展示给用户的正文。')
    expect(markup).toContain('CHAT_REPLY_EMPTY')
  })
})

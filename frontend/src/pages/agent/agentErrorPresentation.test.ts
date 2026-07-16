import { describe, expect, it } from 'vitest'
import { presentAgentError } from './agentErrorPresentation'

describe('presentAgentError', () => {
  it('renders new lowercase product errors as Chinese guidance', () => {
    expect(presentAgentError('product_intelligence_not_configured')).toMatchObject({
      code: 'product_intelligence_not_configured', message: '商品查询服务未配置', retryable: false,
    })
  })

  it('maps historical uppercase errors without exposing them as the primary text', () => {
    expect(presentAgentError('PRODUCT_INTELLIGENCE_NOT_CONFIGURED')).toMatchObject({
      code: 'product_intelligence_not_configured', message: '商品查询服务未配置',
    })
  })

  it('uses a safe normalized fallback for unknown errors', () => {
    expect(presentAgentError('UNEXPECTED-THING')).toMatchObject({
      code: 'unexpected_thing', message: 'Agent 运行失败', safe_detail: '系统未能识别具体失败类型。',
    })
  })

  it('keeps retryable and non-retryable error guidance distinct', () => {
    expect(presentAgentError('product_intelligence_timeout')?.retryable).toBe(true)
    expect(presentAgentError('product_intelligence_not_configured')?.retryable).toBe(false)
  })
})

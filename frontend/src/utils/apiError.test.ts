import { describe, expect, it } from 'vitest'
import { getApiErrorMessage } from './apiError'

describe('getApiErrorMessage', () => {
  it('does not expose Axios transport diagnostics', () => {
    expect(getApiErrorMessage(new Error('Request failed with status code 502'), '商品服务暂时不可用')).toBe('商品服务暂时不可用')
  })

  it('does not expose stack fragments or internal URLs', () => {
    expect(getApiErrorMessage(new Error('Traceback at http://internal:8080'), '安全兜底错误')).toBe('安全兜底错误')
  })
})

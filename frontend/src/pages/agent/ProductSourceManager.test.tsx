import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ProductSourceManager } from './ProductSourceManager'

describe('ProductSourceManager security surface', () => {
  it('labels fixed product source limits without generic HTTP controls', () => {
    const markup = renderToStaticMarkup(<ProductSourceManager/>)
    expect(markup).toContain('数据源')
    expect(markup).toContain('Enabled / Active')
    expect(markup).toContain('工具')
    expect(markup).toContain('健康测试')
    expect(markup).not.toContain('value="comment"')
    expect(markup).not.toContain('任意 Header')
  })
})

import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ProductSourceManager } from './ProductSourceManager'

describe('ProductSourceManager security surface', () => {
  it('labels fixed product source limits without generic HTTP controls', () => {
    const markup = renderToStaticMarkup(<ProductSourceManager/>)
    expect(markup).toContain('固定映射三个 product.* 工具')
    expect(markup).toContain('新增配置后仍须显式启用、激活并授权工具')
    expect(markup).toContain('当前库存服务的 recprice 已确认为成本类字段')
    expect(markup).not.toContain('value="comment"')
    expect(markup).not.toContain('任意 Header')
  })
})

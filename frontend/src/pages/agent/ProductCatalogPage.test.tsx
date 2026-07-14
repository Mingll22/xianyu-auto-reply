import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { ProductCatalogPage } from './ProductCatalogPage'

describe('ProductCatalogPage safe native catalog surface', () => {
  it('renders native filters, paging and safe detail actions without external embedding', () => {
    const markup = renderToStaticMarkup(
      <MemoryRouter initialEntries={['/admin/agent/products?q=V3&only_in_stock=true']}>
        <ProductCatalogPage />
      </MemoryRouter>,
    )
    for (const label of [
      '商品查询', '商品分类', '搜索分类', '搜索商品标题、品牌或型号',
      '仅有库存', '排序', '高级筛选', '上一页', '下一页',
    ]) expect(markup).toContain(label)
    expect(markup).toContain('分类、搜索与 Agent 商品工具复用')
    expect(markup).not.toContain('<iframe')
    expect(markup).not.toContain('<pre')
    expect(markup).not.toContain('成本价')
  })
})

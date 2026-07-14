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
      '商品查询', '关键词', '分类', '品牌', 'SKU / usercode', '完整名称',
      '分类文本', '更新时间', '排序', '包含子分类', '仅有库存',
      '仅最近更新', '重置筛选', '上一页', '下一页',
    ]) expect(markup).toContain(label)
    expect(markup).toContain('价格与内部字段已隔离')
    expect(markup).not.toContain('<iframe')
    expect(markup).toContain('不展示 raw JSON')
    expect(markup).not.toContain('<pre')
    expect(markup).not.toContain('成本价')
  })
})

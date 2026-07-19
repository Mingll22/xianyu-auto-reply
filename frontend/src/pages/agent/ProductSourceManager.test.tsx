import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ProductSourceManager } from './ProductSourceManager'

describe('ProductSourceManager security surface', () => {
  it('renders dynamic source management without fixed tool-count copy', () => {
    const markup = renderToStaticMarkup(<ProductSourceManager/>)
    expect(markup).toContain('数据源')
    expect(markup).toContain('导入 OpenAPI')
    expect(markup).toContain('新增数据源')
    expect(markup).toContain('aria-label="搜索数据源"')
    expect(markup).toContain('aria-label="收起数据源列表"')
    expect(markup).not.toContain('<h2 class="text-sm font-semibold text-slate-900 dark:text-white">数据源</h2>')
    expect(markup).not.toContain('每个数据源可选择不同数量的工具。')
    expect(markup).not.toContain('技术映射')
    expect(markup).not.toContain('固定的三个')
    expect(markup).not.toContain('三个商品工具')
    expect(markup).not.toContain('选择后在右侧查看详情。')
    expect(markup).not.toContain('点击某一行进入字段、映射和工具级调试。')
    expect(markup).not.toContain('测试方案与接口配置')
    expect(markup).not.toContain('最近数据源探针结果')
    expect(markup).not.toContain('验证当前数据源')
    expect(markup).not.toContain('value="comment"')
    expect(markup).not.toContain('任意 Header')
  })
})

import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter, NavLink } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { adminNavItems, isNavGroup } from '@/config/navigation'
import { getCollapsedNavAccessibility } from './Sidebar'
import { routeTitles } from './TabsBar'

const agentGroup = adminNavItems.find(entry => entry.key === 'agent-management')

describe('Agent Sidebar information architecture', () => {
  it('defines non-route configuration and runtime headings over real pages only', () => {
    expect(agentGroup && isNavGroup(agentGroup)).toBe(true)
    if (!agentGroup || !isNavGroup(agentGroup)) throw new Error('Agent navigation group is missing')
    expect(agentGroup.children.map(item => item.section)).toEqual([
      '总览', '配置', '配置', '配置', '商品能力', '商品能力', '配置', '运行验证', '运行验证', '运行验证',
    ])
    expect(agentGroup.children.map(item => item.path)).toEqual([
      '/admin/agent/overview',
      '/admin/agent/model',
      '/admin/agent/reply-policy',
      '/admin/agent/safety',
      '/admin/agent/product-sources',
      '/admin/agent/products',
      '/admin/agent/pricing',
      '/admin/agent/debug',
      '/admin/agent/conversations',
      '/admin/agent/runs',
    ])
    expect(agentGroup.children.some(item => ['总览', '配置', '商品能力', '运行验证'].includes(item.path))).toBe(false)
  })

  it('keeps collapsed entries identifiable and keyboard reachable with current-page semantics', () => {
    expect(getCollapsedNavAccessibility('Agent 调试', false)).toEqual({ title: 'Agent 调试', 'aria-label': 'Agent 调试' })
    expect(getCollapsedNavAccessibility('Agent 调试', true)).toEqual({})
    const markup = renderToStaticMarkup(
      <MemoryRouter initialEntries={['/admin/agent/debug']}>
        <NavLink to="/admin/agent/debug">Agent 调试</NavLink>
      </MemoryRouter>,
    )
    expect(markup).toContain('href="/admin/agent/debug"')
    expect(markup).toContain('aria-current="page"')
    expect(markup).not.toContain('tabindex="-1"')
  })

  it('uses the same product terms for tabs and page titles', () => {
    expect(routeTitles['/admin/agent/overview']).toBe('Agent 概览')
    expect(routeTitles['/admin/agent/config']).toBe('Agent 配置')
    expect(routeTitles['/admin/agent/model']).toBe('模型与凭据')
    expect(routeTitles['/admin/agent/reply-policy']).toBe('回复策略')
    expect(routeTitles['/admin/agent/product-sources']).toBe('商品数据源')
    expect(routeTitles['/admin/agent/products']).toBe('商品查询')
    expect(routeTitles['/admin/agent/pricing']).toBe('销售策略')
    expect(routeTitles['/admin/agent/safety']).toBe('安全策略')
    expect(routeTitles['/admin/agent/debug']).toBe('Agent 调试')
    expect(routeTitles['/admin/agent/conversations']).toBe('会话与策略')
    expect(routeTitles['/admin/agent/runs']).toBe('运行记录')
  })
})

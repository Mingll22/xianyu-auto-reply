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
    expect(agentGroup.children.map(item => item.section)).toEqual(['配置', '配置', '运行', '运行'])
    expect(agentGroup.children.map(item => item.path)).toEqual([
      '/admin/agent/overview', '/admin/agent/config', '/admin/agent/debug', '/admin/agent/runs',
    ])
    expect(agentGroup.children.some(item => item.path === '配置' || item.path === '运行')).toBe(false)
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
    expect(routeTitles['/admin/agent/debug']).toBe('Agent 调试')
    expect(routeTitles['/admin/agent/runs']).toBe('运行记录')
  })
})

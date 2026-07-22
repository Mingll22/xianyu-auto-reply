import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { AgentPricingPage, AgentSafetyPage, safetyRuleCodeFromSearch } from './AgentConfigurationPages'
import { formatCompactCount, successRateColor } from './AgentPages'

describe('Agent NO2 production workspace', () => {
  it('uses a continuous success-rate color function with neutral no-data state', () => {
    const colors = [0, .5, .8, 1].map(successRateColor)
    expect(new Set(colors).size).toBe(4)
    expect(successRateColor(null)).toContain('215')
  })

  it('formats token counts with fixed K M B precision while preserving zero', () => {
    expect(formatCompactCount(0)).toBe('0.00')
    expect(formatCompactCount(12)).toBe('12.00')
    expect(formatCompactCount(1250)).toBe('1.25K')
    expect(formatCompactCount(2_000_000)).toBe('2.00M')
    expect(formatCompactCount(3_500_000_000)).toBe('3.50B')
  })

  it('separates sales strategy into explicit policy sections without exposing values', () => {
    const markup = renderToStaticMarkup(<MemoryRouter><AgentPricingPage /></MemoryRouter>)
    for (const label of ['销售策略','利润设置','砍价策略','运费与包邮','发货政策','售后政策','退货政策']) {
      expect(markup).toContain(label)
    }
    expect(markup).not.toContain('聚合：max_positive')
    expect(markup).not.toContain('private_cost_fen')
  })

  it('renders the versioned safety policy surface', () => {
    const markup = renderToStaticMarkup(<MemoryRouter><AgentSafetyPage /></MemoryRouter>)
    expect(markup).toContain('安全策略')
    expect(markup).toContain('规则注册表')
    expect(markup).toContain('规则模拟器')
    expect(markup).not.toContain('点击左侧按钮打开详情抽屉')
    expect(markup).not.toContain('启用的规则会自动渲染到回复策略页')
    expect(markup).not.toContain('保存安全策略')
  })

  it('accepts a direct safety-rule detail target from the URL', () => {
    expect(safetyRuleCodeFromSearch('?rule=grounded_product_claims')).toBe('grounded_product_claims')
    expect(safetyRuleCodeFromSearch('?rule=')).toBeNull()
  })
})

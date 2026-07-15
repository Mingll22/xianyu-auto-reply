import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { AgentPricingPage, AgentSafetyPage } from './AgentConfigurationPages'
import { successRateColor } from './AgentPages'

describe('Agent NO2 production workspace', () => {
  it('uses a continuous success-rate color function with neutral no-data state', () => {
    const colors = [0, .5, .8, 1].map(successRateColor)
    expect(new Set(colors).size).toBe(4)
    expect(successRateColor(null)).toContain('215')
  })

  it('separates sales strategy into explicit policy sections without exposing values', () => {
    const markup = renderToStaticMarkup(<MemoryRouter><AgentPricingPage /></MemoryRouter>)
    for (const label of ['销售策略','利润设置','砍价策略','运费与包邮','发货政策','售后政策','退货政策','max_positive']) {
      expect(markup).toContain(label)
    }
    expect(markup).not.toContain('private_cost_fen')
  })

  it('renders the versioned safety policy surface', () => {
    const markup = renderToStaticMarkup(<MemoryRouter><AgentSafetyPage /></MemoryRouter>)
    expect(markup).toContain('安全策略')
    expect(markup).toContain('规则注册表')
    expect(markup).toContain('Rule code')
  })
})

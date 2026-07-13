import { describe, expect, it } from 'vitest'
import { buildPromptPolicyUpdate, createPromptPolicyValues, PRODUCT_TOOL_OPTIONS, productToolAuthorizationState, STABLE_PRODUCT_TOOL_NAMES } from './agentConfigPolicy'

const stable = ['product.list_categories', 'product.search_products', 'product.get_product_detail', 'pricing.propose_quote']

describe('Agent 配置的稳定 Product Tool ID', () => {
  it('只将固定稳定 ID 作为可授权工具', () => {
    expect(STABLE_PRODUCT_TOOL_NAMES).toEqual(stable)
    expect(PRODUCT_TOOL_OPTIONS.map(tool => tool.value)).toEqual(stable)
    expect(PRODUCT_TOOL_OPTIONS.map(tool => tool.label)).toEqual(['读取商品分类', '搜索商品', '读取商品详情', '生成公开报价'])
    expect(createPromptPolicyValues({ allowed_tools: ['search_products', 'product.search_products', 'get_product_detail'] }).allowed_tools).toEqual(['product.search_products'])
  })

  it.each([null, []])('将 %j 保持为拒绝所有工具', allowed_tools => {
    expect(createPromptPolicyValues({ allowed_tools }).allowed_tools).toEqual([])
  })

  it('不会迁移旧 ID，并且保存 payload 防御性排除旧 ID', () => {
    const source = ['search_products', 'product.search_products', 'get_product_detail']
    const values = createPromptPolicyValues({ allowed_tools: source })

    expect(values.allowed_tools).toEqual(['product.search_products'])
    expect(source).toEqual(['search_products', 'product.search_products', 'get_product_detail'])
    expect(buildPromptPolicyUpdate({ ...values, allowed_tools: [...values.allowed_tools, 'list_categories'] })).toMatchObject({
      allowed_tools: ['product.search_products'],
    })
  })

  it('将商品服务启用和工具授权作为两个独立条件', () => {
    expect(productToolAuthorizationState({ product_intelligence_enabled: true, allowed_tools: [] })).toEqual({ productServiceEnabled: true, hasAuthorizedTools: false })
    expect(productToolAuthorizationState({ product_intelligence_enabled: false, allowed_tools: ['product.search_products'] })).toEqual({ productServiceEnabled: false, hasAuthorizedTools: true })
  })
})

export const STABLE_PRODUCT_TOOL_NAMES = [
  'product.list_categories',
  'product.search_products',
  'product.get_product_detail',
  'pricing.propose_quote',
] as const

export const PRODUCT_TOOL_OPTIONS = [
  { value: 'product.list_categories', label: '读取商品分类' },
  { value: 'product.search_products', label: '搜索商品' },
  { value: 'product.get_product_detail', label: '读取商品详情' },
  { value: 'pricing.propose_quote', label: '生成公开报价' },
] as const

type PromptPolicySource = {
  system_prompt?: string
  trigger_mode?: 'manual' | 'incoming_draft'
  max_tool_rounds?: number
  max_grounded_products?: number
  allowed_tools?: unknown
}

const stableProductToolNameSet = new Set<string>(STABLE_PRODUCT_TOOL_NAMES)

export function stableProductTools(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((name): name is string => typeof name === 'string' && stableProductToolNameSet.has(name))
    : []
}

export function createPromptPolicyValues(source: PromptPolicySource) {
  return {
    system_prompt: source.system_prompt || '',
    trigger_mode: source.trigger_mode || 'manual',
    max_tool_rounds: source.max_tool_rounds || 0,
    max_grounded_products: source.max_grounded_products || 1,
    allowed_tools: stableProductTools(source.allowed_tools),
  }
}

export function buildPromptPolicyUpdate(values: PromptPolicySource) {
  return {
    system_prompt: values.system_prompt || '',
    trigger_mode: values.trigger_mode,
    max_tool_rounds: values.max_tool_rounds,
    max_grounded_products: values.max_grounded_products,
    allowed_tools: stableProductTools(values.allowed_tools),
  }
}

export function productToolAuthorizationState(source: { product_intelligence_enabled: boolean; allowed_tools: unknown }) {
  return {
    productServiceEnabled: source.product_intelligence_enabled,
    hasAuthorizedTools: stableProductTools(source.allowed_tools).length > 0,
  }
}

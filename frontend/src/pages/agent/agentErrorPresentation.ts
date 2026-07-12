export interface AgentErrorPresentation {
  code: string
  message: string
  stage: string
  retryable: boolean
  action: string
  safe_detail: string
}

const legacyCodes: Record<string, string> = {
  PRODUCT_INTELLIGENCE_NOT_CONFIGURED: 'product_intelligence_not_configured',
  PRODUCT_INTELLIGENCE_TIMEOUT: 'product_intelligence_timeout',
  PRODUCT_INTELLIGENCE_UNAVAILABLE: 'product_intelligence_unreachable',
  PRODUCT_INTELLIGENCE_UPSTREAM_ERROR: 'product_intelligence_unreachable',
  PRODUCT_INTELLIGENCE_UPSTREAM_BAD_GATEWAY: 'product_intelligence_upstream_server_error',
  PRODUCT_INTELLIGENCE_INVALID_RESPONSE: 'product_intelligence_schema_error',
  PRODUCT_INTELLIGENCE_UPSTREAM_BAD_REQUEST: 'product_intelligence_upstream_client_error',
  PRODUCT_INTELLIGENCE_UPSTREAM_AUTH_FAILED: 'product_intelligence_upstream_client_error',
  PRODUCT_INTELLIGENCE_NOT_FOUND: 'product_intelligence_upstream_client_error',
  PRODUCT_INTELLIGENCE_UPSTREAM_CLIENT_ERROR: 'product_intelligence_upstream_client_error',
  TOOL_ARGUMENT_GROUNDING_FAILED: 'tool_argument_grounding_failed',
}

const details: Record<string, Omit<AgentErrorPresentation, 'code'>> = {
  product_intelligence_not_configured: { message: '商品查询服务未配置', stage: 'tool_execution', retryable: false, action: '请检查 backend-web 与 websocket 的商品服务配置是否一致。', safe_detail: '当前运行环境未加载有效的商品服务配置，因此本次未执行商品搜索。' },
  product_intelligence_invalid_configuration: { message: '商品查询服务配置无效', stage: 'tool_execution', retryable: false, action: '请检查商品服务地址的协议、主机和端口配置。', safe_detail: '商品服务配置格式不符合安全连接要求。' },
  product_intelligence_unreachable: { message: '商品查询服务暂时无法连接', stage: 'tool_execution', retryable: true, action: '请确认商品服务已启动且网络可达后重试。', safe_detail: '连接商品服务时发生网络错误。' },
  product_intelligence_timeout: { message: '商品查询服务响应超时', stage: 'tool_execution', retryable: true, action: '请稍后重试；如持续发生，请检查商品服务负载和网络。', safe_detail: '商品服务在限定时间内未完成响应。' },
  product_intelligence_upstream_client_error: { message: '商品查询请求未被服务接受', stage: 'tool_execution', retryable: false, action: '请检查商品查询参数或服务端鉴权配置。', safe_detail: '商品服务返回了客户端错误状态。' },
  product_intelligence_upstream_server_error: { message: '商品查询服务暂时异常', stage: 'tool_execution', retryable: true, action: '请稍后重试；如持续发生，请检查商品服务状态。', safe_detail: '商品服务返回了服务器错误状态。' },
  product_intelligence_schema_error: { message: '商品查询服务返回的数据格式异常', stage: 'tool_execution', retryable: false, action: '请检查商品服务版本及返回结构。', safe_detail: '商品服务响应不符合当前接口约定。' },
  tool_argument_grounding_failed: { message: '商品查询参数缺少已确认依据', stage: 'tool_execution', retryable: false, action: '请补充明确的商品信息后重新查询。', safe_detail: '工具参数未通过已验证商品依据校验。' },
  output_validation_failed: { message: '回复未通过安全输出校验', stage: 'output_validation', retryable: false, action: '请调整回复内容后重新运行。', safe_detail: '候选回复不符合安全输出约束。' },
}

export function presentAgentError(code?: string | null, backend?: AgentErrorPresentation | null): AgentErrorPresentation | null {
  if (backend) return backend
  if (!code) return null
  const normalized = legacyCodes[code] || code.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || 'unknown_error'
  return { code: normalized, ...(details[normalized] || {
    message: '商品查询失败', stage: 'tool_execution', retryable: false,
    action: '请查看本次运行的安全诊断信息。', safe_detail: '系统未能识别具体失败类型。',
  }) }
}

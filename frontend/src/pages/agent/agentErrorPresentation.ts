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
  tool_search_argument_grounding_failed: { message: '商品搜索词缺少买家依据', stage: 'tool_execution', retryable: false, action: '请只使用买家本轮明确说出的商品词。', safe_detail: '模型连续两次补入买家没有提供的搜索词，工具未执行。' },
  output_validation_failed: { message: '回复未通过安全输出校验', stage: 'output_validation', retryable: false, action: '请调整回复内容后重新运行。', safe_detail: '候选回复不符合安全输出约束。' },
  provider_auth_failed: { message: '模型凭据认证失败', stage: 'provider_call', retryable: false, action: '请检查当前用户 Credential 的健康状态。', safe_detail: 'Provider 拒绝了当前凭据。' },
  provider_rate_limited: { message: '模型请求频率受限', stage: 'provider_call', retryable: true, action: '请稍后重试。', safe_detail: 'Provider 暂时限制了请求频率。' },
  provider_timeout: { message: '模型请求超时', stage: 'provider_call', retryable: true, action: '检查网络、模型服务状态或稍后重试。', safe_detail: 'Provider 未在限定时间内完成响应。' },
  agent_run_interrupted: { message: 'Agent 运行被中断', stage: 'provider_call', retryable: true, action: '重新运行；如持续发生，请检查服务进程和请求链路。', safe_detail: '运行在终态写入前被请求取消或进程中断。' },
  provider_network_failed: { message: '模型网络连接失败', stage: 'provider_call', retryable: true, action: '检查网络或稍后重试。', safe_detail: '连接 Provider 时发生网络错误。' },
  provider_schema_incompatible: { message: '模型接口结构不兼容', stage: 'provider_call', retryable: false, action: '检查模型和工具兼容性配置。', safe_detail: 'Provider 不接受当前受限请求结构。' },
  provider_response_invalid: { message: '模型响应格式无效', stage: 'provider_call', retryable: false, action: '检查 Provider 兼容性。', safe_detail: 'Provider 未返回可安全解析的响应。' },
  provider_upstream_5xx: { message: '模型上游服务异常', stage: 'provider_call', retryable: true, action: '稍后重试；如持续发生，请检查 Provider 服务状态。', safe_detail: 'Provider 返回了服务端错误。' },
  source_not_configured: { message: '商品源未配置', stage: 'tool_execution', retryable: false, action: '初始化开发调试数据或配置商品源。', safe_detail: '当前用户没有可用商品源。' },
  source_timeout: { message: '商品源响应超时', stage: 'tool_execution', retryable: true, action: '稍后重试或检查商品源超时设置。', safe_detail: '商品源未在限定时间内响应。' },
  source_unavailable: { message: '商品源暂时不可用', stage: 'tool_execution', retryable: true, action: '稍后重试或检查商品源状态。', safe_detail: '商品源返回了受控服务异常。' },
  source_schema_invalid: { message: '商品源响应结构无效', stage: 'tool_execution', retryable: false, action: '检查商品源响应映射。', safe_detail: '商品源响应未通过安全 Schema。' },
}

export function presentAgentError(code?: string | null, backend?: AgentErrorPresentation | null): AgentErrorPresentation | null {
  if (backend) return backend
  if (!code) return null
  const normalized = legacyCodes[code] || code.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || 'unknown_error'
  return { code: normalized, ...(details[normalized] || {
    message: 'Agent 运行失败', stage: 'run', retryable: false,
    action: '请查看本次运行的安全诊断信息。', safe_detail: '系统未能识别具体失败类型。',
  }) }
}

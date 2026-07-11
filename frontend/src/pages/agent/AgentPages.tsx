import { useCallback, useEffect, useMemo, useState } from 'react'
import { ExternalLink, RefreshCw, Save, Search } from 'lucide-react'
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis } from 'recharts'
import { get, post } from '@/utils/request'
import { getApiErrorMessage } from '@/utils/apiError'
import { getAgentFailures, getAgentMetrics, getAgentPromptPreview, getAgentSettings, updateAgentSettings, type AgentMetrics, type AgentSettings, type MetricsRange, type PromptPreview } from '@/api/agent'
import { AgentNotice, AgentPageHeader, AgentPageShell, AgentSectionCard, AgentStatusTag, agentFieldClass, agentPrimaryButtonClass, agentSecondaryButtonClass } from './AgentPageLayout'

type Product = { id: string; title: string; brand?: string | null; sku?: string | null; category_path?: string | null; reference_price?: unknown; reported_quantity?: unknown; image_url?: string | null; specification?: string | null; updated_at?: string | null; collected_at?: string | null }
type Category = { id: string; name: string; path?: string | null; children?: Category[] }
type LogPage = { page: number; page_size: number; total: number; items: Array<Record<string, unknown>> }

const tools = [{ value: 'search_products', label: '查询商品' }, { value: 'get_product_detail', label: '商品详情' }, { value: 'list_product_categories', label: '商品分类' }, { value: 'search_products_by_category', label: '按分类查询' }]
const recommendedBusinessPrompt = '你代表本店处理闲鱼商品售前咨询。回复专业、自然、耐心，直接回答问题；具体商品、品牌、型号、规格、类别、价格或数量优先查询商品库。多个相似商品时给出最相关的1至3个并追问关键区别信息。查询不到如实说明需要人工确认。参考价格和系统记录数量仅供参考；议价、发货、售后、退款和订单问题交由人工确认。生成适合粘贴到闲鱼聊天的回复草稿。'
const hiddenLogFields = new Set(['api_key', 'authorization', 'raw_json', 'final_reply', 'arguments_json', 'result_summary_json', 'debug_session_id'])

function useSettings() {
  const [settings, setSettings] = useState<AgentSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    setLoading(true)
    try { setSettings(await getAgentSettings()); setError(null) }
    catch (cause) { setError(getApiErrorMessage(cause, '无法加载 Agent 配置')) }
    finally { setLoading(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  const save = async (payload: Partial<AgentSettings>) => {
    const result = await updateAgentSettings(payload)
    setSettings(result)
    return result
  }
  return { settings, loading, error, save }
}

const flatten = (items: Category[]): Array<{ value: string; label: string }> => items.flatMap(item => [{ value: item.id, label: item.path || item.name }, ...flatten(item.children || [])])
const sourceLabel = (value: unknown) => value === 'debug_console' ? '调试台' : value === 'message' ? '真实消息' : value === 'debug_agent' ? '调试调用' : String(value ?? '-')
const dateLabel = (value: unknown) => typeof value === 'string' && value ? new Date(value).toLocaleString() : '-'
const valueLabel = (value: unknown) => value == null || value === '' ? '-' : String(value)
const statusTag = (value: unknown) => <AgentStatusTag value={String(value ?? 'unknown')}/>

export function AgentPromptToolsPage() {
  const { settings, loading, error, save } = useSettings()
  const [values, setValues] = useState<Partial<AgentSettings>>({})
  const [message, setMessage] = useState('')
  const [preview, setPreview] = useState<PromptPreview | null>(null)
  useEffect(() => { setValues(settings ? { ...settings } : {}) }, [settings])
  const loadPreview = useCallback(async () => {
    try { setPreview(await getAgentPromptPreview()) }
    catch (cause) { setMessage(getApiErrorMessage(cause, '无法加载最终有效提示词预览')) }
  }, [])
  useEffect(() => { void loadPreview() }, [loadPreview])
  const toggle = (tool: string) => setValues(current => ({ ...current, allowed_tools: (current.allowed_tools || []).includes(tool) ? (current.allowed_tools || []).filter(item => item !== tool) : [...(current.allowed_tools || []), tool] }))
  const submit = async () => {
    try {
      await save({ system_prompt: values.system_prompt || '', reply_mode: 'draft', trigger_mode: values.trigger_mode || 'manual', max_tool_rounds: values.max_tool_rounds || 0, allowed_tools: values.allowed_tools || [] })
      await loadPreview()
      setMessage('提示词与工具已保存，预览已从服务端刷新')
    } catch (cause) { setMessage(getApiErrorMessage(cause, '保存失败')) }
  }
  const fillRecommended = () => {
    if ((values.system_prompt || '').trim()) { setMessage('已有业务提示词，未覆盖；如需替换请使用“恢复推荐模板”。'); return }
    setValues(current => ({ ...current, system_prompt: recommendedBusinessPrompt }))
  }
  const restoreRecommended = () => {
    if (window.confirm('恢复推荐模板会替换当前未保存的业务提示词，是否继续？')) setValues(current => ({ ...current, system_prompt: recommendedBusinessPrompt }))
  }
  const businessPromptLength = (values.system_prompt || '').length

  return <AgentPageShell>
    <AgentPageHeader eyebrow="配置与边界" title="AI Agent · 提示词与工具" description="平台安全规则由运行时强制附加；此处只管理业务提示词和只读商品工具。"/>
    <AgentNotice error={error}/>
    {loading ? <AgentSectionCard><p className="text-sm text-slate-600 dark:text-slate-300">正在加载配置…</p></AgentSectionCard> : <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
      <div className="space-y-4">
        <AgentSectionCard>
          <p className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm leading-6 text-emerald-900 dark:border-emerald-900/70 dark:bg-emerald-950/30 dark:text-emerald-100">安全边界：所有回复均须人工确认，系统不会自动发送闲鱼消息。</p>
          <div className="mt-5 flex items-center justify-between gap-3"><div><h2 className="font-semibold text-slate-950 dark:text-white">业务提示词</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">管理员可编辑的业务表达与追问策略。</p></div><span className="text-xs font-medium text-slate-600 dark:text-slate-300">{businessPromptLength} 字符</span></div>
          <label className="mt-4 block text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-business-prompt">业务提示词<textarea id="agent-business-prompt" name="system_prompt" className={`${agentFieldClass} min-h-56 resize-y leading-6`} value={values.system_prompt || ''} onChange={event => setValues(current => ({ ...current, system_prompt: event.target.value }))}/></label>
          <div className="mt-3 flex flex-wrap gap-2"><button type="button" className={agentSecondaryButtonClass} onClick={fillRecommended}>填充推荐模板</button><button type="button" className={agentSecondaryButtonClass} onClick={restoreRecommended}>恢复推荐模板</button></div>
        </AgentSectionCard>

        <AgentSectionCard>
          <details><summary className="cursor-pointer list-none"><div className="flex items-center justify-between gap-3"><div><h2 className="font-semibold text-slate-950 dark:text-white">平台安全提示词</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">只读，运行时强制附加，业务提示词无法覆盖。</p></div><span className="rounded-full border border-slate-200 px-2 py-1 text-xs font-semibold text-slate-700 dark:border-slate-600 dark:text-slate-200">展开查看</span></div></summary><textarea id="agent-platform-prompt" name="platform_prompt" aria-label="平台安全提示词（只读）" className={`${agentFieldClass} mt-4 min-h-44 resize-y leading-6`} readOnly value={preview?.platform_prompt || '正在加载…'}/></details>
        </AgentSectionCard>

        <AgentSectionCard>
          <details><summary className="cursor-pointer list-none"><div className="flex items-center justify-between gap-3"><div><h2 className="font-semibold text-slate-950 dark:text-white">最终有效提示词</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">由后端生成的只读预览，不在普通日志或 Trace 中展示。</p></div><span className="rounded-full border border-slate-200 px-2 py-1 text-xs font-semibold text-slate-700 dark:border-slate-600 dark:text-slate-200">按需展开</span></div></summary><textarea id="agent-effective-prompt" name="effective_prompt" aria-label="最终有效提示词（只读）" className={`${agentFieldClass} mt-4 min-h-52 resize-y leading-6`} readOnly value={preview?.effective_prompt || '正在加载…'}/></details>
        </AgentSectionCard>
      </div>

      <div className="space-y-4">
        <AgentSectionCard><h2 className="font-semibold text-slate-950 dark:text-white">运行策略</h2><div className="mt-4 space-y-4"><label className="block text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-trigger-mode">触发模式<select id="agent-trigger-mode" name="trigger_mode" className={agentFieldClass} value={values.trigger_mode || 'manual'} onChange={event => setValues(current => ({ ...current, trigger_mode: event.target.value as AgentSettings['trigger_mode'] }))}><option value="manual">手动生成</option><option value="incoming_draft">收到消息自动生成草稿</option></select></label><label className="block text-sm font-medium text-slate-800 dark:text-slate-100" htmlFor="agent-max-tool-rounds">最大工具轮次<input id="agent-max-tool-rounds" name="max_tool_rounds" className={agentFieldClass} type="number" min="0" max="3" value={values.max_tool_rounds || 0} onChange={event => setValues(current => ({ ...current, max_tool_rounds: Number(event.target.value) }))}/></label></div></AgentSectionCard>
        <AgentSectionCard><h2 className="font-semibold text-slate-950 dark:text-white">工具白名单</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">仅允许安全的只读商品情报能力。</p><div className="mt-4 space-y-3">{tools.map(tool => <label className="flex cursor-pointer items-center gap-2 text-sm font-medium text-slate-800 dark:text-slate-100" key={tool.value} htmlFor={`agent-tool-${tool.value}`}><input id={`agent-tool-${tool.value}`} name="allowed_tools" type="checkbox" checked={(values.allowed_tools || []).includes(tool.value)} onChange={() => toggle(tool.value)}/>{tool.label}</label>)}</div></AgentSectionCard>
        <button type="button" className={`${agentPrimaryButtonClass} w-full justify-center`} onClick={() => void submit()}><Save size={16}/>保存提示词与工具</button>{message && <p className="text-sm text-slate-600 dark:text-slate-300">{message}</p>}
      </div>
    </div>}
  </AgentPageShell>
}

export function AgentStatusPage() {
  const [range, setRange] = useState<MetricsRange>('24h')
  const [metrics, setMetrics] = useState<AgentMetrics | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    try { setMetrics(await getAgentMetrics(range)); setError(null) }
    catch (cause) { setError(getApiErrorMessage(cause, '无法加载运行状态')) }
  }, [range])
  useEffect(() => { void load() }, [load])
  const figures: Array<[string, string | number]> = [['Provider 调用', metrics?.provider_calls || 0], ['成功率', metrics?.provider_success_rate == null ? '-' : `${(metrics.provider_success_rate * 100).toFixed(1)}%`], ['Agent Run', metrics?.agent_runs || 0], ['Prompt Tokens', metrics?.prompt_tokens || 0], ['Completion Tokens', metrics?.completion_tokens || 0], ['Total Tokens', metrics?.total_tokens || 0], ['平均延迟', metrics?.average_latency_ms == null ? '-' : `${metrics.average_latency_ms} ms`], ['Tool Calls', metrics?.tool_calls || 0]]
  return <AgentPageShell><AgentPageHeader eyebrow="可观测性" title="AI Agent · 运行状态" description="DeepSeek、商品库健康状态和脱敏调用统计。" actions={<><label className="sr-only" htmlFor="agent-metrics-range">统计范围</label><select id="agent-metrics-range" name="metrics_range" className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800" value={range} onChange={event => setRange(event.target.value as MetricsRange)}>{['24h', '7d', '30d'].map(value => <option key={value}>{value}</option>)}</select><button type="button" className={agentSecondaryButtonClass} onClick={() => void load()}><RefreshCw size={15}/>刷新</button></>}/><AgentNotice error={error}/><div className="grid gap-4 lg:grid-cols-2"><AgentSectionCard><h2 className="font-semibold text-slate-950 dark:text-white">服务健康</h2><div className="mt-4 space-y-3 text-sm"><p className="flex items-center justify-between gap-3"><span className="text-slate-600 dark:text-slate-300">DeepSeek</span><AgentStatusTag value={metrics?.health.deepseek.status}/></p><p className="flex items-center justify-between gap-3"><span className="text-slate-600 dark:text-slate-300">商品库</span><AgentStatusTag value={metrics?.health.product_intelligence.status}/></p></div></AgentSectionCard><AgentSectionCard><h2 className="font-semibold text-slate-950 dark:text-white">配置快照</h2><dl className="mt-4 space-y-3 text-sm"><div className="flex justify-between gap-4"><dt className="text-slate-600 dark:text-slate-300">credential_version</dt><dd className="font-semibold">{metrics?.health.deepseek.credential_version ?? '-'}</dd></div><div className="flex justify-between gap-4"><dt className="text-slate-600 dark:text-slate-300">最近成功</dt><dd className="text-right font-semibold">{metrics?.last_success_at || '暂无'}</dd></div></dl></AgentSectionCard></div><div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{figures.map(([name, value]) => <AgentSectionCard className="p-4" key={name}><p className="text-xs font-medium text-slate-600 dark:text-slate-300">{name}</p><p className="mt-2 text-xl font-semibold text-slate-950 dark:text-white">{value}</p></AgentSectionCard>)}</div><AgentSectionCard className="mt-4"><h2 className="text-sm font-semibold text-slate-950 dark:text-white">调用趋势</h2><div className="mt-4 h-56"><ResponsiveContainer width="100%" height="100%" minWidth={0}><BarChart data={metrics?.buckets || []}><XAxis dataKey="start_at" hide/><Tooltip/><Bar dataKey="provider_calls" fill="#10b981" name="Provider 调用"/></BarChart></ResponsiveContainer></div></AgentSectionCard></AgentPageShell>
}

export function AgentLogsPage() {
  const [tab, setTab] = useState('runs')
  const [source, setSource] = useState('all')
  const [data, setData] = useState<LogPage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    try {
      if (tab === 'failures') {
        const items = await getAgentFailures()
        setData({ page: 1, page_size: items.length, total: items.length, items: items as unknown as Array<Record<string, unknown>> })
      } else {
        const path = tab === 'provider' ? 'provider-calls' : tab === 'tools' ? 'tool-calls' : 'runs'
        const sourceValue = source === 'all' ? '' : (tab === 'provider' ? (source === 'debug' ? 'debug_agent' : 'agent_completion') : (source === 'debug' ? 'debug_console' : 'message'))
        setData(await get<LogPage>(`/api/v1/admin/agent-observability/${path}?page=1&page_size=50${sourceValue ? `&source=${sourceValue}` : ''}`))
      }
      setError(null)
    } catch (cause) { setError(getApiErrorMessage(cause, '无法加载日志')) }
  }, [source, tab])
  useEffect(() => { void load() }, [load])
  const rows = data?.items || []
  const visibleColumns = tab === 'runs'
    ? ['created_at', 'run_source', 'status', 'model', 'credential_version', 'provider_call_count', 'tool_call_count', 'total_tokens']
    : tab === 'provider' ? ['started_at', 'request_type', 'model', 'success', 'http_status', 'latency_ms', 'total_tokens']
      : tab === 'tools' ? ['created_at', 'tool_name', 'success', 'latency_ms', 'error_code']
        : ['started_at', 'model', 'request_type', 'error_type', 'http_status', 'latency_ms']
  const labels: Record<string, string> = { created_at: '时间', started_at: '时间', run_source: '来源', request_type: '来源', status: '状态', success: '状态', model: '模型', credential_version: '凭据版本', provider_call_count: 'Provider', tool_call_count: 'Tool', total_tokens: 'Token', latency_ms: '耗时', http_status: 'HTTP', tool_name: '工具', error_code: '错误代码', error_type: '错误类型' }
  const details = (row: Record<string, unknown>) => Object.entries(row).filter(([key]) => !hiddenLogFields.has(key) && !visibleColumns.includes(key))
  const renderCell = (key: string, value: unknown) => {
    if (key === 'created_at' || key === 'started_at') return dateLabel(value)
    if (key === 'run_source' || key === 'request_type') return sourceLabel(value)
    if (key === 'status') return statusTag(value)
    if (key === 'success') return statusTag(value === true ? 'healthy' : 'failed')
    if (key === 'latency_ms') return value == null ? '-' : `${value} ms`
    return valueLabel(value)
  }
  return <AgentPageShell><AgentPageHeader eyebrow="审计视图" title="AI Agent · 调用日志" description="默认聚焦状态、来源、Token 与耗时；低优先级字段按需展开。" actions={<button type="button" className={agentSecondaryButtonClass} onClick={() => void load()}><RefreshCw size={15}/>刷新</button>}/><AgentNotice error={error}/><AgentSectionCard><div className="flex flex-wrap gap-2">{[['runs', 'Agent Run'], ['provider', 'Provider 调用'], ['tools', '工具调用'], ['failures', '失败记录']].map(([key, label]) => <button type="button" key={key} className={tab === key ? agentPrimaryButtonClass : agentSecondaryButtonClass} onClick={() => setTab(key)}>{label}</button>)}</div><div className="mt-3 flex flex-wrap gap-2 border-t border-slate-200 pt-3 dark:border-slate-700">{[['all', '全部'], ['message', '真实消息'], ['debug', '调试台']].map(([key, label]) => <button type="button" key={key} className={source === key ? 'rounded-full bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white dark:bg-slate-100 dark:text-slate-900' : 'rounded-full border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 dark:border-slate-600 dark:text-slate-200'} onClick={() => setSource(key)}>{label}</button>)}</div>{rows.length === 0 ? <p className="py-12 text-center text-sm text-slate-600 dark:text-slate-300">暂无调用记录</p> : <div className="mt-5 overflow-x-auto"><table className="w-full min-w-[920px] text-sm"><thead className="bg-slate-100/80 text-left text-xs font-semibold text-slate-700 dark:bg-slate-950/50 dark:text-slate-200"><tr>{visibleColumns.map(key => <th className="whitespace-nowrap px-3 py-3" key={key}>{labels[key] || key}</th>)}<th className="sticky right-0 bg-slate-100/80 px-3 py-3 dark:bg-slate-950">详情</th>{tab === 'runs' && <th className="sticky right-[72px] bg-slate-100/80 px-3 py-3 dark:bg-slate-950">操作</th>}</tr></thead><tbody>{rows.map((row, index) => <tr className="border-b border-slate-200/80 align-top hover:bg-slate-50 dark:border-slate-700/80 dark:hover:bg-slate-700/25" key={String(row.id || index)}>{visibleColumns.map(key => <td className="max-w-[180px] px-3 py-3 text-slate-700 dark:text-slate-200" key={key}><span className="block truncate" title={valueLabel(row[key])}>{renderCell(key, row[key])}</span></td>)}{tab === 'runs' && <td className="sticky right-[72px] bg-inherit px-3 py-3">{row.debug_session_id ? <button type="button" className="inline-flex items-center gap-1 whitespace-nowrap text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300" onClick={() => { window.location.href = `/admin/agent/debug?session_id=${encodeURIComponent(String(row.debug_session_id))}&run_id=${encodeURIComponent(String(row.id))}` }}>调试会话<ExternalLink size={13}/></button> : '-'}</td>}<td className="sticky right-0 bg-inherit px-3 py-3"><details><summary className="cursor-pointer text-xs font-semibold text-slate-700 dark:text-slate-200">查看</summary><dl className="mt-2 w-72 space-y-2 rounded-lg border border-slate-200 bg-white p-3 text-xs dark:border-slate-600 dark:bg-slate-800">{details(row).map(([key, value]) => <div key={key}><dt className="text-slate-600 dark:text-slate-300">{labels[key] || key}</dt><dd className="mt-0.5 break-words font-medium text-slate-900 dark:text-white">{valueLabel(value)}</dd></div>)}</dl></details></td></tr>)}</tbody></table></div>}</AgentSectionCard></AgentPageShell>
}

export function AgentProductsPage() {
  const [query, setQuery] = useState('')
  const [brand, setBrand] = useState('')
  const [category, setCategory] = useState('')
  const [categories, setCategories] = useState<Category[]>([])
  const [products, setProducts] = useState<Product[]>([])
  const [detail, setDetail] = useState<Product | null>(null)
  const [health, setHealth] = useState('检查中')
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { void get<Category[]>('/api/v1/product-intelligence/categories/tree').then(setCategories).catch(() => {}); void get<Record<string, unknown>>('/api/v1/product-intelligence/health').then(response => setHealth(String(response.status || 'healthy'))).catch(() => setHealth('unavailable')) }, [])
  const search = async () => { if (!query.trim()) { setError('请输入关键词'); return }; try { const response = await post<{ items: Product[] }>('/api/v1/product-intelligence/products/search', { query, brand: brand || undefined, category_id: category || undefined, page_size: 20, include_children: true }); setProducts(response.items); setError(null) } catch (cause) { setError(getApiErrorMessage(cause, '商品查询失败')) } }
  const open = async (id: string) => { try { setDetail(await get<Product>(`/api/v1/product-intelligence/products/${encodeURIComponent(id)}`)) } catch (cause) { setError(getApiErrorMessage(cause, '详情加载失败')) } }
  const categoryOptions = useMemo(() => flatten(categories), [categories])
  const detailRows: Array<[string, unknown]> = detail ? [['名称', detail.title], ['品牌', detail.brand], ['SKU', detail.sku], ['分类', detail.category_path], ['参考价格', detail.reference_price], ['系统记录数量', detail.reported_quantity], ['规格', detail.specification], ['更新时间', detail.updated_at], ['采集时间', detail.collected_at]] : []
  return <AgentPageShell><AgentPageHeader eyebrow="只读商品情报" title="AI Agent · 商品查询" description="参考价格与系统记录数量均需人工确认；此页面不写入商品或会话数据。"/><AgentNotice error={error}/><AgentSectionCard className="flex items-center justify-between gap-3"><span className="text-sm font-medium text-slate-700 dark:text-slate-200">商品服务</span><AgentStatusTag value={health}/></AgentSectionCard><AgentSectionCard><div className="grid gap-3 md:grid-cols-2 xl:grid-cols-[minmax(0,1fr)_220px_260px_auto]"><label className="sr-only" htmlFor="agent-product-query">关键词</label><input id="agent-product-query" name="query" className={`${agentFieldClass} mt-0`} value={query} placeholder="关键词" onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') void search() }}/><label className="sr-only" htmlFor="agent-product-brand">品牌</label><input id="agent-product-brand" name="brand" className={`${agentFieldClass} mt-0`} value={brand} placeholder="品牌（可选）" onChange={event => setBrand(event.target.value)}/><label className="sr-only" htmlFor="agent-product-category">类别</label><select id="agent-product-category" name="category_id" className={`${agentFieldClass} mt-0`} value={category} onChange={event => setCategory(event.target.value)}><option value="">全部类别</option>{categoryOptions.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select><button type="button" className={`${agentPrimaryButtonClass} justify-center`} onClick={() => void search()}><Search size={15}/>搜索</button></div>{products.length === 0 ? <p className="py-12 text-center text-sm text-slate-600 dark:text-slate-300">请输入关键词查询商品</p> : <div className="mt-5 overflow-auto"><table className="min-w-full text-sm"><thead><tr className="border-b border-slate-200 text-left text-xs text-slate-600 dark:border-slate-700 dark:text-slate-300">{['商品', '品牌', '参考价格', '系统记录数量', '更新时间', '操作'].map(label => <th key={label} className="p-3">{label}</th>)}</tr></thead><tbody>{products.map(product => <tr key={product.id} className="border-b border-slate-200 dark:border-slate-700"><td className="p-3 font-medium">{product.title}</td><td className="p-3">{product.brand || '-'}</td><td className="p-3">{String(product.reference_price ?? '-')}</td><td className="p-3">{String(product.reported_quantity ?? '-')}</td><td className="p-3">{product.updated_at || '-'}</td><td className="p-3"><button type="button" className="font-semibold text-emerald-700 hover:underline dark:text-emerald-300" onClick={() => void open(product.id)}>详情</button></td></tr>)}</tbody></table></div>}</AgentSectionCard>{detail && <div className="fixed inset-0 z-50 flex justify-end bg-black/50 p-3"><aside aria-label="商品详情" className="h-full w-full max-w-lg overflow-auto rounded-xl bg-white p-6 shadow-2xl dark:bg-slate-900"><button type="button" className="float-right text-sm font-semibold text-slate-600 hover:underline dark:text-slate-300" onClick={() => setDetail(null)}>关闭</button><h2 className="mb-4 text-xl font-semibold">商品详情</h2>{detail.image_url && <img src={detail.image_url} alt="商品图片" className="mb-4 max-h-40"/>}{detailRows.map(([name, value]) => <p className="border-b border-slate-200 py-2 text-sm dark:border-slate-700" key={name}><span className="text-slate-600 dark:text-slate-300">{name}</span>：{String(value ?? '-')}</p>)}</aside></div>}</AgentPageShell>
}

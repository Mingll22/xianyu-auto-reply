import { useCallback, useEffect, useMemo, useState } from 'react'
import { BarChart3, Bot, Eye, EyeOff, Gauge, KeyRound, Loader2, RefreshCw, Save, ShieldAlert, XCircle } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ButtonLoading } from '@/components/common/Loading'
import { getApiErrorMessage } from '@/utils/apiError'
import { useUIStore } from '@/store/uiStore'
import {
  type AgentHealthStatus,
  type AgentMetrics,
  type AgentProviderFailure,
  type AgentSettings,
  type MetricsRange,
  getAgentFailures,
  getAgentMetrics,
  getAgentSettings,
  testAgentSettings,
  updateAgentSettings,
} from '@/api/agent'

const TOOL_OPTIONS = [
  ['search_products', '查询商品'],
  ['get_product_detail', '商品详情'],
  ['list_product_categories', '商品分类'],
  ['search_products_by_category', '按分类查询'],
] as const

const HEALTH_LABEL: Record<AgentHealthStatus, string> = {
  healthy: '健康',
  degraded: '降级',
  unavailable: '不可用',
  unknown: '未检查',
  unconfigured: '未配置',
  disabled: '已关闭',
}

const HEALTH_CLASS: Record<AgentHealthStatus, string> = {
  healthy: 'bg-emerald-50 text-emerald-700 ring-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:ring-emerald-900',
  degraded: 'bg-amber-50 text-amber-700 ring-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:ring-amber-900',
  unavailable: 'bg-rose-50 text-rose-700 ring-rose-200 dark:bg-rose-950/40 dark:text-rose-300 dark:ring-rose-900',
  unknown: 'bg-slate-100 text-slate-600 ring-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:ring-slate-700',
  unconfigured: 'bg-slate-100 text-slate-600 ring-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:ring-slate-700',
  disabled: 'bg-slate-100 text-slate-600 ring-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:ring-slate-700',
}

const formatDateTime = (value: string | null) => value ? new Intl.DateTimeFormat(undefined, { dateStyle: 'short', timeStyle: 'medium' }).format(new Date(value)) : '—'
const formatRate = (value: number | null) => value == null ? '—' : `${(value * 100).toFixed(1)}%`
const number = (value: number) => new Intl.NumberFormat().format(value)

function HealthBadge({ status }: { status: AgentHealthStatus }) {
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${HEALTH_CLASS[status]}`}>{HEALTH_LABEL[status]}</span>
}

export function AgentSettingsCard() {
  const { addToast } = useUIStore()
  const [settings, setSettings] = useState<AgentSettings | null>(null)
  const [metrics, setMetrics] = useState<AgentMetrics | null>(null)
  const [failures, setFailures] = useState<AgentProviderFailure[]>([])
  const [range, setRange] = useState<MetricsRange>('24h')
  const [loading, setLoading] = useState(true)
  const [metricsLoading, setMetricsLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [showKey, setShowKey] = useState(false)
  const [loadError, setLoadError] = useState('')

  const loadConfiguration = useCallback(async () => {
    try {
      setLoading(true)
      setLoadError('')
      setSettings(await getAgentSettings())
    } catch (error) {
      setLoadError(getApiErrorMessage(error, '无法加载 Agent 配置'))
    } finally {
      setLoading(false)
    }
  }, [])

  const loadObservability = useCallback(async (nextRange: MetricsRange) => {
    try {
      setMetricsLoading(true)
      const [nextMetrics, nextFailures] = await Promise.all([getAgentMetrics(nextRange), getAgentFailures()])
      setMetrics(nextMetrics)
      setFailures(nextFailures)
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '无法加载 Agent 统计') })
    } finally {
      setMetricsLoading(false)
    }
  }, [addToast])

  useEffect(() => { void loadConfiguration() }, [loadConfiguration])
  useEffect(() => { void loadObservability(range) }, [loadObservability, range])

  const setField = <K extends keyof AgentSettings>(key: K, value: AgentSettings[K]) => {
    setSettings((current) => current ? { ...current, [key]: value } : current)
  }

  const save = async () => {
    if (!settings) return
    try {
      setSaving(true)
      const saved = await updateAgentSettings(settings)
      setSettings(saved)
      addToast({ type: 'success', message: 'Agent 配置已保存' })
      await loadObservability(range)
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '保存 Agent 配置失败') })
    } finally {
      setSaving(false)
    }
  }

  const testConnection = async () => {
    try {
      setTesting(true)
      const result = await testAgentSettings()
      addToast({ type: result.success ? 'success' : 'error', message: result.message || (result.success ? '连接测试成功' : '连接测试失败') })
      await loadObservability(range)
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '连接测试失败') })
    } finally {
      setTesting(false)
    }
  }

  const chartData = useMemo(() => metrics?.buckets.map((bucket) => ({
    ...bucket,
    label: range === '24h'
      ? new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' }).format(new Date(bucket.start_at))
      : new Intl.DateTimeFormat(undefined, { month: 'numeric', day: 'numeric' }).format(new Date(bucket.start_at)),
    success_rate_percent: bucket.provider_success_rate == null ? null : Number((bucket.provider_success_rate * 100).toFixed(1)),
  })) ?? [], [metrics, range])

  if (loading) {
    return <div className="vben-card"><div className="vben-card-body flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" />加载 AI Agent 配置…</div></div>
  }
  if (!settings) {
    return <div className="vben-card"><div className="vben-card-body text-sm text-rose-600">{loadError || '无法加载 AI Agent 配置'} <button onClick={() => void loadConfiguration()} className="ml-2 underline">重试</button></div></div>
  }

  const deepseekHealth = metrics?.health.deepseek
  const productHealth = metrics?.health.product_intelligence
  const serviceCards = [
    {
      name: 'DeepSeek',
      health: deepseekHealth,
      detailLabel: '凭据版本',
      detailValue: `v${settings.credential_version}`,
    },
    {
      name: '商品库',
      health: productHealth,
      detailLabel: '最近检查',
      detailValue: formatDateTime(productHealth?.checked_at ?? null),
    },
  ]
  return (
    <section className="space-y-4">
      <div className="vben-card">
        <div className="vben-card-header flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="vben-card-title"><Bot className="h-4 w-4" />AI Agent</h2>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">全局 DeepSeek 配置。全部已登录用户共享能力，只有管理员可读取 Key。</p>
          </div>
          <div className="flex gap-2">
            <button onClick={() => void testConnection()} disabled={testing || saving} className="btn-ios-secondary">
              {testing ? <ButtonLoading /> : <RefreshCw className="h-4 w-4" />}测试连接
            </button>
            <button onClick={() => void save()} disabled={saving || testing} className="btn-ios-primary">
              {saving ? <ButtonLoading /> : <Save className="h-4 w-4" />}保存配置
            </button>
          </div>
        </div>
        <div className="vben-card-body space-y-5">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            <label className="input-group">
              <span className="input-label">Agent 总开关</span>
              <button type="button" onClick={() => setField('enabled', !settings.enabled)} className={`flex h-11 items-center justify-between rounded-xl border px-3 text-sm ${settings.enabled ? 'border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/30 dark:text-emerald-300' : 'border-slate-200 bg-slate-50 text-slate-600 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300'}`}>
                <span>{settings.enabled ? '已启用' : '已关闭'}</span><span className={`h-5 w-9 rounded-full p-0.5 transition ${settings.enabled ? 'bg-emerald-500' : 'bg-slate-300 dark:bg-slate-600'}`}><span className={`block h-4 w-4 rounded-full bg-white shadow transition ${settings.enabled ? 'translate-x-4' : ''}`} /></span>
              </button>
            </label>
            <label className="input-group">
              <span className="input-label">Provider 预设</span>
              <input value="DeepSeek 官方（OpenAI Compatible）" readOnly className="input-ios cursor-not-allowed opacity-70" />
            </label>
            <label className="input-group">
              <span className="input-label">默认模型</span>
              <input value={settings.default_model} onChange={(event) => setField('default_model', event.target.value)} className="input-ios" placeholder="deepseek-v4-flash" />
            </label>
            <label className="input-group md:col-span-2">
              <span className="input-label">DeepSeek Key</span>
              <div className="relative"><KeyRound className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" /><input type={showKey ? 'text' : 'password'} autoComplete="off" value={settings.api_key} onChange={(event) => setField('api_key', event.target.value)} className="input-ios w-full pl-9 pr-10" placeholder="sk-..." /><button type="button" onClick={() => setShowKey((value) => !value)} className="absolute right-2 top-2 rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200" aria-label={showKey ? '隐藏 Key' : '显示 Key'}>{showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button></div>
            </label>
            <label className="input-group">
              <span className="input-label">Base URL</span>
              <input value={settings.base_url} onChange={(event) => setField('base_url', event.target.value)} className="input-ios" placeholder="https://api.deepseek.com" />
            </label>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
            <label className="input-group"><span className="input-label">回复模式</span><select value={settings.reply_mode} onChange={(event) => setField('reply_mode', event.target.value as AgentSettings['reply_mode'])} className="input-ios"><option value="draft">草稿待人工确认</option><option value="auto">低风险自动发送（后续 Runtime 接入）</option></select></label>
            <label className="input-group"><span className="input-label">最大工具轮数</span><input type="number" min="0" max="10" value={settings.max_tool_rounds} onChange={(event) => setField('max_tool_rounds', Number(event.target.value))} className="input-ios" /></label>
            <label className="input-group"><span className="input-label">请求超时（秒）</span><input type="number" min="5" max="120" value={settings.request_timeout_seconds} onChange={(event) => setField('request_timeout_seconds', Number(event.target.value))} className="input-ios" /></label>
            <label className="input-group"><span className="input-label">Reasoning Effort</span><select value={settings.reasoning_effort ?? 'medium'} onChange={(event) => setField('reasoning_effort', event.target.value as AgentSettings['reasoning_effort'])} className="input-ios"><option value="low">low</option><option value="medium">medium</option><option value="high">high</option></select></label>
          </div>

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1fr_1.35fr]">
            <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-700">
              <div className="flex items-center justify-between gap-3"><div><p className="text-sm font-medium text-slate-800 dark:text-slate-100">Thinking</p><p className="text-xs text-slate-500">自动回复默认关闭，降低延迟与不可预测输出。</p></div><button type="button" onClick={() => setField('thinking_enabled', !settings.thinking_enabled)} className={`rounded-lg px-3 py-1.5 text-xs font-medium ${settings.thinking_enabled ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'}`}>{settings.thinking_enabled ? '已开启' : '已关闭'}</button></div>
              <div className="mt-4 border-t border-slate-100 pt-3 dark:border-slate-800"><p className="text-sm font-medium text-slate-800 dark:text-slate-100">工具白名单</p><div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">{TOOL_OPTIONS.map(([tool, label]) => <label key={tool} className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300"><input type="checkbox" checked={settings.allowed_tools.includes(tool)} onChange={(event) => setField('allowed_tools', event.target.checked ? [...settings.allowed_tools, tool] : settings.allowed_tools.filter((item) => item !== tool))} />{label}</label>)}</div></div>
            </div>
            <label className="input-group"><span className="input-label">系统提示词</span><textarea value={settings.system_prompt} onChange={(event) => setField('system_prompt', event.target.value)} className="input-ios min-h-40 resize-y py-2.5" placeholder="定义 Agent 的回复原则、边界和风格。" /></label>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="vben-card xl:col-span-2"><div className="vben-card-header"><h2 className="vben-card-title"><Gauge className="h-4 w-4" />服务状态</h2></div><div className="vben-card-body grid grid-cols-1 gap-3 sm:grid-cols-2">
          {serviceCards.map((card) => <div key={card.name} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700"><div className="flex items-center justify-between"><span className="font-medium text-slate-800 dark:text-slate-100">{card.name}</span>{card.health ? <HealthBadge status={card.health.status} /> : <HealthBadge status="unknown" />}</div><dl className="mt-3 space-y-1 text-xs text-slate-500 dark:text-slate-400"><div className="flex justify-between gap-4"><dt>{card.detailLabel}</dt><dd>{card.detailValue}</dd></div><div className="flex justify-between gap-4"><dt>最近成功</dt><dd>{formatDateTime(card.health?.last_success_at ?? null)}</dd></div>{card.health?.error_message_summary && <div className="flex justify-between gap-4"><dt>最近错误</dt><dd className="text-rose-600">{card.health.error_message_summary}</dd></div>}</dl></div>)}
        </div></div>
        <div className="vben-card"><div className="vben-card-header"><h2 className="vben-card-title"><ShieldAlert className="h-4 w-4" />运行说明</h2></div><div className="vben-card-body space-y-2 text-sm text-slate-500 dark:text-slate-400"><p>未配置 Key 时不会发送模型请求，也不会回退旧账号级 AI Key。</p><p>当前仅提供配置、健康和调用日志；完整 Tool Loop 尚未接入。</p><p>Key 仅管理员接口返回，统计与失败记录不含 Prompt、响应或凭据。</p></div></div>
      </div>

      <div className="vben-card">
        <div className="vben-card-header flex flex-wrap items-center justify-between gap-3"><h2 className="vben-card-title"><BarChart3 className="h-4 w-4" />可观测性</h2><div className="flex rounded-lg bg-slate-100 p-1 dark:bg-slate-800">{([['24h', '24小时'], ['7d', '7天'], ['30d', '30天']] as const).map(([value, label]) => <button key={value} onClick={() => setRange(value)} className={`rounded-md px-3 py-1.5 text-xs font-medium ${range === value ? 'bg-white text-blue-600 shadow-sm dark:bg-slate-700 dark:text-blue-300' : 'text-slate-500 dark:text-slate-400'}`}>{label}</button>)}</div></div>
        <div className="vben-card-body space-y-5">
          {metricsLoading && <div className="flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" />刷新统计…</div>}
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
            {[["Provider 调用", metrics?.provider_calls ?? 0], ["Provider 成功率", formatRate(metrics?.provider_success_rate ?? null)], ["Agent Run", metrics?.agent_runs ?? 0], ["Prompt Tokens", number(metrics?.prompt_tokens ?? 0)], ["Completion Tokens", number(metrics?.completion_tokens ?? 0)], ["Total Tokens", number(metrics?.total_tokens ?? 0)], ["平均延迟", metrics?.average_latency_ms == null ? '—' : `${Math.round(metrics.average_latency_ms)}ms`], ["工具调用", metrics?.tool_calls ?? 0]].map(([label, value]) => <div key={String(label)} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700"><p className="text-xs text-slate-500 dark:text-slate-400">{label}</p><p className="mt-1 text-lg font-semibold text-slate-800 dark:text-slate-100">{value}</p></div>)}
          </div>
          {!metricsLoading && chartData.length > 0 && <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
            <div className="h-64 rounded-xl border border-slate-200 p-3 dark:border-slate-700"><p className="mb-2 text-sm font-medium text-slate-700 dark:text-slate-200">调用次数与成功率</p><ResponsiveContainer width="100%" height="90%"><BarChart data={chartData}><CartesianGrid strokeDasharray="3 3" stroke="#cbd5e1" opacity={0.45} /><XAxis dataKey="label" fontSize={11} /><YAxis yAxisId="count" fontSize={11} allowDecimals={false} /><YAxis yAxisId="rate" orientation="right" domain={[0, 100]} fontSize={11} /><Tooltip /><Legend /><Bar yAxisId="count" dataKey="provider_calls" name="调用" fill="#3b82f6" radius={[3, 3, 0, 0]} /><Line yAxisId="rate" type="monotone" dataKey="success_rate_percent" name="成功率(%)" stroke="#10b981" strokeWidth={2} dot={false} /></BarChart></ResponsiveContainer></div>
            <div className="h-64 rounded-xl border border-slate-200 p-3 dark:border-slate-700"><p className="mb-2 text-sm font-medium text-slate-700 dark:text-slate-200">Token 与平均延迟</p><ResponsiveContainer width="100%" height="90%"><LineChart data={chartData}><CartesianGrid strokeDasharray="3 3" stroke="#cbd5e1" opacity={0.45} /><XAxis dataKey="label" fontSize={11} /><YAxis yAxisId="tokens" fontSize={11} /><YAxis yAxisId="latency" orientation="right" fontSize={11} /><Tooltip /><Legend /><Line yAxisId="tokens" type="monotone" dataKey="prompt_tokens" name="Prompt" stroke="#8b5cf6" dot={false} /><Line yAxisId="tokens" type="monotone" dataKey="completion_tokens" name="Completion" stroke="#ec4899" dot={false} /><Line yAxisId="latency" type="monotone" dataKey="average_latency_ms" name="延迟(ms)" stroke="#f59e0b" dot={false} /></LineChart></ResponsiveContainer></div>
          </div>}
          {!metricsLoading && metrics?.provider_calls === 0 && <div className="rounded-xl border border-dashed border-slate-300 px-4 py-8 text-center text-sm text-slate-500 dark:border-slate-700 dark:text-slate-400">当前区间没有业务 Provider 调用。连接测试不会计入成功率和调用量。</div>}
        </div>
      </div>

      <div className="vben-card"><div className="vben-card-header"><h2 className="vben-card-title"><XCircle className="h-4 w-4" />最近失败</h2></div><div className="vben-card-body overflow-x-auto">{failures.length === 0 ? <p className="py-4 text-center text-sm text-slate-500">没有业务 Provider 失败记录。</p> : <table className="w-full min-w-[720px] text-left text-sm"><thead className="border-b border-slate-200 text-xs text-slate-500 dark:border-slate-700"><tr>{['时间', '模型', '错误类型', 'HTTP 状态', '耗时', '请求类型', '凭据版本'].map((label) => <th key={label} className="px-2 py-2 font-medium">{label}</th>)}</tr></thead><tbody>{failures.map((failure) => <tr key={failure.id} className="border-b border-slate-100 dark:border-slate-800"><td className="px-2 py-2">{formatDateTime(failure.started_at)}</td><td className="px-2 py-2">{failure.model}</td><td className="px-2 py-2">{failure.error_type || '—'}</td><td className="px-2 py-2">{failure.http_status ?? '—'}</td><td className="px-2 py-2">{failure.latency_ms == null ? '—' : `${failure.latency_ms}ms`}</td><td className="px-2 py-2">{failure.request_type}</td><td className="px-2 py-2">v{failure.credential_version}</td></tr>)}</tbody></table>}</div></div>
    </section>
  )
}

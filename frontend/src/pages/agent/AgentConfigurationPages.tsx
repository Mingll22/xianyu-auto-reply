import { useCallback, useEffect, useMemo, useState } from 'react'
import { AlertCircle, ArrowRight, CheckCircle2, Loader2, RefreshCw, Save, ShieldCheck } from 'lucide-react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import {
  getAgentCredentials,
  getAgentRuns,
  getAgentPromptPreview,
  getAgentSettings,
  getBusinessPromptTemplate,
  getPricingPolicy,
  getProductCatalogCategories,
  getProductCatalogHealth,
  getProductCatalogProduct,
  getProductCatalogProducts,
  getProductSources,
  updateAgentSettings,
  type AgentCredential,
  type AgentSettings,
  type PricingPolicy,
  type ProductCatalogHealth,
  type ProductSource,
} from '@/api/agent'
import { getApiErrorMessage } from '@/utils/apiError'
import { CredentialManager } from './AgentCredentialPage'
import { AgentPageHeader, AgentPageShell, AgentSectionCard, AgentStatusTag, SafeErrorPanel, agentFieldClass, agentPrimaryButtonClass, agentSecondaryButtonClass } from './AgentPageLayout'
import { ProductSourceManager } from './ProductSourceManager'

const PRODUCT_TOOLS = [
  ['product.list_categories', '读取商品分类'],
  ['product.search_products', '搜索真实商品'],
  ['product.get_product_detail', '读取商品详情'],
] as const

function useConfiguration() {
  const [settings, setSettings] = useState<AgentSettings | null>(null)
  const [credentials, setCredentials] = useState<AgentCredential[]>([])
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    try {
      const [nextSettings, nextCredentials] = await Promise.all([getAgentSettings(), getAgentCredentials()])
      setSettings(nextSettings); setCredentials(nextCredentials); setError(null)
    } catch (cause) { setError(getApiErrorMessage(cause, '当前用户配置加载失败')) }
  }, [])
  useEffect(() => { void load() }, [load])
  return { settings, credentials, error, load, setSettings }
}

export function AgentModelPage() {
  const state = useConfiguration()
  const [form, setForm] = useState({ base_url: '', default_model: '', temperature: 0.2, max_tokens: 1000 })
  const [message, setMessage] = useState<string | null>(null)
  useEffect(() => { if (state.settings) setForm({ base_url: state.settings.base_url, default_model: state.settings.default_model, temperature: state.settings.temperature, max_tokens: state.settings.max_tokens }) }, [state.settings])
  const save = async () => {
    try { state.setSettings(await updateAgentSettings({ ...form, enabled: false, trigger_mode: 'manual' })); setMessage('模型设置已保存；自动触发仍保持关闭。') }
    catch (cause) { setMessage(getApiErrorMessage(cause, '模型设置保存失败')) }
  }
  return <AgentPageShell><AgentPageHeader eyebrow="配置" title="模型与凭据" description="管理当前用户的 DeepSeek 模型和受保护 Credential；本页不会开启自动回复。" actions={<button type="button" className={agentSecondaryButtonClass} onClick={() => void state.load()}><RefreshCw size={15}/>刷新</button>}/>
    {state.error && <SafeErrorPanel title="配置加载未完成" detail={state.error} code="agent_model_load_failed"/>}
    {state.settings && <AgentSectionCard><div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="font-semibold">模型运行设置</h2><p className="mt-1 text-sm text-slate-500">Provider 固定为 DeepSeek；运行仅允许手动调试。</p></div><AgentStatusTag value={state.settings.enabled ? 'error' : 'disabled'}/></div><div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-4"><label className="text-sm font-medium">Provider Base URL<input className={agentFieldClass} value={form.base_url} onChange={event => setForm(value => ({...value, base_url:event.target.value}))}/></label><label className="text-sm font-medium">模型<input className={agentFieldClass} value={form.default_model} onChange={event => setForm(value => ({...value, default_model:event.target.value}))}/></label><label className="text-sm font-medium">Temperature<input className={agentFieldClass} type="number" min="0" max="2" step="0.1" value={form.temperature} onChange={event => setForm(value => ({...value, temperature:Number(event.target.value)}))}/></label><label className="text-sm font-medium">Max tokens<input className={agentFieldClass} type="number" min="1" value={form.max_tokens} onChange={event => setForm(value => ({...value, max_tokens:Number(event.target.value)}))}/></label></div><div className="mt-4 flex items-center gap-3"><button type="button" className={agentPrimaryButtonClass} onClick={() => void save()}><Save size={16}/>保存模型设置</button>{message && <p className="text-sm text-slate-600 dark:text-slate-300">{message}</p>}</div></AgentSectionCard>}
    <CredentialManager/>
  </AgentPageShell>
}

export function AgentReplyPolicyPage() {
  const state = useConfiguration()
  const [template, setTemplate] = useState('')
  const [promptHash, setPromptHash] = useState('')
  const [prompt, setPrompt] = useState('')
  const [allowedTools, setAllowedTools] = useState<string[]>([])
  const [maxRounds, setMaxRounds] = useState(3)
  const [maxProducts, setMaxProducts] = useState(3)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  useEffect(() => { void Promise.all([getBusinessPromptTemplate(), getAgentPromptPreview()]).then(([result, preview]) => { setTemplate(result.template); setPromptHash(preview.effective_prompt_hash) }).catch(() => undefined) }, [])
  useEffect(() => { if (!state.settings) return; setPrompt(state.settings.system_prompt); setAllowedTools(state.settings.allowed_tools.filter(name => name.startsWith('product.'))); setMaxRounds(state.settings.max_tool_rounds || 3); setMaxProducts(state.settings.max_grounded_products || 3) }, [state.settings])
  const save = async () => {
    try { setSaving(true); const next = await updateAgentSettings({ system_prompt: prompt, allowed_tools: allowedTools, max_tool_rounds:maxRounds, max_grounded_products:maxProducts, enabled:false, trigger_mode:'manual' }); state.setSettings(next); const preview = await getAgentPromptPreview(); setPromptHash(preview.effective_prompt_hash); setMessage(`已保存业务 Prompt v${next.prompt_version}；自动触发保持关闭。`) }
    catch (cause) { setMessage(getApiErrorMessage(cause, '回复策略保存失败')) }
    finally { setSaving(false) }
  }
  const toggle = (name:string) => setAllowedTools(current => current.includes(name) ? current.filter(item => item !== name) : [...current, name])
  return <AgentPageShell><AgentPageHeader eyebrow="配置" title="回复策略" description="业务语气、事实约束与手动运行策略；平台安全 Prompt 仅在服务端组合。"/>
    {state.error && <SafeErrorPanel title="策略加载未完成" detail={state.error} code="agent_policy_load_failed"/>}
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1.35fr)_360px]"><AgentSectionCard><div className="flex items-start justify-between gap-3"><div><h2 className="font-semibold">业务 Prompt</h2><p className="mt-1 text-sm text-slate-500">浏览器 reload 后仍从当前用户配置读取。</p></div><span className="text-xs text-slate-500">{prompt.length} 字符</span></div><textarea aria-label="业务 Prompt" className={`${agentFieldClass} mt-4 min-h-[520px] resize-y leading-6`} value={prompt} onChange={event => setPrompt(event.target.value)}/><button type="button" className={`${agentSecondaryButtonClass} mt-3`} disabled={!template} onClick={() => setPrompt(template)}><ShieldCheck size={16}/>使用客户问答推荐模板</button></AgentSectionCard><div className="space-y-4"><AgentSectionCard><h2 className="font-semibold">运行行为</h2><dl className="mt-3 grid gap-3 text-sm"><div><dt className="text-slate-500">Agent 状态</dt><dd className="font-semibold">停用（固定）</dd></div><div><dt className="text-slate-500">触发方式</dt><dd className="font-semibold">手动调试（固定）</dd></div></dl><label className="mt-4 block text-sm font-medium">最大工具轮次<input className={agentFieldClass} type="number" min="2" max="3" value={maxRounds} onChange={event => setMaxRounds(Number(event.target.value))}/></label><label className="mt-4 block text-sm font-medium">商品展示上限<input className={agentFieldClass} type="number" min="1" max="3" value={maxProducts} onChange={event => setMaxProducts(Number(event.target.value))}/></label></AgentSectionCard><AgentSectionCard><h2 className="font-semibold">商品工具授权</h2><p className="mt-1 text-xs text-slate-500">报价工具由独立价格策略控制；当前页不能绕过。</p>{PRODUCT_TOOLS.map(([name,label]) => <label className="mt-3 flex gap-2 text-sm" key={name}><input type="checkbox" checked={allowedTools.includes(name)} onChange={() => toggle(name)}/><span><span className="block font-medium">{label}</span><code className="text-xs text-slate-500">{name}</code></span></label>)}</AgentSectionCard><AgentSectionCard><h2 className="font-semibold">安全摘要</h2><p className="mt-2 break-all font-mono text-xs text-slate-500">Prompt hash: {promptHash || '加载中'}</p><p className="mt-2 text-xs text-slate-500">普通 API 不返回完整 effective platform prompt。</p></AgentSectionCard></div></div><div className="flex items-center gap-3"><button type="button" className={agentPrimaryButtonClass} onClick={() => void save()} disabled={saving || !prompt.trim()}>{saving ? <Loader2 className="animate-spin" size={16}/> : <Save size={16}/>}保存回复策略</button>{message && <p className="text-sm text-slate-600 dark:text-slate-300">{message}</p>}</div>
  </AgentPageShell>
}

export function AgentProductSourcesPage() { return <AgentPageShell><AgentPageHeader eyebrow="商品能力" title="商品数据源" description="为当前用户声明式映射并测试真实库存服务；不会创建通用 HTTP Tool。"/><ProductSourceManager/></AgentPageShell> }

export function AgentPricingPage() {
  const [policy, setPolicy] = useState<PricingPolicy | null | undefined>(undefined)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { void getPricingPolicy().then(setPolicy).catch(cause => setError(getApiErrorMessage(cause, '价格策略状态加载失败'))) }, [])
  return <AgentPageShell><AgentPageHeader eyebrow="商品能力" title="价格策略" description="公开报价必须经过服务端 Quote Guard；没有已确认业务参数时保持禁用。"/>{error && <SafeErrorPanel title="价格策略加载未完成" detail={error} code="pricing_policy_load_failed"/>}<AgentSectionCard><div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="font-semibold">自动报价待业务参数确认</h2><p className="mt-2 max-w-3xl text-sm leading-6 text-slate-600 dark:text-slate-300">当前没有用户确认的最低毛利率、最低绝对利润、报价阶段目标、TTL 与价格新鲜度。系统不会发明参数，也不会把库存字段解释成公开售价。</p></div><AgentStatusTag value={policy?.enabled ? 'enabled' : 'disabled'}/></div><div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-100"><p className="font-semibold">WAITING_FOR_BUSINESS_POLICY</p><p className="mt-1">询价统一回复“价格需要进一步确认”；`pricing.propose_quote` 不授权。</p></div>{policy && <p className="mt-4 text-xs text-slate-500">已存在策略版本 v{policy.version}，当前状态：{policy.enabled ? '启用' : '禁用'}。本任务未改写其业务参数。</p>}</AgentSectionCard></AgentPageShell>
}

type LiveChecks = { health:ProductCatalogHealth|null; categories:boolean; search:boolean; detail:boolean }
export function CustomerReadinessOverviewPage() {
  const navigate = useNavigate()
  const state = useConfiguration()
  const [sources, setSources] = useState<ProductSource[]>([])
  const [recentRuns, setRecentRuns] = useState<{total:number; latestStatus:string|null}>({total:0,latestStatus:null})
  const [policy, setPolicy] = useState<PricingPolicy | null>(null)
  const [checks, setChecks] = useState<LiveChecks>({health:null,categories:false,search:false,detail:false})
  const [checking, setChecking] = useState(false)
  const verify = useCallback(async () => {
    try { setChecking(true); const [health,categories,page] = await Promise.all([getProductCatalogHealth(), getProductCatalogCategories(), getProductCatalogProducts({ limit:1, offset:0, include_children:true })]); const detail = page.items[0] ? await getProductCatalogProduct(page.items[0].product_id) : null; setChecks({health,categories:categories.items.length > 0,search:page.total > 0,detail:Boolean(detail)}) }
    catch { setChecks({health:null,categories:false,search:false,detail:false}) }
    finally { setChecking(false) }
  }, [])
  useEffect(() => { void Promise.all([getProductSources(),getAgentRuns(),getPricingPolicy()]).then(([nextSources,nextRuns,nextPolicy]) => { setSources(nextSources); setRecentRuns({total:nextRuns.total,latestStatus:nextRuns.items[0]?.status || null}); setPolicy(nextPolicy) }).catch(() => undefined); void verify() }, [verify])
  const activeCredential = state.credentials.find(item => item.active)
  const activeSource = sources.find(item => item.active)
  const toolsReady = PRODUCT_TOOLS.every(([name]) => state.settings?.allowed_tools.includes(name)) && !state.settings?.allowed_tools.includes('pricing.propose_quote')
  const ready = Boolean(activeCredential?.enabled && activeCredential.last_test_status === 'healthy' && state.settings?.system_prompt.trim() && activeSource?.enabled && checks.health && checks.categories && checks.search && checks.detail && toolsReady && state.settings.enabled === false && state.settings.trigger_mode === 'manual')
  const items = useMemo(() => [
    ['Credential', activeCredential?.last_test_status === 'healthy', activeCredential ? `${activeCredential.name} · ${activeCredential.last_test_status}` : '未激活', '/admin/agent/model'],
    ['业务 Prompt', Boolean(state.settings?.system_prompt.trim()), state.settings?.system_prompt.trim() ? `已保存 · v${state.settings.prompt_version}` : '为空', '/admin/agent/reply-policy'],
    ['商品源', Boolean(activeSource?.enabled && checks.health), activeSource?.name || '未激活', '/admin/agent/product-sources'],
    ['分类测试', checks.categories, checks.categories ? '真实分类可用' : '未通过', '/admin/agent/product-sources'],
    ['搜索测试', checks.search, checks.search ? '真实搜索可用' : '未通过', '/admin/agent/products'],
    ['详情测试', checks.detail, checks.detail ? '真实详情可用' : '未通过', '/admin/agent/products'],
    ['商品工具授权', toolsReady, toolsReady ? '3/3 product.*' : `${state.settings?.allowed_tools.filter(name => name.startsWith('product.')).length || 0}/3`, '/admin/agent/reply-policy'],
    ['价格策略', Boolean(policy?.enabled), policy?.enabled ? '安全报价已启用' : '自动报价待业务参数确认', '/admin/agent/pricing'],
    ['Debug 最近验收', recentRuns.latestStatus === 'generated', recentRuns.total ? `${recentRuns.total} 次 Run · 最近${recentRuns.latestStatus === 'generated' ? '已生成' : '未通过'}` : '尚无 Run', '/admin/agent/debug'],
    ['自动触发状态', state.settings?.enabled === false && state.settings.trigger_mode === 'manual', '关闭 · manual', '/admin/agent/reply-policy'],
  ] as const, [activeCredential,activeSource,checks,policy,recentRuns,state.settings,toolsReady])
  return <AgentPageShell><AgentPageHeader eyebrow="总览" title="Agent 总览" description="当前用户的真实商品问答就绪中心；就绪不代表自动发送。" actions={<button type="button" className={agentSecondaryButtonClass} onClick={() => void verify()} disabled={checking}><RefreshCw className={checking ? 'animate-spin' : ''} size={15}/>重新验证</button>}/><AgentSectionCard className={ready ? 'border-emerald-300 bg-emerald-50/60 dark:border-emerald-900 dark:bg-emerald-950/20' : ''}><div className="flex items-center gap-3">{ready ? <CheckCircle2 className="text-emerald-600" size={28}/> : <AlertCircle className="text-amber-600" size={28}/>}<div><h2 className="text-lg font-semibold">{ready ? '监督式用户问答：已就绪' : '监督式用户问答：配置中'}</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">商品问答与调试可独立就绪；自动报价和自动发送分别保持 fail-closed。</p></div></div></AgentSectionCard><div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">{items.map(([label,ok,detail,to]) => <AgentSectionCard className="p-4" key={label}><div className="flex items-center justify-between gap-2"><p className="text-sm font-semibold">{label}</p><AgentStatusTag value={ok ? 'healthy' : label === '价格策略' ? 'disabled' : 'unconfigured'}/></div><p className="mt-2 min-h-10 text-xs leading-5 text-slate-500">{detail}</p><button type="button" className="mt-2 text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300" onClick={() => navigate(to)}>打开配置 <ArrowRight className="inline" size={13}/></button></AgentSectionCard>)}</div></AgentPageShell>
}

export function AgentConfigRedirect() {
  const section = new URLSearchParams(useLocation().search).get('section')
  const target = section === 'prompt' ? '/admin/agent/reply-policy' : section === 'product' ? '/admin/agent/product-sources' : section === 'pricing' ? '/admin/agent/pricing' : '/admin/agent/model'
  return <Navigate to={target} replace/>
}

import { useCallback, useEffect, useState } from 'react'
import { Plus, Power, RefreshCw, Save, TestTube2, Trash2, X } from 'lucide-react'
import { activateProductSource, createProductSource, deleteProductSource, disableProductSource, enableProductSource, getProductSources, testProductSource, updateProductSource, type ProductSource, type ProductSourceInput, type ProductSourceTestResult } from '@/api/agent'
import { getApiErrorMessage } from '@/utils/apiError'
import { AgentSectionCard, AgentStatusTag, SafeErrorPanel, agentFieldClass, agentPrimaryButtonClass, agentSecondaryButtonClass } from './AgentPageLayout'

type Capability = 'categories' | 'search' | 'detail'
type ParameterMapping = Record<Capability, Record<string, string>>
type ResponseMapping = Record<Capability, { items_path: string; children_path?: string; total_path?: string; limit_path?: string; offset_path?: string; has_more_path?: string; fields: Record<string, string> }>

const parameterKeys: Record<Capability, string[]> = {
  categories: [],
  search: ['query', 'category_re', 'brand', 'usercode', 'fullname', 'category_id', 'include_children', 'only_in_stock', 'only_updated', 'updated_after', 'sort', 'limit', 'offset'],
  detail: ['product_id'],
}
const safeFields: Record<Capability, string[]> = {
  categories: ['category_id', 'name', 'path', 'parent_id', 'level'],
  search: ['product_id', 'title', 'brand', 'model', 'sku', 'model_or_sku', 'category_id', 'category_name', 'category_path', 'specification', 'description', 'image_available', 'availability_state', 'updated_at'],
  detail: ['product_id', 'title', 'brand', 'model', 'sku', 'model_or_sku', 'category_id', 'category_name', 'category_path', 'specification', 'description', 'image_available', 'availability_state', 'updated_at'],
}
const defaultParameters: ParameterMapping = {
  categories: {},
  search: { query: 'q', category_re: 'category_re', brand: 'brand', usercode: 'usercode', fullname: 'fullname', category_id: 'category_typeid', include_children: 'include_children', only_in_stock: 'only_in_stock', only_updated: 'only_updated', updated_after: 'updated_after', sort: 'sort', limit: 'limit', offset: 'offset' },
  detail: { product_id: 'product_id' },
}
const defaultResponseMapping: ResponseMapping = {
  categories: { items_path: 'items', children_path: 'children', fields: { category_id: 'typeid', name: 'text', path: 'path', parent_id: 'partypeid', level: 'level' } },
  search: { items_path: 'items', total_path: 'total', limit_path: 'limit', offset_path: 'offset', has_more_path: 'has_next', fields: { product_id: 'id', title: 'fullname', brand: 'brandname', sku: 'usercode', model_or_sku: 'usercode', category_id: 'typeid', category_path: 'matched_category_path_display', specification: 'standard', image_available: 'pic_url', availability_state: 'qty', updated_at: 'modifiedtime_iso' } },
  detail: { items_path: '', fields: { product_id: 'id', title: 'fullname', brand: 'brandname', sku: 'usercode', model_or_sku: 'usercode', category_id: 'typeid', category_path: 'matched_category_path_display', specification: 'standard', image_available: 'pic_url', availability_state: 'qty', updated_at: 'modifiedtime_iso' } },
}
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T
const blank = (): ProductSourceInput => ({ name: '真实库存商品库', source_type: 'http_product_v1', base_url: 'http://host.docker.internal:18080', enabled: false, categories_endpoint: '/api/categories/tree', search_endpoint: '/api/products', detail_endpoint: '/api/products/{product_id}', parameter_mapping_json: clone(defaultParameters), response_mapping_json: clone(defaultResponseMapping), protected_price_mapping_json: { cost_price: 'recprice' }, authentication_type: 'none', credential_reference: null, timeout_seconds: 8 })

export function ProductSourceManager() {
  const [items, setItems] = useState<ProductSource[]>([])
  const [editing, setEditing] = useState<ProductSource | null | 'new'>(null)
  const [form, setForm] = useState<ProductSourceInput>(blank)
  const [parameters, setParameters] = useState<ParameterMapping>(clone(defaultParameters))
  const [responses, setResponses] = useState<ResponseMapping>(clone(defaultResponseMapping))
  const [protectedPrices, setProtectedPrices] = useState<Record<string, string>>({ cost_price: 'recprice' })
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [result, setResult] = useState<ProductSourceTestResult | null>(null)
  const [probeQuery, setProbeQuery] = useState('V3')
  const [probeProductId, setProbeProductId] = useState('')
  const load = useCallback(async () => { try { setItems(await getProductSources()); setError(null) } catch (cause) { setError(getApiErrorMessage(cause, '无法读取商品数据源')) } }, [])
  useEffect(() => { void load() }, [load])

  const open = (item?: ProductSource) => {
    const next = item ? { name: item.name, source_type: 'http_product_v1' as const, base_url: item.base_url, enabled: item.enabled, categories_endpoint: item.categories_endpoint, search_endpoint: item.search_endpoint, detail_endpoint: item.detail_endpoint, parameter_mapping_json: item.parameter_mapping_json, response_mapping_json: item.response_mapping_json, protected_price_mapping_json: item.protected_price_mapping_json || {}, authentication_type: item.authentication_type, credential_reference: null, timeout_seconds: item.timeout_seconds } : blank()
    setForm(next)
    setParameters(clone(next.parameter_mapping_json) as ParameterMapping)
    setResponses(clone(next.response_mapping_json) as ResponseMapping)
    setProtectedPrices(clone(next.protected_price_mapping_json || {}) as Record<string, string>)
    setResult(null)
    setEditing(item || 'new')
  }
  const save = async () => {
    try {
      const compactResponses = Object.fromEntries(
        Object.entries(responses).map(([capability, mapping]) => [
          capability,
          {
            ...mapping,
            fields: Object.fromEntries(
              Object.entries(mapping.fields).filter(([, path]) => path.trim().length > 0),
            ),
          },
        ]),
      ) as ResponseMapping
      const payload = { ...form, parameter_mapping_json: parameters, response_mapping_json: compactResponses, protected_price_mapping_json: protectedPrices }
      if (editing === 'new') await createProductSource(payload)
      else if (editing) await updateProductSource(editing.id, payload)
      setEditing(null); setNotice('数据源已保存；默认不会自动启用或激活。'); await load()
    } catch (cause) { setError(getApiErrorMessage(cause, '保存失败；请检查 Endpoint 与安全字段映射。')) }
  }
  const test = async (source: ProductSource, capability: 'connection' | Capability | 'protected_price') => {
    try { const next = await testProductSource(source.id, capability, { query: probeQuery, product_id: probeProductId || undefined }); setResult(next); const firstId = next.sample[0]?.product_id; if (capability === 'search' && typeof firstId === 'string') setProbeProductId(firstId); setNotice(next.success ? `${capability} 测试成功，返回安全样例。` : `测试失败：${next.error_code || 'source_unavailable'}`); await load() }
    catch (cause) { setError(getApiErrorMessage(cause, '测试失败')) }
  }
  const action = async (kind: 'activate' | 'toggle' | 'delete', source: ProductSource) => {
    try {
      if (kind === 'activate') await activateProductSource(source.id)
      else if (kind === 'toggle') source.enabled ? await disableProductSource(source.id) : await enableProductSource(source.id)
      else { if (!window.confirm('删除该数据源？激活状态必须先解除。')) return; await deleteProductSource(source.id) }
      await load()
    } catch (cause) { setError(getApiErrorMessage(cause, '操作未完成')) }
  }
  const setParameter = (capability: Capability, key: string, value: string) => setParameters(current => ({ ...current, [capability]: { ...current[capability], [key]: value } }))
  const setField = (capability: Capability, key: string, value: string) => setResponses(current => ({ ...current, [capability]: { ...current[capability], fields: { ...current[capability].fields, [key]: value } } }))

  return <div className="space-y-4">
    <AgentSectionCard className="overflow-hidden p-0">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 p-5 dark:border-slate-700"><div><h2 className="font-semibold text-slate-950 dark:text-white">商品数据源</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">仅当前平台用户可管理。固定映射三个 product.* 工具；配置不等于启用或激活。</p><p className="mt-1 text-xs text-amber-700 dark:text-amber-300">当前库存服务的 recprice 已确认为成本类字段，仅进入受保护映射。</p></div><div className="flex gap-2"><button type="button" className={agentSecondaryButtonClass} onClick={() => void load()}><RefreshCw size={15}/>刷新</button><button type="button" className={agentPrimaryButtonClass} onClick={() => open()}><Plus size={16}/>新增数据源</button></div></div>
      {error && <div className="p-5 pb-0"><SafeErrorPanel title="商品数据源操作未完成" detail={error} code="product_source_request_failed"/></div>}
      {notice && <p className="mx-5 mt-4 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-900 dark:bg-emerald-950/35 dark:text-emerald-100">{notice}</p>}
      <div className="grid gap-3 border-b border-slate-200 p-5 md:grid-cols-2 dark:border-slate-700"><label className="text-sm font-medium">搜索测试关键词<input className={agentFieldClass} value={probeQuery} onChange={event => setProbeQuery(event.target.value)} placeholder="例如 V3"/></label><label className="text-sm font-medium">详情测试 Product ID<input className={agentFieldClass} value={probeProductId} onChange={event => setProbeProductId(event.target.value)} placeholder="先执行搜索测试自动带入"/></label></div><div className="overflow-x-auto"><table className="w-full min-w-[980px] text-sm"><thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-950/35 dark:text-slate-300"><tr>{['名称', '状态', '当前来源', '版本', '最近测试', '操作'].map(label => <th className="px-5 py-3 font-semibold" key={label}>{label}</th>)}</tr></thead><tbody>{items.map(source => <tr className="border-t border-slate-100 dark:border-slate-700/80" key={source.id}><td className="px-5 py-4"><p className="font-semibold">{source.name}</p><p className="mt-1 text-xs text-slate-500">HTTP Product v1 · 认证：{source.authentication_type === 'none' ? '无' : source.credential_configured ? '引用已配置' : '引用缺失'}</p></td><td className="px-5 py-4"><AgentStatusTag value={source.enabled ? 'enabled' : 'disabled'}/></td><td className="px-5 py-4">{source.active ? <span className="rounded-full bg-emerald-100 px-2 py-1 text-xs font-semibold text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200">当前生效</span> : '—'}</td><td className="px-5 py-4">v{source.version}</td><td className="px-5 py-4 text-xs">{source.last_test_status || '未测试'}{source.last_test_error_code ? ` · ${source.last_test_error_code}` : ''}</td><td className="px-5 py-4"><div className="flex flex-wrap gap-2 text-xs font-semibold"><button type="button" className="text-emerald-700 hover:underline" onClick={() => void action('activate', source)}>激活</button><button type="button" onClick={() => open(source)}>编辑</button><button type="button" onClick={() => void test(source, 'connection')}><TestTube2 className="mr-1 inline" size={13}/>连接</button><button type="button" onClick={() => void test(source, 'categories')}>分类</button><button type="button" onClick={() => void test(source, 'search')}>搜索</button><button type="button" disabled={!probeProductId} onClick={() => void test(source, 'detail')}>详情</button><button type="button" disabled={!probeProductId} onClick={() => void test(source, 'protected_price')}>价格映射</button><button type="button" onClick={() => void action('toggle', source)}><Power className="mr-1 inline" size={13}/>{source.enabled ? '停用' : '启用'}</button><button type="button" className="text-rose-700 hover:underline" onClick={() => void action('delete', source)}><Trash2 className="mr-1 inline" size={13}/>删除</button></div></td></tr>)}{items.length === 0 && <tr><td colSpan={6} className="p-8 text-center text-sm text-slate-500">暂无数据源。新增配置后仍须显式启用、激活并授权工具。</td></tr>}</tbody></table></div>
    </AgentSectionCard>
    {result && <AgentSectionCard><h3 className="font-semibold">最近测试结果</h3><p className="mt-2 text-sm">{result.success ? '成功' : '失败'} · {result.latency_ms} ms · {result.result_count} 条 · {result.error_code || '无安全错误码'}</p><pre className="mt-3 max-h-48 overflow-auto rounded-lg bg-slate-950 p-3 text-xs text-slate-100">{JSON.stringify(result.sample, null, 2)}</pre></AgentSectionCard>}
    {editing && <div className="fixed inset-0 z-50 flex justify-end bg-slate-950/45" role="dialog" aria-modal="true"><aside className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950"><header className="flex items-start justify-between border-b border-slate-200 p-5 dark:border-slate-800"><div><p className="text-xs font-semibold uppercase tracking-wide text-emerald-700">当前平台用户</p><h3 className="mt-1 text-lg font-semibold">{editing === 'new' ? '新增数据源' : '编辑数据源'}</h3></div><button type="button" className="rounded-lg p-2 hover:bg-slate-100" onClick={() => setEditing(null)} aria-label="关闭"><X size={18}/></button></header><div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5">
      <section><h4 className="font-semibold">1. 基本信息与认证</h4><div className="mt-3 grid gap-4 md:grid-cols-2"><label className="text-sm font-medium">名称<input className={agentFieldClass} value={form.name} onChange={e => setForm(v => ({ ...v, name: e.target.value }))}/></label><label className="text-sm font-medium">Base URL<input className={agentFieldClass} value={form.base_url} onChange={e => setForm(v => ({ ...v, base_url: e.target.value }))} placeholder="https://catalog.example"/></label><label className="text-sm font-medium">认证<select className={agentFieldClass} value={form.authentication_type} onChange={e => setForm(v => ({ ...v, authentication_type: e.target.value as ProductSourceInput['authentication_type'] }))}><option value="none">无</option><option value="bearer_token_reference">Bearer token 引用</option><option value="api_key_header_reference">API key header 引用</option></select></label>{form.authentication_type !== 'none' && <label className="text-sm font-medium">受保护凭据引用<input className={agentFieldClass} value={form.credential_reference || ''} onChange={e => setForm(v => ({ ...v, credential_reference: e.target.value || null }))} placeholder="部署配置中的引用名称"/><span className="mt-1 block text-xs font-normal text-slate-500">编辑时只显示配置状态，绝不回显 secret。</span></label>}<label className="text-sm font-medium">超时（秒）<input className={agentFieldClass} type="number" min="1" max="30" value={form.timeout_seconds} onChange={e => setForm(v => ({ ...v, timeout_seconds: Number(e.target.value) }))}/></label></div></section>
      <section><h4 className="font-semibold">2. 固定 GET Endpoint</h4><div className="mt-3 grid gap-3 md:grid-cols-3"><label className="text-sm font-medium">分类路径<input className={agentFieldClass} value={form.categories_endpoint} onChange={e => setForm(v => ({ ...v, categories_endpoint: e.target.value }))}/></label><label className="text-sm font-medium">搜索路径<input className={agentFieldClass} value={form.search_endpoint} onChange={e => setForm(v => ({ ...v, search_endpoint: e.target.value }))}/></label><label className="text-sm font-medium">详情路径<input className={agentFieldClass} value={form.detail_endpoint} onChange={e => setForm(v => ({ ...v, detail_endpoint: e.target.value }))}/></label></div></section>
      <section><h4 className="font-semibold">3. 参数映射</h4><p className="mt-1 text-xs text-slate-500">仅系统定义输入键可映射到 query/path 参数；不会映射 Header。</p>{(Object.keys(parameterKeys) as Capability[]).map(capability => <div className="mt-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700" key={capability}><p className="text-sm font-semibold">{capability}</p><div className="mt-2 grid gap-2 md:grid-cols-2">{parameterKeys[capability].map(key => <label className="text-xs" key={key}>{key}<input className={agentFieldClass} value={parameters[capability]?.[key] || ''} onChange={e => setParameter(capability, key, e.target.value)}/></label>)}</div></div>)}</section>
      <section><h4 className="font-semibold">4. 安全响应字段映射</h4><p className="mt-1 text-xs text-slate-500">目标字段由系统白名单固定；价格、成本、供应商、原始响应和未知字段没有可选项。</p>{(Object.keys(safeFields) as Capability[]).map(capability => <div className="mt-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700" key={capability}><div className="grid gap-2 md:grid-cols-2"><label className="text-xs">{capability} items path<input className={agentFieldClass} value={responses[capability]?.items_path || ''} onChange={e => setResponses(current => ({ ...current, [capability]: { ...current[capability], items_path: e.target.value } }))}/></label>{capability === 'categories' && <label className="text-xs">children path<input className={agentFieldClass} value={responses.categories.children_path || ''} onChange={e => setResponses(current => ({ ...current, categories: { ...current.categories, children_path: e.target.value } }))}/></label>}</div><div className="mt-2 grid gap-2 md:grid-cols-2">{safeFields[capability].map(key => <label className="text-xs" key={key}>{key}<input className={agentFieldClass} value={responses[capability]?.fields?.[key] || ''} onChange={e => setField(capability, key, e.target.value)}/></label>)}</div></div>)}</section>
      <section><h4 className="font-semibold">5. 受保护价格映射</h4><p className="mt-1 text-xs text-slate-500">仅服务端读取固定内部语义；普通商品工具、模型、Debug 和测试结果不会显示真实价格。当前库存服务的 recprice 已确认为成本类字段，只能放在此受保护映射。</p><label className="mt-3 block text-sm font-medium">cost_price 字段路径<input className={agentFieldClass} value={protectedPrices.cost_price || ''} onChange={e => setProtectedPrices(current => ({ ...current, cost_price: e.target.value }))} placeholder="例如 recprice"/></label></section>
      <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">仅 GET、相对路径、固定工具参数与安全 DTO 映射。服务端会再次验证 SSRF、路径、字段和认证引用。</p>
    </div><footer className="flex justify-end gap-2 border-t border-slate-200 p-4 dark:border-slate-800"><button type="button" className={agentSecondaryButtonClass} onClick={() => setEditing(null)}>取消</button><button type="button" className={agentPrimaryButtonClass} onClick={() => void save()}><Save size={16}/>保存</button></footer></aside></div>}
  </div>
}

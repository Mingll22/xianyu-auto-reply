import { useCallback, useEffect, useMemo, useState } from 'react'
import { Check, ChevronLeft, ChevronRight, Clipboard, ExternalLink, FilterX, ImageOff, PackageSearch, RefreshCw, Search, X } from 'lucide-react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  getProductCatalogCategories,
  getProductCatalogHealth,
  getProductCatalogProduct,
  getProductCatalogProducts,
  type ProductCatalogCategory,
  type ProductCatalogFilters,
  type ProductCatalogHealth,
  type ProductCatalogItem,
  type ProductCatalogPage,
} from '@/api/agent'
import { getApiErrorMessage } from '@/utils/apiError'
import { AgentPageHeader, AgentPageShell, AgentSectionCard, AgentStatusTag, CompactEmpty, SafeErrorPanel, agentFieldClass, agentPrimaryButtonClass, agentSecondaryButtonClass } from './AgentPageLayout'

const PAGE_SIZE = 10
const text = (value: string | null | undefined) => value?.trim() || '未提供'
const stockLabel = (value: ProductCatalogItem['availability_state']) => value === 'in_stock' ? '有库存' : value === 'out_of_stock' ? '无库存' : '库存未确认'

function flattenCategories(rows: ProductCatalogCategory[], depth = 0): Array<ProductCatalogCategory & { depth:number }> {
  return rows.flatMap(row => [{ ...row, depth }, ...flattenCategories(row.children || [], depth + 1)])
}

export function ProductCatalogPage() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const [health, setHealth] = useState<ProductCatalogHealth | null>(null)
  const [categories, setCategories] = useState<ProductCatalogCategory[]>([])
  const [page, setPage] = useState<ProductCatalogPage | null>(null)
  const [detail, setDetail] = useState<ProductCatalogItem | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const filters = useMemo<ProductCatalogFilters>(() => ({
    q: searchParams.get('q') || '',
    category_re: searchParams.get('category_re') || '',
    brand: searchParams.get('brand') || '',
    usercode: searchParams.get('usercode') || '',
    fullname: searchParams.get('fullname') || '',
    category_typeid: searchParams.get('category_typeid') || '',
    include_children: searchParams.get('include_children') !== 'false',
    only_in_stock: searchParams.get('only_in_stock') === 'true',
    only_updated: searchParams.get('only_updated') === 'true',
    updated_after: searchParams.get('updated_after') || '',
    sort: searchParams.get('sort') || '-updated_at',
    limit: PAGE_SIZE,
    offset: Math.max(0, Number(searchParams.get('offset') || 0) || 0),
  }), [searchParams])

  const update = (next: Partial<ProductCatalogFilters>, resetOffset = true) => {
    const values = { ...filters, ...next, offset: resetOffset ? 0 : next.offset ?? filters.offset }
    const params = new URLSearchParams()
    Object.entries(values).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '' && !(key === 'include_children' && value === true) && !(key === 'only_in_stock' && value === false) && !(key === 'only_updated' && value === false) && !(key === 'limit' && value === PAGE_SIZE) && !(key === 'offset' && value === 0) && !(key === 'sort' && value === '-updated_at')) params.set(key, String(value))
    })
    setSearchParams(params, { replace: true })
  }

  const load = useCallback(async () => {
    try {
      setLoading(true)
      const [nextHealth, nextCategories, nextPage] = await Promise.all([
        getProductCatalogHealth(),
        getProductCatalogCategories(),
        getProductCatalogProducts(filters),
      ])
      setHealth(nextHealth)
      setCategories(nextCategories.items)
      setPage(nextPage)
      setError(null)
    } catch (cause) {
      setError(getApiErrorMessage(cause, '商品库暂时不可用，请检查当前 Product Source。'))
    } finally { setLoading(false) }
  }, [filters])

  useEffect(() => { void load() }, [load])
  const categoryRows = useMemo(() => flattenCategories(categories), [categories])
  const openDetail = async (productId: string) => {
    try { setDetail(await getProductCatalogProduct(productId)); setError(null) }
    catch (cause) { setError(getApiErrorMessage(cause, '商品详情加载失败')) }
  }
  const askInDebug = (item: ProductCatalogItem) => {
    const question = `请介绍商品“${item.title}”的型号、规格、库存状态和分类。`
    navigate(`/admin/agent/debug?question=${encodeURIComponent(question)}`)
  }

  return <AgentPageShell>
    <AgentPageHeader eyebrow="商品能力" title="商品查询" description="通过当前用户已激活的数据源查询真实库存；列表、详情与 Agent 工具共用同一安全映射。" actions={<button type="button" className={agentSecondaryButtonClass} onClick={() => void load()} disabled={loading}><RefreshCw className={loading ? 'animate-spin' : ''} size={15}/>刷新</button>}/>
    <section className="grid gap-3 md:grid-cols-3">
      <AgentSectionCard className="p-4"><p className="text-xs text-slate-500 dark:text-slate-300">当前数据源</p><p className="mt-2 font-semibold">{health?.source.name || '未连接'}</p><p className="mt-1 text-xs text-slate-500 dark:text-slate-300">{health ? `v${health.source.version}` : '请先配置并激活 Product Source'}</p></AgentSectionCard>
      <AgentSectionCard className="p-4"><p className="text-xs text-slate-500 dark:text-slate-300">连接状态</p><div className="mt-2"><AgentStatusTag value={health?.status || 'unconfigured'}/></div><p className="mt-1 text-xs text-slate-500 dark:text-slate-300">{health?.source.last_test_status || '暂无测试记录'}</p></AgentSectionCard>
      <AgentSectionCard className="p-4"><p className="text-xs text-slate-500 dark:text-slate-300">安全边界</p><p className="mt-2 font-semibold text-emerald-700 dark:text-emerald-300">价格与内部字段已隔离</p><p className="mt-1 text-xs text-slate-500 dark:text-slate-300">不展示 raw JSON、成本、供应商或上游 URL</p></AgentSectionCard>
    </section>
    {error && <SafeErrorPanel title="商品查询未完成" detail={error} code="product_catalog_request_failed" action="检查商品数据源连接与映射后重试"/>}
    <AgentSectionCard className="p-4">
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        <label className="text-sm font-medium">关键词<div className="relative"><Search className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15}/><input name="q" className={`${agentFieldClass} pl-9`} value={String(filters.q || '')} onChange={event => update({ q:event.target.value })} placeholder="品牌、型号或关键词"/></div></label>
        <label className="text-sm font-medium">分类<select name="category_typeid" className={agentFieldClass} value={String(filters.category_typeid || '')} onChange={event => update({ category_typeid:event.target.value })}><option value="">全部分类</option>{categoryRows.map(row => <option key={row.category_id} value={row.category_id}>{'　'.repeat(Math.min(row.depth, 4))}{row.category_name}</option>)}</select></label>
        <label className="text-sm font-medium">品牌<input name="brand" className={agentFieldClass} value={String(filters.brand || '')} onChange={event => update({ brand:event.target.value })} placeholder="按上游品牌字段精确筛选"/></label>
        <label className="text-sm font-medium">SKU / usercode<input name="usercode" className={agentFieldClass} value={String(filters.usercode || '')} onChange={event => update({ usercode:event.target.value })}/></label>
        <label className="text-sm font-medium">完整名称<input name="fullname" className={agentFieldClass} value={String(filters.fullname || '')} onChange={event => update({ fullname:event.target.value })}/></label>
        <label className="text-sm font-medium">分类文本<input name="category_re" className={agentFieldClass} value={String(filters.category_re || '')} onChange={event => update({ category_re:event.target.value })} placeholder="例如：网球拍"/></label>
        <label className="text-sm font-medium">更新时间<input name="updated_after" className={agentFieldClass} type="datetime-local" value={String(filters.updated_after || '')} onChange={event => update({ updated_after:event.target.value })}/></label>
        <label className="text-sm font-medium">排序<select name="sort" className={agentFieldClass} value={String(filters.sort || '-updated_at')} onChange={event => update({ sort:event.target.value })}><option value="-updated_at">最近更新</option><option value="updated_at">最早更新</option><option value="fullname">名称升序</option><option value="-fullname">名称降序</option></select></label>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-4 border-t border-slate-200 pt-4 dark:border-slate-700">
        <label className="flex items-center gap-2 text-sm"><input name="include_children" type="checkbox" checked={Boolean(filters.include_children)} onChange={event => update({ include_children:event.target.checked })}/>包含子分类</label>
        <label className="flex items-center gap-2 text-sm"><input name="only_in_stock" type="checkbox" checked={Boolean(filters.only_in_stock)} onChange={event => update({ only_in_stock:event.target.checked })}/>仅有库存</label>
        <label className="flex items-center gap-2 text-sm"><input name="only_updated" type="checkbox" checked={Boolean(filters.only_updated)} onChange={event => update({ only_updated:event.target.checked })}/>仅最近更新</label>
        <button type="button" className={agentSecondaryButtonClass} onClick={() => setSearchParams({}, { replace:true })}><FilterX size={15}/>重置筛选</button>
      </div>
    </AgentSectionCard>
    <AgentSectionCard className="overflow-hidden p-0">
      <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-700"><div><h2 className="font-semibold">真实商品结果</h2><p className="mt-1 text-xs text-slate-500 dark:text-slate-300">共 {page?.total ?? 0} 条 · 当前显示 {page?.items.length ?? 0} 条</p></div><PackageSearch className="text-emerald-600" size={20}/></div>
      {page?.items.length ? <div className="overflow-x-auto"><table className="w-full min-w-[980px] text-sm"><thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-950/35 dark:text-slate-300"><tr>{['商品', '品牌 / 型号', 'SKU', '分类', '库存', '更新时间', '操作'].map(label => <th className="px-5 py-3 font-semibold" key={label}>{label}</th>)}</tr></thead><tbody>{page.items.map(item => <tr className="border-t border-slate-100 dark:border-slate-700" key={item.product_id}><td className="px-5 py-4"><div className="flex items-center gap-3"><div className="flex h-10 w-10 items-center justify-center rounded-lg bg-slate-100 text-slate-400 dark:bg-slate-800">{item.image_available ? <Check size={16}/> : <ImageOff size={16}/>}</div><div className="max-w-[360px]"><p className="font-semibold">{item.title}</p><p className="mt-1 truncate font-mono text-[11px] text-slate-400">{item.product_id}</p></div></div></td><td className="px-5 py-4"><p>{text(item.brand)}</p><p className="mt-1 text-xs text-slate-500 dark:text-slate-300">{text(item.model)}</p></td><td className="px-5 py-4 font-mono text-xs">{text(item.sku)}</td><td className="max-w-[220px] px-5 py-4"><p className="truncate">{text(item.category_name)}</p><p className="mt-1 truncate text-xs text-slate-500 dark:text-slate-300">{text(item.category_path)}</p></td><td className="px-5 py-4"><AgentStatusTag value={item.availability_state}/><p className="mt-1 text-xs text-slate-500 dark:text-slate-300">{stockLabel(item.availability_state)}</p></td><td className="px-5 py-4 text-xs">{item.updated_at ? new Date(item.updated_at).toLocaleString() : '未提供'}</td><td className="px-5 py-4"><div className="flex gap-3"><button type="button" className="font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => void openDetail(item.product_id)}>详情</button><button type="button" className="font-semibold text-sky-700 dark:text-sky-300" onClick={() => askInDebug(item)}>在调试台询问</button></div></td></tr>)}</tbody></table></div> : !loading && <div className="p-6"><CompactEmpty title="没有匹配商品" description="调整关键词、分类或库存筛选；不会用虚构商品补全结果。"/></div>}
      <div className="flex items-center justify-between border-t border-slate-200 px-5 py-4 dark:border-slate-700"><span className="text-xs text-slate-500 dark:text-slate-300">第 {Math.floor(Number(filters.offset || 0) / PAGE_SIZE) + 1} 页</span><div className="flex gap-2"><button type="button" className={agentSecondaryButtonClass} disabled={!filters.offset} onClick={() => update({ offset:Math.max(0, Number(filters.offset || 0) - PAGE_SIZE) }, false)}><ChevronLeft size={15}/>上一页</button><button type="button" className={agentSecondaryButtonClass} disabled={!page?.has_more} onClick={() => update({ offset:Number(filters.offset || 0) + PAGE_SIZE }, false)}>下一页<ChevronRight size={15}/></button></div></div>
    </AgentSectionCard>
    {detail && <div className="fixed inset-0 z-50 flex justify-end bg-slate-950/45" role="dialog" aria-modal="true" aria-label="商品详情"><aside className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl dark:bg-slate-950"><header className="flex items-start justify-between border-b border-slate-200 p-5 dark:border-slate-800"><div><p className="text-xs font-semibold uppercase tracking-[.14em] text-emerald-700 dark:text-emerald-300">安全商品详情</p><h2 className="mt-1 text-lg font-semibold">{detail.title}</h2></div><button type="button" className="rounded-lg p-2 hover:bg-slate-100 dark:hover:bg-slate-800" onClick={() => setDetail(null)} aria-label="关闭商品详情"><X size={18}/></button></header><div className="min-h-0 flex-1 overflow-y-auto p-5"><dl className="grid gap-3 sm:grid-cols-2">{[['Product ID', detail.product_id], ['品牌', text(detail.brand)], ['型号', text(detail.model)], ['SKU', text(detail.sku)], ['分类', text(detail.category_path)], ['库存状态', stockLabel(detail.availability_state)], ['规格', text(detail.specification)], ['更新时间', detail.updated_at ? new Date(detail.updated_at).toLocaleString() : '未提供']].map(([label,value]) => <div className="rounded-lg bg-slate-50 p-3 dark:bg-slate-900" key={label}><dt className="text-xs text-slate-500 dark:text-slate-300">{label}</dt><dd className="mt-1 break-words font-medium">{value}</dd></div>)}</dl><div className="mt-4 rounded-lg border border-slate-200 p-4 dark:border-slate-700"><p className="text-xs text-slate-500 dark:text-slate-300">安全描述</p><p className="mt-2 whitespace-pre-wrap text-sm leading-6">{text(detail.description)}</p></div><div className="mt-5 flex flex-wrap gap-2"><button type="button" className={agentSecondaryButtonClass} onClick={() => void navigator.clipboard.writeText(detail.product_id).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1200) })}><Clipboard size={15}/>{copied ? '已复制' : '复制 Product ID'}</button><button type="button" className={agentPrimaryButtonClass} onClick={() => askInDebug(detail)}><ExternalLink size={15}/>在 Agent 调试中询问</button></div></div></aside></div>}
  </AgentPageShell>
}

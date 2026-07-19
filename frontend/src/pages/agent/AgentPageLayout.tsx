import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { CheckCircle2, ChevronLeft, ChevronRight, CircleDashed, HelpCircle, ShieldAlert } from 'lucide-react'
import type { AgentCredential, AgentMetrics, AgentSettings } from '@/api/agent'
import { useUIStore } from '@/store/uiStore'
import './agentDesignTokens.css'

const useBrowserLayoutEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect

export const agentCardClass = 'rounded-2xl border border-slate-200/90 bg-white p-5 shadow-sm shadow-slate-950/[0.025] dark:border-slate-700/90 dark:bg-slate-800/80 dark:shadow-black/10'
export const agentFieldClass = 'mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none transition focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500 dark:border-slate-600 dark:bg-slate-950/50 dark:text-slate-100 dark:disabled:bg-slate-800 dark:disabled:text-slate-400'
export const agentPrimaryButtonClass = 'inline-flex items-center gap-2 rounded-lg bg-emerald-700 px-4 py-2 text-sm font-semibold text-white shadow-sm shadow-emerald-950/15 transition hover:bg-emerald-800 focus:outline-none focus:ring-2 focus:ring-emerald-500/40 disabled:cursor-not-allowed disabled:opacity-60'
export const agentSecondaryButtonClass = 'inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 transition hover:border-slate-400 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-emerald-500/25 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 dark:hover:border-slate-500 dark:hover:bg-slate-700'

export function AgentPageShell({ children, workspace = false }: { children: ReactNode; workspace?: boolean }) {
  return <div className={`agent-surface ${workspace ? 'h-[calc(100vh-150px)] min-h-[620px] overflow-hidden' : 'min-h-[calc(100vh-150px)]'} w-full min-w-0 max-w-none space-y-4 rounded-[9px]`}>{children}</div>
}

export function SectionHelp({ label, children }: { label: string; children: ReactNode }) {
  const id = useId()
  const descriptionId = `${id}-description`
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const tooltipRef = useRef<HTMLSpanElement>(null)
  const [position, setPosition] = useState({ left: 12, top: 12, width: 280 })
  const updatePosition = () => {
    if (!triggerRef.current || typeof window === 'undefined') return
    const trigger = triggerRef.current.getBoundingClientRect()
    const viewportGap = 12
    const width = Math.min(360, window.innerWidth - viewportGap * 2)
    const measuredHeight = tooltipRef.current?.getBoundingClientRect().height || 76
    const fitsBelow = trigger.bottom + 8 + measuredHeight <= window.innerHeight - viewportGap
    const top = fitsBelow
      ? trigger.bottom + 8
      : Math.max(viewportGap, trigger.top - measuredHeight - 8)
    const idealLeft = trigger.left + trigger.width / 2 - width / 2
    const left = Math.min(Math.max(viewportGap, idealLeft), window.innerWidth - width - viewportGap)
    setPosition({ left, top, width })
  }
  useBrowserLayoutEffect(() => {
    if (!open) return
    updatePosition()
    const frame = window.requestAnimationFrame(updatePosition)
    return () => window.cancelAnimationFrame(frame)
  }, [open, children])
  useEffect(() => {
    if (!open) return
    const close = () => setOpen(false)
    window.addEventListener('resize', updatePosition)
    window.addEventListener('scroll', close, true)
    return () => {
      window.removeEventListener('resize', updatePosition)
      window.removeEventListener('scroll', close, true)
    }
  }, [open])
  const tooltip = open && typeof document !== 'undefined' ? createPortal(
    <span ref={tooltipRef} id={id} role="tooltip" style={{ left: position.left, top: position.top, width: position.width }} className="fixed z-[100] rounded-lg bg-slate-950 px-3 py-2 text-left text-xs font-normal leading-5 text-white shadow-xl dark:bg-slate-100 dark:text-slate-950">{children}</span>,
    document.body,
  ) : null
  return <span className="inline-flex shrink-0" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
    <button ref={triggerRef} type="button" className="rounded-md p-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus:outline-none focus:ring-2 focus:ring-emerald-500/30 dark:hover:bg-slate-800 dark:hover:text-slate-100" aria-label={label} aria-describedby={descriptionId} aria-expanded={open} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onClick={() => setOpen(value => !value)} onKeyDown={event => { if (event.key === 'Escape') { setOpen(false); event.currentTarget.blur() } }}>
      <HelpCircle size={16} aria-hidden="true"/>
    </button>
    <span id={descriptionId} className="sr-only">{children}</span>
    {tooltip}
  </span>
}

export function AgentPageHeader({ title, description, actions }: { title: string; description?: string; eyebrow?: string; actions?: ReactNode }) {
  return <header className="flex flex-wrap items-end justify-between gap-4 border-b border-slate-200/80 pb-4 dark:border-slate-700/80">
    <div className="min-w-0">
      <nav className="mb-1 flex items-center gap-1 text-xs font-medium text-slate-500 dark:text-slate-400" aria-label="面包屑">
        <span>Agent 管理</span><ChevronRight size={12} aria-hidden="true"/><span className="text-emerald-700 dark:text-emerald-300" aria-current="page">{title}</span>
      </nav>
      <div className="flex min-w-0 items-center gap-1.5"><h1 className="truncate text-2xl font-semibold tracking-tight text-slate-950 dark:text-white">{title}</h1>{description && <SectionHelp label={`${title}帮助`}>{description}</SectionHelp>}</div>
    </div>
    {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
  </header>
}

export function AgentSectionCard({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`${agentCardClass} ${className}`}>{children}</section>
}

export function AgentNotice({ error }: { error: string | null }) {
  return error ? <SafeErrorPanel title="暂时无法加载 Agent 信息" detail={error} /> : null
}

const statusText: Record<string, string> = {
  healthy: '健康', unavailable: '暂时不可用', degraded: '需要关注', unconfigured: '未配置', unknown: '未检测',
  disabled: '已停用', enabled: '已启用', generated: '已生成', failed: '运行失败', queued: '排队中', running: '运行中',
  in_progress: '运行中', provider_failed: '模型调用失败', tool_failed: '工具执行失败', validation_failed: '回复校验未通过', cancelled: '已取消',
}

export function AgentStatusTag({ value }: { value?: string | null }) {
  const normalized = value || 'unknown'
  const tone = normalized === 'healthy' || normalized === 'generated' || normalized === 'enabled'
    ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/40 dark:text-emerald-200'
    : normalized === 'running' || normalized === 'in_progress' || normalized === 'queued'
      ? 'border-sky-200 bg-sky-50 text-sky-800 dark:border-sky-900/70 dark:bg-sky-950/40 dark:text-sky-200'
    : normalized === 'disabled' || normalized === 'unconfigured' || normalized === 'unknown'
      ? 'border-slate-200 bg-slate-100 text-slate-700 dark:border-slate-600 dark:bg-slate-700/70 dark:text-slate-200'
      : normalized === 'provider_failed' || normalized === 'tool_failed' || normalized === 'validation_failed' || normalized === 'failed'
        ? 'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-900/70 dark:bg-rose-950/35 dark:text-rose-200'
        : 'border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900/70 dark:bg-amber-950/35 dark:text-amber-200'
  return <span className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-semibold ${tone}`}>{statusText[normalized] || normalized}</span>
}

export function SafeErrorPanel({ title = '操作未完成', detail, code = 'agent_request_failed', retryable = true, action }: { title?: string; detail?: string | null; code?: string; retryable?: boolean; action?: string }) {
  const addToast = useUIStore(state => state.addToast)
  useEffect(() => {
    const guidance = action || (retryable ? '建议稍后重试；如持续发生，请检查相关配置。' : '请检查当前用户配置后重试。')
    addToast({
      type: 'error',
      title,
      message: `${detail || '系统暂时无法完成此操作，请稍后重试。'} ${guidance} · ${code.toLowerCase()}`,
      duration: 6000,
    })
  }, [action, addToast, code, detail, retryable, title])
  return null
}

export function AgentFeedbackNotice({ message, type }: { message: string | null; type?: 'success' | 'error' | 'warning' | 'info' }) {
  const addToast = useUIStore(state => state.addToast)
  const lastMessage = useRef<string | null>(null)
  useEffect(() => {
    if (!message) {
      lastMessage.current = null
      return
    }
    if (lastMessage.current === message) return
    lastMessage.current = message
    const inferred = type || (/失败|错误|无法|未完成|未能/.test(message) ? 'error' : /请|尚未|保持禁用/.test(message) ? 'warning' : /正在|已提交/.test(message) ? 'info' : 'success')
    addToast({ type: inferred, message, duration: inferred === 'error' ? 6000 : 5000 })
  }, [addToast, message, type])
  return null
}

export function AgentScopeHeader({ settings, credentials, metrics: _metrics, username }: { settings: AgentSettings | null; credentials: AgentCredential[]; metrics: AgentMetrics | null; username?: string }) {
  const active = credentials.find(item => item.active)
  const productSourceActive = settings?.active_product_source_id != null
  const productStatus = productSourceActive
    ? (settings?.product_last_test_status === 'unavailable' ? 'degraded' : 'healthy')
    : (settings?.product_intelligence_enabled ? (settings.product_last_test_status || 'unknown') : 'unconfigured')
  return <section className="rounded-2xl border border-emerald-200/70 bg-[linear-gradient(110deg,rgba(236,253,245,.92),rgba(255,255,255,.9))] px-4 py-3 shadow-sm dark:border-emerald-900/60 dark:bg-[linear-gradient(110deg,rgba(6,78,59,.28),rgba(30,41,59,.9))]"><div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm"><div><span className="text-slate-500 dark:text-slate-400">当前配置：</span><strong className="text-slate-950 dark:text-white">{username || '当前管理员'} 的 Agent</strong></div><span className="text-slate-500 dark:text-slate-400">作用域：<strong className="font-semibold text-slate-800 dark:text-slate-100">当前平台用户</strong></span><span className="text-slate-500 dark:text-slate-400">状态：<AgentStatusTag value={settings?.enabled ? 'enabled' : 'disabled'}/></span><span className="text-slate-500 dark:text-slate-400">触发方式：<strong className="font-semibold text-slate-800 dark:text-slate-100">{settings?.trigger_mode === 'incoming_draft' ? '收到消息生成草稿' : '手动生成'}</strong></span><span className="text-slate-500 dark:text-slate-400">自动发送：<strong className="font-semibold text-slate-800 dark:text-slate-100">{settings?.auto_send_enabled ? '启用' : '关闭'}</strong></span><span className="text-slate-500 dark:text-slate-400">Credential：<strong className="font-semibold text-slate-800 dark:text-slate-100">{active ? `${active.name} · 已激活` : '未激活'}</strong></span><span className="text-slate-500 dark:text-slate-400">商品数据源：<AgentStatusTag value={productStatus}/></span></div></section>
}

export function CompactEmpty({ title, description, action }: { title: string; description: string; action?: ReactNode }) { return <div className="flex min-h-[132px] items-center justify-between gap-4 rounded-xl border border-dashed border-slate-300 bg-slate-50/70 px-5 py-4 text-sm dark:border-slate-600 dark:bg-slate-950/25"><div><p className="font-semibold text-slate-900 dark:text-white">{title}</p><p className="mt-1 text-slate-600 dark:text-slate-300">{description}</p></div>{action}</div> }

export function AgentPagination({
  currentPage,
  totalPages,
  onPageChange,
}: {
  currentPage: number
  totalPages: number
  onPageChange: (page: number) => void
}) {
  const normalizedTotal = Math.max(1, totalPages)
  const normalizedCurrent = Math.min(Math.max(1, currentPage), normalizedTotal)
  const windowSize = Math.min(4, normalizedTotal)
  const start = Math.max(1, Math.min(normalizedCurrent - 1, normalizedTotal - windowSize + 1))
  const pages = Array.from({ length: windowSize }, (_, index) => start + index)
  const pageButton = (page: number) => (
    <button
      key={page}
      type="button"
      aria-current={page === normalizedCurrent ? 'page' : undefined}
      className={page === normalizedCurrent
        ? 'inline-flex h-9 min-w-9 items-center justify-center rounded-lg bg-slate-900 px-3 text-sm font-semibold text-white shadow-sm dark:bg-slate-100 dark:text-slate-900'
        : 'inline-flex h-9 min-w-9 items-center justify-center rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-700 transition hover:border-slate-400 hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200'}
      onClick={() => onPageChange(page)}
    >
      {page}
    </button>
  )
  return <nav className="flex items-center gap-1.5" aria-label="分页">
    <button type="button" className={agentSecondaryButtonClass} disabled={normalizedCurrent <= 1} onClick={() => onPageChange(normalizedCurrent - 1)}>
      <ChevronLeft size={15}/>上一页
    </button>
    {start > 1 && pageButton(1)}
    {start > 2 && <span className="px-1 text-slate-400" aria-hidden="true">…</span>}
    {pages.map(pageButton)}
    {start + windowSize - 1 < normalizedTotal - 1 && <span className="px-1 text-slate-400" aria-hidden="true">…</span>}
    {start + windowSize - 1 < normalizedTotal && pageButton(normalizedTotal)}
    <button type="button" className={agentSecondaryButtonClass} disabled={normalizedCurrent >= normalizedTotal} onClick={() => onPageChange(normalizedCurrent + 1)}>
      下一页<ChevronRight size={15}/>
    </button>
  </nav>
}

export function ReadinessIcon({ state }: { state: 'ready' | 'missing' | 'error' }) { return state === 'ready' ? <CheckCircle2 className="text-emerald-600 dark:text-emerald-300" size={18}/> : state === 'error' ? <ShieldAlert className="text-rose-600 dark:text-rose-300" size={18}/> : <CircleDashed className="text-amber-600 dark:text-amber-300" size={18}/> }

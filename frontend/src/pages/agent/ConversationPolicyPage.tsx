import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  AlertTriangle,
  BookOpenCheck,
  ChevronLeft,
  ChevronRight,
  Clock3,
  DatabaseZap,
  Loader2,
  MessageSquareText,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { getChatAccounts, getConversations, type ChatAccount, type Conversation } from '@/api/chatNew'
import {
  approvePolicyCandidate,
  correctMessageOrigin,
  disableReviewedPolicy,
  generatePolicyCandidates,
  getPolicyCandidate,
  getSyncRuns,
  getSyncStatus,
  listAmbiguousMessages,
  listCanonicalConversations,
  listCanonicalMessages,
  listPolicyCandidates,
  listReviewedPolicies,
  refreshConversationSummary,
  rejectPolicyCandidate,
  reviseReviewedPolicy,
  syncConversationList,
  syncConversationMessages,
  type CanonicalConversation,
  type CanonicalMessage,
  type PolicyCandidate,
  type ReviewedPolicy,
  type SyncRun,
  type SyncStatus,
} from '@/api/conversationSync'
import { getApiErrorMessage } from '@/utils/request'
import {
  AgentPageHeader,
  AgentPageShell,
  AgentStatusTag,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from './AgentPageLayout'

type View = 'sync' | 'messages' | 'candidates' | 'policies'

const shortId = (value?: string | null) => value ? `${value.slice(0, 7)}…${value.slice(-5)}` : '—'
const localTime = (value?: string | null) => {
  if (!value) return '—'
  const explicit = /(?:Z|[+-]\d{2}:?\d{2})$/.test(value) ? value : `${value}Z`
  return new Date(explicit).toLocaleString('zh-CN')
}
const originLabel: Record<string, string> = {
  human: '可信人工', agent_ai: 'AI 生成', agent_ai_edited: 'AI 后人工修改', rule_template: '规则模板', imported_unknown: '来源未知', system: '系统',
}

export const policyDisplayTitle = (instructions: string) => {
  const normalized = instructions.replace(/\s+/g, ' ').trim()
  if (!normalized) return '未命名回复策略'
  const firstSentence = normalized.split(/[。；;\n]/, 1)[0] || normalized
  return firstSentence.length > 34 ? `${firstSentence.slice(0, 34)}…` : firstSentence
}

export const canConfirmHumanOrigin = (message: CanonicalMessage) => (
  message.sender_role === 'seller'
  && !message.is_recalled
  && message.origin_confidence !== 'high'
  && ['ambiguous', 'unmatched'].includes(message.reconciliation_status)
)

const PAGE_SIZE = 8

export function paginateItems<T>(items: T[], page: number, pageSize = PAGE_SIZE) {
  const totalPages = Math.max(1, Math.ceil(items.length / pageSize))
  const currentPage = Math.min(Math.max(1, page), totalPages)
  return { currentPage, totalPages, items: items.slice((currentPage - 1) * pageSize, currentPage * pageSize) }
}

function DataPane({ title, eyebrow, meta, actions, children, footer, className = '' }: {
  title: string
  eyebrow?: string
  meta?: ReactNode
  actions?: ReactNode
  children: ReactNode
  footer?: ReactNode
  className?: string
}) {
  return <section className={`flex h-full min-h-0 min-w-0 flex-col overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-sm shadow-slate-950/[0.035] dark:border-slate-700/90 dark:bg-slate-800/90 ${className}`}>
    <header className="flex min-h-[68px] shrink-0 items-center justify-between gap-4 border-b border-slate-200/80 px-5 py-3 dark:border-slate-700/80">
      <div className="min-w-0">
        {eyebrow && <p className="mb-0.5 text-[10px] font-bold uppercase tracking-[0.18em] text-emerald-700 dark:text-emerald-300">{eyebrow}</p>}
        <div className="flex min-w-0 items-center gap-2"><h2 className="truncate text-[15px] font-bold text-slate-950 dark:text-white">{title}</h2>{meta}</div>
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
    <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4 [scrollbar-gutter:stable]">{children}</div>
    {footer && <footer className="shrink-0 border-t border-slate-200/80 bg-slate-50/80 px-4 py-2.5 dark:border-slate-700/80 dark:bg-slate-900/30">{footer}</footer>}
  </section>
}

function ListPagination({ page, totalPages, total, onChange }: { page: number; totalPages: number; total: number; onChange: (page: number) => void }) {
  return <div className="flex items-center justify-between gap-3 text-xs text-slate-500 dark:text-slate-400">
    <span className="tabular-nums">共 <strong className="text-slate-800 dark:text-slate-100">{total}</strong> 条 · {page}/{totalPages} 页</span>
    <nav className="flex items-center gap-1" aria-label="列表分页">
      <button type="button" aria-label="上一页" className="grid h-8 w-8 place-items-center rounded-lg border border-slate-200 bg-white text-slate-700 transition hover:border-emerald-300 hover:text-emerald-700 disabled:cursor-not-allowed disabled:opacity-35 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200" disabled={page <= 1} onClick={() => onChange(page - 1)}><ChevronLeft size={15}/></button>
      <button type="button" aria-label="下一页" className="grid h-8 w-8 place-items-center rounded-lg border border-slate-200 bg-white text-slate-700 transition hover:border-emerald-300 hover:text-emerald-700 disabled:cursor-not-allowed disabled:opacity-35 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200" disabled={page >= totalPages} onClick={() => onChange(page + 1)}><ChevronRight size={15}/></button>
    </nav>
  </div>
}

function serverPage<T>(items: T[], total: number, requestedPage: number) {
  return { currentPage: requestedPage, totalPages: Math.max(1, Math.ceil(total / PAGE_SIZE)), items }
}

function CompactEmpty({ title, description }: { title: string; description: string }) {
  return <div className="grid h-full min-h-52 place-items-center px-6 py-10"><div className="max-w-sm text-center"><span className="mx-auto block h-1 w-9 rounded-full bg-emerald-500"/><h3 className="mt-4 text-[15px] font-bold text-slate-900 dark:text-white">{title}</h3><p className="mt-1.5 text-[13px] leading-5 text-slate-500 dark:text-slate-400">{description}</p></div></div>
}

function LabeledValue({ label, value, mono = false }: { label: string; value: ReactNode; mono?: boolean }) {
  return <div className="grid min-w-0 grid-cols-[88px_minmax(0,1fr)] items-start gap-3 border-b border-slate-100 py-2.5 last:border-0 dark:border-slate-700/70">
    <dt className="text-xs font-medium text-slate-400">{label}</dt><dd className={`min-w-0 break-words text-right text-sm font-semibold text-slate-800 dark:text-slate-100 ${mono ? 'font-mono text-xs' : ''}`}>{value}</dd>
  </div>
}

export function conversationDisplayName(live?: Conversation, canonical?: CanonicalConversation) {
  return live?.otherUserName?.trim() || canonical?.counterparty_name?.trim() || live?.itemTitle?.trim() || canonical?.item_title?.trim() || '未命名会话'
}

function syncConversationName(scope: string, conversationId: string | null | undefined, live?: Conversation) {
  if (scope === 'account' || !conversationId) return '账号会话列表'
  return live ? conversationDisplayName(live) : conversationId
}

function InlineRunMetrics({ row }: { row: SyncRun }) {
  const metrics = [
    ['读取', row.fetched_count], ['新增', row.inserted_count], ['更新', row.updated_count],
    ['去重', row.deduplicated_count], ['歧义', row.ambiguous_count],
  ] as const
  return <div className="mt-3 flex flex-wrap items-center gap-y-1 text-[11px] text-slate-400">
    {metrics.map(([label, value], index) => <span key={label} className="inline-flex items-baseline gap-1.5 whitespace-nowrap">
      {index > 0 && <span className="mx-3 text-slate-200 dark:text-slate-700" aria-hidden="true">|</span>}
      <span>{label}</span><strong className="text-sm font-extrabold tabular-nums text-slate-900 dark:text-white">{value}</strong>
    </span>)}
  </div>
}

export function ConversationPolicyPage() {
  const [view, setView] = useState<View>('sync')
  const [accounts, setAccounts] = useState<ChatAccount[]>([])
  const [accountId, setAccountId] = useState('')
  const [statuses, setStatuses] = useState<SyncStatus[]>([])
  const [runs, setRuns] = useState<SyncRun[]>([])
  const [conversations, setConversations] = useState<CanonicalConversation[]>([])
  const [conversationTotal, setConversationTotal] = useState(0)
  const [liveConversations, setLiveConversations] = useState<Record<string, Conversation>>({})
  const [selectedConversation, setSelectedConversation] = useState<number | null>(null)
  const [messages, setMessages] = useState<CanonicalMessage[]>([])
  const [ambiguous, setAmbiguous] = useState<CanonicalMessage[]>([])
  const [candidates, setCandidates] = useState<PolicyCandidate[]>([])
  const [candidateTotal, setCandidateTotal] = useState(0)
  const [candidateStatus, setCandidateStatus] = useState('pending')
  const [selectedCandidate, setSelectedCandidate] = useState<PolicyCandidate | null>(null)
  const [policies, setPolicies] = useState<ReviewedPolicy[]>([])
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [reviewText, setReviewText] = useState('')
  const [mergeKey, setMergeKey] = useState('')
  const [originReview, setOriginReview] = useState<CanonicalMessage | null>(null)
  const [policyRevision, setPolicyRevision] = useState<ReviewedPolicy | null>(null)
  const [pages, setPages] = useState<Record<string, number>>({})
  const page = (key: string) => pages[key] || 1
  const setPage = (key: string, value: number) => setPages(current => ({ ...current, [key]: value }))

  const load = useCallback(async () => {
    setError(null)
    try {
      const accountPage = await getChatAccounts(1, 100)
      setAccounts(accountPage.data)
      const resolved = accountId || accountPage.data[0]?.account_id || ''
      if (!accountId && resolved) setAccountId(resolved)
      const [statusData, runData, conversationData, ambiguousData, candidateData, policyData] = await Promise.all([
        getSyncStatus(resolved || undefined), getSyncRuns(resolved || undefined), listCanonicalConversations(resolved || undefined, PAGE_SIZE, (page('conversations') - 1) * PAGE_SIZE),
        listAmbiguousMessages(), listPolicyCandidates(candidateStatus || undefined, PAGE_SIZE, (page('candidates') - 1) * PAGE_SIZE), listReviewedPolicies(),
      ])
      setStatuses(statusData.items); setRuns(runData.items); setConversations(conversationData.items)
      setConversationTotal(conversationData.total)
      setAmbiguous(ambiguousData.items); setCandidates(candidateData.items); setCandidateTotal(candidateData.total); setPolicies(policyData.items)
    } catch (reason) { setError(getApiErrorMessage(reason, '加载会话同步与策略数据失败')) }
  }, [accountId, candidateStatus, pages.candidates, pages.conversations])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!accountId) { setLiveConversations({}); return }
    let cancelled = false
    void getConversations(accountId, undefined, 100).then(result => {
      if (cancelled) return
      setLiveConversations(Object.fromEntries(result.conversations.map(row => [row.cid, row])))
    }).catch(() => { if (!cancelled) setLiveConversations({}) })
    return () => { cancelled = true }
  }, [accountId])
  useEffect(() => {
    if (!selectedConversation) { setMessages([]); return }
    void listCanonicalMessages(selectedConversation).then(result => { setMessages(result.items); setPage('messages', 1) }).catch(reason => setError(getApiErrorMessage(reason, '加载 Canonical 消息失败')))
  }, [selectedConversation])

  const perform = async (key: string, action: () => Promise<unknown>) => {
    setBusy(key); setError(null)
    try { await action(); await load() } catch (reason) { setError(getApiErrorMessage(reason, '操作未完成')) } finally { setBusy('') }
  }
  const selected = useMemo(() => conversations.find(item => item.id === selectedConversation) || null, [conversations, selectedConversation])
  const paged = <T,>(key: string, items: T[]) => paginateItems(items, page(key))

  const openCandidate = async (id: number) => {
    setBusy(`candidate-${id}`)
    try { const row = await getPolicyCandidate(id); setSelectedCandidate(row); setReviewText(row.response_guideline || row.proposed_rule || ''); setMergeKey(''); setPage('evidence', 1) } catch (reason) { setError(getApiErrorMessage(reason, '加载候选详情失败')) } finally { setBusy('') }
  }

  const confirmHumanOrigin = async () => {
    if (!originReview) return
    await perform(`origin-${originReview.id}`, async () => {
      await correctMessageOrigin(originReview.id, '管理员在会话与策略页核对后确认为人工发送')
      if (selectedConversation) {
        const result = await listCanonicalMessages(selectedConversation)
        setMessages(result.items)
      }
      setOriginReview(null)
    })
  }

  const submitPolicyRevision = async (instructions: string) => {
    if (!policyRevision) return
    await perform(`revise-${policyRevision.id}`, async () => {
      await reviseReviewedPolicy(policyRevision.id, instructions)
      setPolicyRevision(null)
    })
  }

  const statusPage = paged('statuses', statuses)
  const runPage = paged('runs', runs)
  const conversationPage = serverPage(conversations, conversationTotal, page('conversations'))
  const messagePage = paged('messages', messages)
  const ambiguousPage = paged('ambiguous', ambiguous)
  const candidatePage = serverPage(candidates, candidateTotal, page('candidates'))
  const evidence = selectedCandidate?.evidence || []
  const evidencePage = paged('evidence', evidence)
  const policyPage = paged('policies', policies)
  const mergeTargets = useMemo(() => {
    const latest = new Map<string, ReviewedPolicy>()
    policies.filter(row => row.status === 'published').forEach(row => {
      const current = latest.get(row.policy_key)
      if (!current || current.version < row.version) latest.set(row.policy_key, row)
    })
    return [...latest.values()]
  }, [policies])

  const pagination = (key: string, result: { currentPage: number; totalPages: number }, total: number) => <ListPagination page={result.currentPage} totalPages={result.totalPages} total={total} onChange={value => setPage(key, value)}/>

  return <AgentPageShell workspace>
    <div className="flex h-full min-h-0 flex-col gap-4">
      <AgentPageHeader title="会话与策略" actions={<div className="flex min-w-0 items-center justify-end gap-4">
        <nav className="flex min-w-0 items-center gap-1 rounded-xl border border-slate-200 bg-white p-1 shadow-sm shadow-slate-950/[0.025] dark:border-slate-700 dark:bg-slate-800" aria-label="会话与策略页面">
          {([['sync', '同步状态', DatabaseZap], ['messages', 'Canonical 消息', MessageSquareText], ['candidates', '策略候选', ShieldCheck], ['policies', '正式策略', BookOpenCheck]] as const).map(([key, label, Icon]) => <button key={key} type="button" aria-current={view === key ? 'page' : undefined} className={`inline-flex h-10 shrink-0 items-center gap-2 rounded-xl px-3.5 text-sm font-bold transition ${view === key ? 'bg-slate-950 text-white shadow-md shadow-slate-950/15 dark:bg-slate-100 dark:text-slate-950' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-950 dark:text-slate-300 dark:hover:bg-slate-700 dark:hover:text-white'}`} onClick={() => setView(key)}><Icon size={15}/>{label}</button>)}
        </nav>
        <label className="grid shrink-0 grid-cols-[auto_230px] items-center gap-3 text-sm font-bold text-slate-700 dark:text-slate-200"><span className="whitespace-nowrap">在线账号</span><select aria-label="在线账号" className={`${agentFieldClass} !mt-0 h-10 font-semibold`} value={accountId} onChange={event => { setAccountId(event.target.value); setSelectedConversation(null); setPages({}) }}><option value="">选择账号</option>{accounts.map(account => <option key={account.account_id} value={account.account_id}>{account.display_name || account.remark || shortId(account.account_id)} · {account.connected ? '已连接' : '未连接'}</option>)}</select></label>
      </div>}/>
      {error && <div className="shrink-0"><SafeErrorPanel detail={error}/></div>}
      <main className="min-h-0 flex-1" aria-label="会话与策略工作区">
        {view === 'sync' && <div className="grid h-full min-h-0 grid-cols-[minmax(0,1.08fr)_minmax(460px,.92fr)] gap-4">
          <DataPane title="增量同步游标" eyebrow="Cursor registry" meta={<span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-bold text-slate-500 dark:bg-slate-700 dark:text-slate-300">事务后推进</span>} actions={<button type="button" className={agentPrimaryButtonClass} disabled={!accountId || !!busy} onClick={() => void perform('sync-list', () => syncConversationList(accountId))}>{busy === 'sync-list' ? <Loader2 className="animate-spin" size={15}/> : <DatabaseZap size={15}/>}同步会话列表</button>} footer={pagination('statuses', statusPage, statuses.length)}>
            {statuses.length === 0 ? <CompactEmpty title="尚无同步游标" description="选择在线账号并执行首次会话列表同步。"/> : <div className="space-y-2">{statusPage.items.map((row, index) => <article key={`${row.scope}-${row.platform_conversation_id || index}`} className="grid grid-cols-[minmax(200px,.8fr)_minmax(550px,1.7fr)_auto] items-center gap-5 rounded-xl border border-slate-200 bg-slate-50/55 px-4 py-3 dark:border-slate-700 dark:bg-slate-900/25"><div className="min-w-0"><p className="break-words text-sm font-bold text-slate-950 dark:text-white">{syncConversationName(row.scope, row.platform_conversation_id, liveConversations[row.platform_conversation_id || ''])}</p><p className="mt-1 flex items-center gap-1 text-[11px] text-slate-400"><Clock3 size={11}/>{localTime(row.last_attempt_at)}</p></div><dl className="grid grid-cols-[minmax(225px,1.4fr)_minmax(110px,.7fr)_minmax(120px,.7fr)] items-center gap-5">{[["最后成功", localTime(row.last_success_at)], ["游标版本", `v${row.cursor_version}`], ["连续失败", row.consecutive_failures]].map(([label, value]) => <div key={label} className="flex min-w-0 items-center justify-between gap-3"><dt className="shrink-0 text-[10px] font-bold uppercase tracking-[0.12em] text-slate-400">{label}</dt><dd className="whitespace-nowrap text-xs font-bold tabular-nums text-slate-800 dark:text-slate-100">{value}</dd></div>)}</dl><AgentStatusTag value={row.last_error_code ? 'failed' : row.last_success_at ? 'healthy' : 'unknown'}/></article>)}</div>}
          </DataPane>
          <DataPane title="最近同步运行" eyebrow="Read-only audit" meta={<span className="text-xs font-semibold text-slate-400">不保存原始响应</span>} footer={pagination('runs', runPage, runs.length)}>
            {runs.length === 0 ? <CompactEmpty title="暂无运行记录" description="运行只保存计数和安全错误码。"/> : <div className="divide-y divide-slate-200 dark:divide-slate-700">{runPage.items.map(row => <article key={row.sync_run_id} className="px-1 py-4 first:pt-1"><div className="flex items-center justify-between gap-5"><p className="min-w-0 break-words text-sm font-bold text-slate-950 dark:text-white">{syncConversationName(row.scope, row.platform_conversation_id, liveConversations[row.platform_conversation_id || ''])}</p><div className="flex shrink-0 items-center gap-3"><span className="text-[11px] tabular-nums text-slate-400">{localTime(row.started_at)}</span><AgentStatusTag value={row.status === 'completed' ? 'healthy' : row.status}/></div></div><InlineRunMetrics row={row}/></article>)}</div>}
          </DataPane>
        </div>}

        {view === 'messages' && <div className="grid h-full min-h-0 grid-cols-[minmax(260px,.78fr)_minmax(440px,1.5fr)_minmax(280px,.82fr)] gap-4">
          <DataPane title="会话索引" eyebrow="Canonical store" meta={<span className="text-xs font-bold text-slate-400">{conversationTotal} 条</span>} footer={pagination('conversations', conversationPage, conversationTotal)}>
            {conversations.length === 0 ? <CompactEmpty title="暂无会话" description="请先同步会话列表。"/> : <div className="divide-y divide-slate-200 dark:divide-slate-700">{conversationPage.items.map(row => { const live = liveConversations[row.platform_conversation_id]; const itemTitle = live?.itemTitle || row.item_title; return <button key={row.id} type="button" className={`group w-full px-2 py-3 text-left transition first:pt-1 ${selectedConversation === row.id ? 'bg-emerald-50/80 dark:bg-emerald-950/20' : 'hover:bg-slate-50 dark:hover:bg-slate-900/25'}`} onClick={() => setSelectedConversation(row.id)}><div className="flex items-start justify-between gap-3"><div className="min-w-0"><p className="break-words text-sm font-bold text-slate-950 group-hover:text-emerald-800 dark:text-white dark:group-hover:text-emerald-200">{conversationDisplayName(live, row)}</p>{itemTitle && itemTitle !== conversationDisplayName(live, row) && <p className="mt-1 line-clamp-2 text-[11px] leading-4 text-slate-400">{itemTitle}</p>}{row.last_message_preview && <p className="mt-1 line-clamp-1 text-[11px] text-slate-400">{row.last_message_preview}</p>}</div>{row.needs_message_sync ? <span className="shrink-0 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800 dark:bg-amber-950 dark:text-amber-200">待同步</span> : <span className="shrink-0 text-[10px] font-bold text-emerald-700 dark:text-emerald-300">已同步</span>}</div><div className="mt-2 flex items-center justify-between text-[10px] text-slate-400"><span>最后消息</span><span className="tabular-nums">{localTime(row.last_message_at)}</span></div></button> })}</div>}
          </DataPane>
          <DataPane title="统一消息流" eyebrow="Source-aware transcript" actions={selected && <><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform('summary', () => refreshConversationSummary(selected.id))}>刷新摘要</button><button type="button" className={agentPrimaryButtonClass} disabled={!!busy} onClick={() => void perform('sync-message', () => syncConversationMessages(selected.account_id, selected.platform_conversation_id))}>增量同步</button></>} footer={pagination('messages', messagePage, messages.length)}>
            {messages.length === 0 ? <CompactEmpty title="选择一个会话" description="消息只从 Canonical Store 展示，不拼接 Draft 或 Run 输出。"/> : <div className="space-y-4">{messagePage.items.map(message => {
              const isSeller = message.sender_role === 'seller'
              return <article key={message.id} className={`w-fit min-w-[min(100%,430px)] max-w-[72%] ${isSeller ? 'ml-auto' : ''}`}>
                <div className="mb-1.5 flex items-center justify-between gap-5 px-1">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span className={`h-2 w-2 shrink-0 rounded-full ${isSeller ? 'bg-emerald-500' : 'bg-slate-400'}`}/>
                    <strong className="shrink-0 text-[13px] text-slate-950 dark:text-white">{isSeller ? '卖家' : message.sender_role === 'buyer' ? '买家' : '系统'}</strong>
                    <span className="truncate text-[11px] font-semibold text-slate-500 dark:text-slate-300">{originLabel[message.content_origin] || message.content_origin}</span>
                    {message.reconciliation_status === 'ambiguous' && <AlertTriangle className="shrink-0 text-amber-600" size={13}/>}
                    {canConfirmHumanOrigin(message) && <button
                      type="button"
                      className="shrink-0 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-800 transition hover:border-emerald-400 hover:bg-emerald-50 hover:text-emerald-800 dark:border-amber-700 dark:bg-amber-950/45 dark:text-amber-200"
                      onClick={() => setOriginReview(message)}
                    >核对来源</button>}
                  </div>
                  <div className="flex shrink-0 items-center justify-end gap-2 whitespace-nowrap text-[10px] tabular-nums text-slate-400">
                    <span>消息 <b className="font-bold text-slate-600 dark:text-slate-300">#{message.id}</b></span><i className="h-3 w-px bg-slate-200 dark:bg-slate-700"/>
                    <span>修订 <b className="font-bold text-slate-600 dark:text-slate-300">v{message.revision}</b></span><i className="h-3 w-px bg-slate-200 dark:bg-slate-700"/>
                    <span>置信 <b className="font-bold uppercase text-slate-600 dark:text-slate-300">{message.origin_confidence}</b></span><i className="h-3 w-px bg-slate-200 dark:bg-slate-700"/>
                    <time>{localTime(message.remote_created_at)}</time>
                  </div>
                </div>
                <div className={`border px-4 py-3 shadow-sm shadow-slate-950/[0.035] ${isSeller ? 'rounded-[18px_5px_18px_18px] border-emerald-200/90 bg-emerald-50 text-emerald-950 dark:border-emerald-800/70 dark:bg-emerald-950/35 dark:text-emerald-50' : 'rounded-[5px_18px_18px_18px] border-slate-200 bg-white text-slate-900 dark:border-slate-700 dark:bg-slate-900/55 dark:text-slate-50'}`}>
                  <p className="whitespace-pre-wrap break-words text-[15px] leading-6">{message.is_recalled ? '（消息已撤回）' : message.content || `［${message.message_type}］`}</p>
                </div>
              </article>
            })}</div>}
          </DataPane>
          <DataPane title="未匹配与歧义" eyebrow="Reconciliation queue" meta={ambiguous.length > 0 && <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-800 dark:bg-amber-950 dark:text-amber-200">{ambiguous.length} 待审</span>} footer={pagination('ambiguous', ambiguousPage, ambiguous.length)}>
            {ambiguous.length === 0 ? <CompactEmpty title="没有待处理项" description="未知卖家来源保持 probable/unknown，不自动转为可信人工。"/> : <div className="divide-y divide-amber-200/70 dark:divide-amber-900/60">{ambiguousPage.items.map(row => <article key={row.id} className="grid grid-cols-[minmax(0,1fr)_150px] items-center gap-4 px-1 py-3.5 first:pt-1"><div className="min-w-0"><strong className="text-[12px] text-slate-900 dark:text-white">消息 #{row.id}</strong><p className="mt-1.5 line-clamp-2 text-[13px] leading-5 text-slate-600 dark:text-slate-300">{row.content}</p></div><aside className="flex min-h-12 flex-col items-end justify-center border-l border-amber-200/80 pl-4 dark:border-amber-900/70"><span className="text-[10px] font-extrabold uppercase tracking-[0.12em] text-amber-700 dark:text-amber-300">{row.reconciliation_status}</span><dl className="mt-1.5 space-y-0.5 text-[10px] text-slate-400"><div className="flex items-baseline justify-end gap-1.5"><dt>回复</dt><dd className="font-bold text-slate-600 dark:text-slate-300">{row.reply_type}</dd></div><div className="flex items-baseline justify-end gap-1.5"><dt>置信</dt><dd className="font-bold uppercase text-slate-600 dark:text-slate-300">{row.origin_confidence}</dd></div></dl></aside></article>)}</div>}
          </DataPane>
        </div>}

        {view === 'candidates' && <div className="grid h-full min-h-0 grid-cols-[minmax(380px,.85fr)_minmax(460px,1.15fr)] gap-4">
          <DataPane title="审核队列" eyebrow="Policy candidates" actions={<div className="flex items-center gap-2"><select aria-label="候选状态" className={`${agentFieldClass} !mt-0 h-10 w-36`} value={candidateStatus} onChange={event => { setCandidateStatus(event.target.value); setPage('candidates', 1) }}><option value="pending">待审核</option><option value="approved">已通过</option><option value="rejected">已拒绝</option><option value="one_time_exception">一次性特例</option><option value="">全部</option></select><button type="button" className={agentPrimaryButtonClass} disabled={!selectedConversation || !!busy} onClick={() => void perform('generate', () => generatePolicyCandidates(selectedConversation ? [selectedConversation] : []))}><Sparkles size={15}/>从所选会话提炼</button></div>} footer={pagination('candidates', candidatePage, candidateTotal)}>
            {candidates.length === 0 ? <CompactEmpty title="暂无候选" description="仅高置信人工回复或实质性人工修改可进入提炼。"/> : <div className="divide-y divide-slate-200 dark:divide-slate-700">{candidatePage.items.map(row => <button key={row.id} type="button" className={`group w-full border-l-2 px-4 py-4 text-left transition ${selectedCandidate?.id === row.id ? 'border-l-emerald-500 bg-emerald-50/70 dark:bg-emerald-950/20' : 'border-l-transparent hover:bg-slate-50 dark:hover:bg-slate-900/30'}`} onClick={() => void openCandidate(row.id)}><div className="flex items-center justify-between gap-4"><strong className="min-w-0 truncate text-[15px] text-slate-950 group-hover:text-emerald-800 dark:text-white dark:group-hover:text-emerald-200">{row.intent || '未分类意图'}</strong><AgentStatusTag value={row.status}/></div>{row.proposed_rule && <p className="mt-1.5 line-clamp-2 text-[12px] leading-5 text-slate-500 dark:text-slate-400">{row.proposed_rule}</p>}<div className="mt-3 flex flex-wrap items-center gap-y-1 text-[11px] text-slate-400">{[['支持', row.support_count], ['冲突', row.conflict_count], ['置信度', `${Math.round(row.confidence * 100)}%`], ['风险', row.risk_level]].map(([label, value], index) => <span key={label} className="inline-flex items-baseline whitespace-nowrap">{index > 0 && <i className="mx-3 h-3 w-px bg-slate-200 dark:bg-slate-700"/>}<span>{label}</span><b className={`ml-1.5 text-[12px] ${label === '冲突' && row.conflict_count || label === '风险' && row.risk_level === 'high' ? 'text-amber-700 dark:text-amber-300' : 'text-slate-800 dark:text-slate-100'}`}>{value}</b></span>)}</div></button>)}</div>}
          </DataPane>
          <DataPane title={selectedCandidate?.intent || '候选审阅'} eyebrow="证据与决策" meta={selectedCandidate && <AgentStatusTag value={selectedCandidate.status}/>} footer={selectedCandidate ? <div className="flex items-center justify-between gap-4"><ListPagination page={evidencePage.currentPage} totalPages={evidencePage.totalPages} total={evidence.length} onChange={value => setPage('evidence', value)}/><div className="flex shrink-0 gap-2"><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform('one-time', () => rejectPolicyCandidate(selectedCandidate.id, '审核标记为一次性特例', true))}>一次性特例</button><button type="button" className="rounded-lg border border-rose-300 bg-white px-3 py-2 text-sm font-semibold text-rose-700 transition hover:bg-rose-50 dark:bg-slate-800" disabled={!!busy} onClick={() => void perform('reject', () => rejectPolicyCandidate(selectedCandidate.id, '人工审核拒绝'))}>拒绝</button><button type="button" className={agentPrimaryButtonClass} disabled={!!busy || !reviewText.trim()} onClick={() => void perform('approve', () => approvePolicyCandidate(selectedCandidate.id, { instructions: reviewText.trim(), merge_policy_key: mergeKey || undefined }))}>通过并发布</button></div></div> : undefined}>
            {!selectedCandidate ? <CompactEmpty title="选择候选查看证据" description="审核前确认触发条件、来源消息和风险提示。"/> : <div className="space-y-4"><section className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-700 dark:bg-slate-900/30"><p className="text-[10px] font-bold uppercase tracking-[0.16em] text-slate-400">候选规则</p><p className="mt-2 text-sm leading-6 text-slate-700 dark:text-slate-200">{selectedCandidate.proposed_rule || '未提供规则摘要'}</p></section><section><div className="mb-2 flex items-center justify-between"><h3 className="text-sm font-bold text-slate-950 dark:text-white">脱敏证据</h3><span className="text-xs text-slate-400">当前页 {evidencePage.items.length} 条</span></div>{evidence.length === 0 ? <CompactEmpty title="没有可展示证据" description="该候选未返回脱敏消息证据。"/> : <div className="space-y-3">{evidencePage.items.map(item => <article key={item.message_id} className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-800"><dl><LabeledValue label="买家问题" value={item.buyer_question_context || '无可用前序问题'}/><LabeledValue label="卖家回复" value={item.seller_reply}/><LabeledValue label="内容来源" value={originLabel[item.content_origin] || item.content_origin}/><LabeledValue label="来源置信度" value={item.origin_confidence}/></dl></article>)}</div>}</section><div className="grid grid-cols-[minmax(0,1.4fr)_minmax(240px,.6fr)] gap-4"><label className="block text-xs font-bold text-slate-600 dark:text-slate-300">审核后的正式指令<textarea className={`${agentFieldClass} min-h-32 resize-none leading-6`} value={reviewText} onChange={event => setReviewText(event.target.value)} maxLength={4000}/></label><label className="block text-xs font-bold text-slate-600 dark:text-slate-300">发布方式<select className={agentFieldClass} value={mergeKey} onChange={event => setMergeKey(event.target.value)}><option value="">发布为新的独立策略</option>{mergeTargets.map(row => <option key={row.policy_key} value={row.policy_key}>合并到：{policyDisplayTitle(row.instructions)} · v{row.version}</option>)}</select><span className="mt-2 block font-normal leading-5 text-slate-400">合并会创建已有策略的新版本，并保留历史审核记录。</span></label></div></div>}
          </DataPane>
        </div>}

        {view === 'policies' && <div className="h-full min-h-0"><DataPane title="版本化正式策略" eyebrow="正式策略库" meta={<span className="text-xs font-semibold text-slate-400">仅召回已发布、未过期、作用域匹配的版本</span>} footer={pagination('policies', policyPage, policies.length)}>
          {policies.length === 0 ? <CompactEmpty title="暂无正式策略" description="候选通过人工审核后才会发布。"/> : <div className="grid gap-4 xl:grid-cols-2">{policyPage.items.map(row => <article key={row.id} className="flex min-w-0 flex-col rounded-2xl border border-slate-200 bg-white p-5 shadow-sm shadow-slate-950/[0.025] dark:border-slate-700 dark:bg-slate-900/25"><div className="flex items-start justify-between gap-5"><div className="min-w-0"><p className="text-[10px] font-bold uppercase tracking-[0.18em] text-emerald-700 dark:text-emerald-300">策略系列</p><h3 className="mt-1.5 line-clamp-2 text-[15px] font-bold leading-6 text-slate-950 dark:text-white">{policyDisplayTitle(row.instructions)}</h3></div><AgentStatusTag value={row.status === 'published' && !row.effective_until ? 'enabled' : row.status}/></div><dl className="mt-4 flex flex-wrap items-center border-y border-slate-100 py-3 text-[11px] text-slate-400 dark:border-slate-700/70">{[['版本', `v${row.version}`], ['优先级', row.priority], ['生效', localTime(row.effective_from)], ['失效', localTime(row.effective_until)]].map(([label, value], index) => <div key={label} className="inline-flex items-baseline whitespace-nowrap">{index > 0 && <i className="mx-4 h-3 w-px bg-slate-200 dark:bg-slate-700"/>}<dt>{label}</dt><dd className="ml-1.5 font-bold tabular-nums text-slate-700 dark:text-slate-200">{value}</dd></div>)}</dl><div className="my-4 flex-1 border-l-2 border-emerald-400 pl-4"><p className="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">正式指令</p><p className="mt-2 line-clamp-5 text-[14px] leading-6 text-slate-700 dark:text-slate-200">{row.instructions}</p></div><div className="flex items-center justify-between gap-3"><span className="text-[11px] font-semibold text-slate-400">人工审核发布 · 历史版本可追溯</span>{row.status === 'published' && !row.effective_until && <div className="flex gap-2"><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => setPolicyRevision(row)}>修订新版本</button><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform(`disable-${row.id}`, () => disableReviewedPolicy(row.id))}>停用此版本</button></div>}</div></article>)}</div>}
        </DataPane></div>}
      </main>
      {originReview && <div className="fixed inset-0 z-[80] grid place-items-center bg-slate-950/35 p-6 backdrop-blur-[2px]" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setOriginReview(null) }}>
        <section className="w-full max-w-lg overflow-hidden rounded-3xl border border-white/70 bg-white shadow-2xl shadow-slate-950/25 dark:border-slate-700 dark:bg-slate-900" role="dialog" aria-modal="true" aria-labelledby="origin-review-title">
          <header className="border-b border-slate-200 px-6 py-5 dark:border-slate-700">
            <p className="text-[10px] font-extrabold uppercase tracking-[0.2em] text-amber-600 dark:text-amber-300">Source review</p>
            <h2 id="origin-review-title" className="mt-1 text-lg font-bold text-slate-950 dark:text-white">确认这条是人工回复？</h2>
          </header>
          <div className="space-y-4 px-6 py-5">
            <blockquote className="rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-[15px] leading-6 text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/35 dark:text-emerald-50">{originReview.content || '（非文本消息）'}</blockquote>
            <div className="grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-xl bg-slate-50 px-3 py-2.5 dark:bg-slate-800"><span className="text-slate-400">当前来源</span><strong className="mt-1 block text-slate-800 dark:text-slate-100">{originLabel[originReview.content_origin] || originReview.content_origin}</strong></div>
              <div className="rounded-xl bg-slate-50 px-3 py-2.5 dark:bg-slate-800"><span className="text-slate-400">确认后</span><strong className="mt-1 block text-emerald-700 dark:text-emerald-300">可作为人工策略证据</strong></div>
            </div>
            <p className="text-xs leading-5 text-slate-500 dark:text-slate-400">只在你确定该消息由卖家人工发送时确认。系统会保留管理员、时间与校正原因，不会自动升级其他未知消息。</p>
          </div>
          <footer className="flex items-center justify-end gap-2 border-t border-slate-200 bg-slate-50/80 px-6 py-4 dark:border-slate-700 dark:bg-slate-800/60">
            <button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => setOriginReview(null)}>取消</button>
            <button type="button" className={agentPrimaryButtonClass} disabled={!!busy} onClick={() => void confirmHumanOrigin()}>{busy === `origin-${originReview.id}` ? <Loader2 className="animate-spin" size={15}/> : <ShieldCheck size={15}/>} 确认为人工回复</button>
          </footer>
        </section>
      </div>}
      {policyRevision && <div className="fixed inset-0 z-[80] grid place-items-center bg-slate-950/35 p-6 backdrop-blur-[2px]" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) setPolicyRevision(null) }}>
        <form className="w-full max-w-2xl overflow-hidden rounded-3xl border border-white/70 bg-white shadow-2xl shadow-slate-950/25 dark:border-slate-700 dark:bg-slate-900" role="dialog" aria-modal="true" aria-labelledby="policy-revision-title" onSubmit={event => {
          event.preventDefault()
          const instructions = String(new FormData(event.currentTarget).get('instructions') || '').trim()
          if (instructions) void submitPolicyRevision(instructions)
        }}>
          <header className="border-b border-slate-200 px-6 py-5 dark:border-slate-700">
            <p className="text-[10px] font-extrabold uppercase tracking-[0.2em] text-emerald-600 dark:text-emerald-300">Versioned review</p>
            <h2 id="policy-revision-title" className="mt-1 text-lg font-bold text-slate-950 dark:text-white">修订正式策略 · v{policyRevision.version + 1}</h2>
          </header>
          <div className="space-y-4 px-6 py-5">
            <label className="block text-xs font-bold text-slate-600 dark:text-slate-300">审核后的正式指令<textarea name="instructions" aria-label="修订后的正式指令" className={`${agentFieldClass} min-h-40 resize-none leading-6`} defaultValue={policyRevision.instructions} maxLength={4000} required/></label>
            <p className="text-xs leading-5 text-slate-500 dark:text-slate-400">发布后会创建同一策略系列的新版本，并自动结束当前版本的生效时间；候选、审核人与历史版本都会保留。</p>
          </div>
          <footer className="flex items-center justify-end gap-2 border-t border-slate-200 bg-slate-50/80 px-6 py-4 dark:border-slate-700 dark:bg-slate-800/60">
            <button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => setPolicyRevision(null)}>取消</button>
            <button type="submit" className={agentPrimaryButtonClass} disabled={!!busy}>{busy === `revise-${policyRevision.id}` ? <Loader2 className="animate-spin" size={15}/> : <BookOpenCheck size={15}/>}发布 v{policyRevision.version + 1}</button>
          </footer>
        </form>
      </div>}
    </div>
  </AgentPageShell>
}

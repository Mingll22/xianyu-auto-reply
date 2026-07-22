import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  Activity,
  Archive,
  BookOpenCheck,
  Check,
  ChevronDown,
  ChevronRight,
  Database,
  History,
  Loader2,
  MessageCircleQuestion,
  MessagesSquare,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Sparkles,
  Wand2,
} from 'lucide-react'
import { getConversations, type ChatAccount, type Conversation } from '@/api/chatNew'
import {
  approvePolicyCandidate,
  correctMessageOrigin,
  createCandidateFromUnanswered,
  disableReviewedPolicy,
  dismissUnansweredReview,
  generatePolicyCandidates,
  getPolicyCandidate,
  getSyncOverview,
  getSyncQueue,
  getSyncQueueDetail,
  getSyncStatus,
  getUnansweredReview,
  listAmbiguousMessages,
  listCanonicalConversations,
  listCanonicalMessages,
  listPolicyCandidates,
  listReviewedPolicies,
  listUnansweredReviews,
  rejectPolicyCandidate,
  reviseReviewedPolicy,
  retrySyncQueueJob,
  syncAccounts as syncAccountHistory,
  syncConversationMessages,
  type CanonicalConversation,
  type CanonicalMessage,
  type PolicyCandidate,
  type ReviewedPolicy,
  type SyncRun,
  type SyncQueueDetail,
  type SyncQueueItem,
  type SyncQueuePage,
  type SyncOverview,
  type SyncOverviewAccount,
  type SyncStatus,
  type UnansweredReview,
} from '@/api/conversationSync'
import { getApiErrorMessage } from '@/utils/request'
import {
  AgentFeedbackNotice,
  AgentPageHeader,
  AgentPageShell,
  AgentStatusTag,
  SafeErrorPanel,
  agentFieldClass,
  agentPrimaryButtonClass,
  agentSecondaryButtonClass,
} from './AgentPageLayout'

type Workspace = 'sync' | 'improve' | 'history' | 'review' | 'published'

const PAGE_SIZE = 8
const localTime = (value?: string | null) => value ? new Date(/(?:Z|[+-]\d{2}:?\d{2})$/.test(value) ? value : `${value}Z`).toLocaleString('zh-CN', { hour12: false }) : '—'
const originLabel: Record<string, string> = {
  human: '可信人工', agent_ai: 'AI 生成', agent_ai_edited: '人工改写', rule_template: '规则模板', imported_unknown: '来源未知', system: '系统',
}
const intentLabel: Record<string, string> = { general: '通用咨询', price: '价格议价', inventory: '库存', shipping: '发货运费', after_sales: '售后退货' }
const stageLabel: Record<string, string> = { reply_validation: '回复校验', tool_grounding: '商品工具', provider: '模型调用', answer_deferred: '回答留待改进' }
const confidenceLabel: Record<string, string> = { high: '高置信', medium: '中置信', low: '低置信' }
const reconciliationLabel: Record<string, string> = { matched: '已匹配', ambiguous: '待核对', unmatched: '未匹配' }
const syncStateLabel: Record<string, string> = { never: '尚未同步', queued: '排队中', running: '同步中', completed: '已完成', partial: '待续传', failed: '异常' }

export const policyDisplayTitle = (instructions: string) => {
  const normalized = instructions.replace(/\s+/g, ' ').trim()
  if (!normalized) return '未命名回复策略'
  const first = normalized.split(/[。；;\n]/, 1)[0] || normalized
  return first.length > 34 ? `${first.slice(0, 34)}…` : first
}

export const canConfirmHumanOrigin = (message: CanonicalMessage) => (
  message.sender_role === 'seller'
  && !message.is_recalled
  && message.origin_confidence !== 'high'
  && ['ambiguous', 'unmatched'].includes(message.reconciliation_status)
)

export function conversationDisplayName(live?: Conversation, canonical?: CanonicalConversation) {
  return live?.otherUserName?.trim() || canonical?.counterparty_name?.trim() || live?.itemTitle?.trim() || canonical?.item_title?.trim() || '未命名会话'
}

export function paginateItems<T>(items: T[], page: number, pageSize = PAGE_SIZE) {
  const totalPages = Math.max(1, Math.ceil(items.length / pageSize))
  const currentPage = Math.min(Math.max(1, page), totalPages)
  return { currentPage, totalPages, items: items.slice((currentPage - 1) * pageSize, currentPage * pageSize) }
}

function Pane({ title, meta, actions, children, className = '' }: { title: string; meta?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`flex min-h-0 min-w-0 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm shadow-slate-950/[0.03] dark:border-slate-700 dark:bg-slate-800 ${className}`}>
    <header className="flex min-h-14 shrink-0 items-center justify-between gap-3 border-b border-slate-200 px-4 dark:border-slate-700">
      <div className="flex min-w-0 items-center gap-2"><h2 className="truncate text-sm font-bold text-slate-950 dark:text-white">{title}</h2>{meta}</div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
    <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-gutter:stable]">{children}</div>
  </section>
}

function Empty({ title, detail }: { title: string; detail: string }) {
  return <div className="grid min-h-52 place-items-center px-6 text-center"><div><MessageCircleQuestion className="mx-auto text-slate-300" size={28}/><p className="mt-3 text-sm font-bold text-slate-800 dark:text-slate-100">{title}</p><p className="mt-1 max-w-sm text-xs leading-5 text-slate-500 dark:text-slate-400">{detail}</p></div></div>
}

function Badge({ children, tone = 'slate' }: { children: ReactNode; tone?: 'slate' | 'amber' | 'emerald' | 'rose' | 'sky' }) {
  const tones = {
    slate: 'bg-slate-100 text-slate-700 dark:bg-slate-700 dark:text-slate-200',
    amber: 'bg-amber-100 text-amber-900 dark:bg-amber-950/60 dark:text-amber-200',
    emerald: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200',
    rose: 'bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200',
    sky: 'bg-sky-100 text-sky-800 dark:bg-sky-950/60 dark:text-sky-200',
  }
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-bold ${tones[tone]}`}>{children}</span>
}

export function ConversationPolicyPage() {
  const [workspace, setWorkspace] = useState<Workspace>('sync')
  const [accounts, setAccounts] = useState<ChatAccount[]>([])
  const [accountId, setAccountId] = useState('')
  const [syncOverview, setSyncOverview] = useState<SyncOverview>({ summary: { account_total: 0, account_completed: 0, account_attention: 0, conversation_total: 0, message_total: 0 }, items: [] })
  const [syncStatus, setSyncStatus] = useState<SyncStatus[]>([])
  const [syncQueue, setSyncQueue] = useState<SyncQueuePage>({ summary: { queued: 0, running: 0, failed: 0, completed: 0 }, items: [] })
  const [expandedQueueIds, setExpandedQueueIds] = useState<Set<string>>(new Set())
  const [queueDetails, setQueueDetails] = useState<Record<string, SyncQueueDetail>>({})
  const autoExpandedQueueRef = useRef(false)
  const [conversations, setConversations] = useState<CanonicalConversation[]>([])
  const [liveConversations, setLiveConversations] = useState<Record<string, Conversation>>({})
  const [selectedConversation, setSelectedConversation] = useState<number | null>(null)
  const [messages, setMessages] = useState<CanonicalMessage[]>([])
  const [ambiguous, setAmbiguous] = useState<CanonicalMessage[]>([])
  const [unanswered, setUnanswered] = useState<UnansweredReview[]>([])
  const [selectedUnanswered, setSelectedUnanswered] = useState<UnansweredReview | null>(null)
  const [candidates, setCandidates] = useState<PolicyCandidate[]>([])
  const [selectedCandidate, setSelectedCandidate] = useState<PolicyCandidate | null>(null)
  const [policies, setPolicies] = useState<ReviewedPolicy[]>([])
  const [selectedPolicy, setSelectedPolicy] = useState<ReviewedPolicy | null>(null)
  const [search, setSearch] = useState('')
  const [answerDraft, setAnswerDraft] = useState('')
  const [intent, setIntent] = useState('general')
  const [reviewText, setReviewText] = useState('')
  const [revisionText, setRevisionText] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<string | null>(null)

  const load = useCallback(async () => {
    setError(null)
    try {
      const overviewPage = await getSyncOverview()
      const allowedIds = new Set(overviewPage.items.map(row => row.account_id))
      const scopedAccounts: ChatAccount[] = overviewPage.items.map(row => ({
        account_id: row.account_id,
        display_name: row.display_name,
        remark: '',
        connected: row.account_connected,
        status: row.account_status,
      }))
      const resolved = allowedIds.has(accountId) ? accountId : scopedAccounts[0]?.account_id || ''
      setAccounts(scopedAccounts)
      setSyncOverview(overviewPage)
      if (accountId !== resolved) setAccountId(resolved)
      const [status, queuePage, conversationPage, ambiguousPage, unansweredPage, candidatePage, policyPage] = await Promise.all([
        getSyncStatus(resolved || undefined), getSyncQueue(), listCanonicalConversations(resolved || undefined, 50, 0),
        listAmbiguousMessages(), listUnansweredReviews('open', 50, 0), listPolicyCandidates('pending', 50, 0), listReviewedPolicies(),
      ])
      setSyncStatus(status.items); setSyncQueue(queuePage); setConversations(conversationPage.items); setAmbiguous(ambiguousPage.items)
      setUnanswered(unansweredPage.items); setCandidates(candidatePage.items); setPolicies(policyPage.items)
    } catch (reason) { setError(getApiErrorMessage(reason, '工作台数据加载失败')) }
  }, [accountId])

  const loadSyncProgress = useCallback(async () => {
    try {
      const [overviewPage, status, queuePage, conversationPage] = await Promise.all([
        getSyncOverview(),
        getSyncStatus(accountId || undefined),
        getSyncQueue(),
        listCanonicalConversations(accountId || undefined, 50, 0),
      ])
      setSyncOverview(overviewPage)
      setSyncStatus(status.items)
      setSyncQueue(queuePage)
      setConversations(conversationPage.items)
      if (expandedQueueIds.size) {
        const details = await Promise.all([...expandedQueueIds].map(id => getSyncQueueDetail(id)))
        setQueueDetails(Object.fromEntries(details.map(detail => [detail.job.sync_run_id, detail])))
      }
    } catch (reason) {
      setError(getApiErrorMessage(reason, '同步进度刷新失败'))
    }
  }, [accountId, expandedQueueIds])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (autoExpandedQueueRef.current || expandedQueueIds.size) return
    const firstFailure = syncQueue.items.find(row => ['failed', 'partial'].includes(row.status))
    if (!firstFailure) return
    autoExpandedQueueRef.current = true
    setExpandedQueueIds(new Set([firstFailure.sync_run_id]))
    void getSyncQueueDetail(firstFailure.sync_run_id)
      .then(detail => setQueueDetails(current => ({ ...current, [firstFailure.sync_run_id]: detail })))
      .catch(() => undefined)
  }, [expandedQueueIds.size, syncQueue.items])
  useEffect(() => {
    if (!(syncQueue.summary.queued || syncQueue.summary.running)) return
    let stopped = false
    let timer = 0
    const schedule = () => {
      timer = window.setTimeout(async () => {
        await loadSyncProgress()
        if (!stopped) schedule()
      }, document.hidden ? 30000 : 5000)
    }
    const onVisibilityChange = () => {
      window.clearTimeout(timer)
      if (!document.hidden) void loadSyncProgress()
      schedule()
    }
    document.addEventListener('visibilitychange', onVisibilityChange)
    schedule()
    return () => {
      stopped = true
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [loadSyncProgress, syncQueue.summary.queued, syncQueue.summary.running])
  useEffect(() => {
    if (!accountId) return setLiveConversations({})
    let active = true
    void getConversations(accountId, undefined, 100).then(page => {
      if (active) setLiveConversations(Object.fromEntries(page.conversations.map(row => [row.cid, row])))
    }).catch(() => { if (active) setLiveConversations({}) })
    return () => { active = false }
  }, [accountId])
  useEffect(() => {
    setSelectedConversation(null)
    setMessages([])
  }, [accountId])
  useEffect(() => {
    if (!selectedConversation) return setMessages([])
    void listCanonicalMessages(selectedConversation).then(row => setMessages(row.items)).catch(reason => setError(getApiErrorMessage(reason, '消息加载失败')))
  }, [selectedConversation])

  const perform = async (key: string, action: () => Promise<unknown>, success: string) => {
    setBusy(key); setError(null); setFeedback(null)
    try { await action(); setFeedback(success); await load() } catch (reason) { setError(getApiErrorMessage(reason, '操作失败')) } finally { setBusy('') }
  }
  const toggleQueue = async (syncRunId: string) => {
    if (expandedQueueIds.has(syncRunId)) {
      setExpandedQueueIds(current => {
        const next = new Set(current); next.delete(syncRunId); return next
      })
      return
    }
    setExpandedQueueIds(current => new Set(current).add(syncRunId))
    if (!queueDetails[syncRunId]) {
      try {
        const detail = await getSyncQueueDetail(syncRunId)
        setQueueDetails(current => ({ ...current, [syncRunId]: detail }))
      } catch (reason) { setError(getApiErrorMessage(reason, '任务详情加载失败')) }
    }
  }
  const openUnanswered = async (row: UnansweredReview) => {
    setBusy(`unanswered-${row.id}`)
    try {
      const detail = await getUnansweredReview(row.id)
      setSelectedUnanswered(detail); setAnswerDraft(''); setIntent(inferIntent(detail.buyer_message))
    } catch (reason) { setError(getApiErrorMessage(reason, '问题上下文加载失败')) } finally { setBusy('') }
  }
  const openCandidate = async (row: PolicyCandidate) => {
    setBusy(`candidate-${row.id}`)
    try { const detail = await getPolicyCandidate(row.id); setSelectedCandidate(detail); setReviewText(detail.response_guideline || '') }
    catch (reason) { setError(getApiErrorMessage(reason, '策略证据加载失败')) } finally { setBusy('') }
  }
  const filteredConversations = useMemo(() => conversations.filter(row => {
    const live = liveConversations[row.platform_conversation_id]
    return !search.trim() || `${conversationDisplayName(live, row)} ${row.item_title || ''} ${row.last_message_preview || ''}`.toLowerCase().includes(search.trim().toLowerCase())
  }), [conversations, liveConversations, search])
  const latestStatus = syncStatus[0]
  const latestRun = syncQueue.items[0]
  const currentConversation = conversations.find(row => row.id === selectedConversation)

  return <AgentPageShell workspace><div className="flex h-full min-h-0 flex-col gap-4">
    <AgentFeedbackNotice message={feedback}/>
    {error && <SafeErrorPanel title="会话学习工作台操作失败" detail={error}/>}
    <AgentPageHeader title="会话与策略" actions={<>
      <select id="conversation-policy-account" name="conversation_policy_account" aria-label="同步账号" className={`${agentFieldClass} !mt-0 h-9 w-48 py-1.5`} value={accountId} onChange={event => setAccountId(event.target.value)}>{accounts.map(row => <option key={row.account_id} value={row.account_id}>{row.display_name || row.remark || row.account_id}</option>)}</select>
      <button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform('refresh', async () => load(), '数据已刷新')}><RefreshCw size={15}/>刷新</button>
      <button type="button" className={agentSecondaryButtonClass} disabled={!accountId || !!busy} onClick={() => void perform('sync-current', () => syncAccountHistory([accountId]), '当前账号已进入同步队列')}>{busy === 'sync-current' ? <Loader2 className="animate-spin" size={15}/> : <MessagesSquare size={15}/>}同步当前账号</button>
      <button type="button" className={agentPrimaryButtonClass} disabled={!accounts.length || !!busy} onClick={() => void perform('sync-all', () => syncAccountHistory(), '全部账号已进入同步队列')}>{busy === 'sync-all' ? <Loader2 className="animate-spin" size={15}/> : <Database size={15}/>}同步全部账号</button>
    </>}/>

    <section className="flex h-12 items-center justify-between rounded-xl border border-slate-200 bg-white px-3 shadow-sm dark:border-slate-700 dark:bg-slate-800">
      <nav className="flex h-full items-center gap-1" aria-label="会话策略工作区">
        {([
          ['sync', '同步中心', syncOverview.summary.account_attention, Activity], ['improve', '回答盲区', unanswered.length, Wand2], ['history', '会话学习', ambiguous.length, History],
          ['review', '策略审核', candidates.length, ShieldCheck], ['published', '已发布策略', policies.filter(row => row.status === 'published' && !row.effective_until).length, BookOpenCheck],
        ] as const).map(([value, label, count, Icon]) => <button key={value} type="button" aria-current={workspace === value ? 'page' : undefined} className={`relative inline-flex h-full items-center gap-2 px-3 text-sm font-semibold transition ${workspace === value ? 'text-emerald-800 dark:text-emerald-200' : 'text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white'}`} onClick={() => setWorkspace(value)}><Icon size={15}/>{label}<Badge tone={count ? 'amber' : 'slate'}>{count}</Badge>{workspace === value && <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-emerald-600"/>}</button>)}
      </nav>
      <div className="flex items-center gap-4 text-xs text-slate-500 dark:text-slate-400"><span className="inline-flex items-center gap-1.5"><span className={`h-2 w-2 rounded-full ${latestStatus?.last_error_code ? 'bg-rose-500' : latestStatus?.last_success_at ? 'bg-emerald-500' : 'bg-slate-300'}`}/>同步 {latestStatus?.last_error_code ? '异常' : latestStatus?.last_success_at ? '正常' : '尚未运行'}</span><span>上次成功 {localTime(latestStatus?.last_success_at)}</span>{latestRun && <span>最近读取 <b className="text-slate-800 dark:text-slate-100">{latestRun.fetched_count}</b> 条</span>}</div>
    </section>

    <main className="min-h-0 flex-1">
      {workspace === 'sync' && <SyncWorkspace overview={syncOverview} selectedAccountId={accountId} onSelectAccount={setAccountId} conversations={conversations} queue={syncQueue} expandedQueueIds={expandedQueueIds} queueDetails={queueDetails} onToggleQueue={syncRunId => void toggleQueue(syncRunId)} onRetry={job => void perform(`retry-${job.sync_run_id}`, () => retrySyncQueueJob(job.sync_run_id), '失败任务已重新进入队列')} busy={busy} />}
      {workspace === 'improve' && <div className="grid h-full min-h-0 grid-cols-[minmax(300px,.72fr)_minmax(430px,1.08fr)_minmax(330px,.78fr)] gap-3">
        <Pane title="待改进问题" meta={<Badge tone={unanswered.length ? 'amber' : 'emerald'}>{unanswered.length} 条</Badge>}>
          {unanswered.length === 0 ? <Empty title="当前没有回答盲区" detail="模型失败或只能保守回答时，会把原问题、上下文和安全商品证据放到这里。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{unanswered.map(row => <button key={row.id} type="button" className={`w-full px-4 py-3 text-left transition ${selectedUnanswered?.id === row.id ? 'bg-emerald-50 dark:bg-emerald-950/25' : 'hover:bg-slate-50 dark:hover:bg-slate-900/30'}`} onClick={() => void openUnanswered(row)}><div className="flex items-center justify-between gap-3"><Badge tone={row.failure_stage === 'answer_deferred' ? 'amber' : 'rose'}>{stageLabel[row.failure_stage] || row.failure_stage}</Badge><time className="text-[10px] text-slate-400">{localTime(row.created_at)}</time></div><p className="mt-2 line-clamp-3 text-sm font-semibold leading-5 text-slate-900 dark:text-white">{row.buyer_message}</p><div className="mt-2 flex items-center justify-between text-[11px] text-slate-400"><span>Run #{row.agent_run_id}</span><ChevronRight size={14}/></div></button>)}</div>}
        </Pane>
        <Pane title="问题现场" meta={selectedUnanswered && <Badge tone="sky">Run #{selectedUnanswered.agent_run_id}</Badge>}>
          {!selectedUnanswered ? <Empty title="选择一条待改进问题" detail="这里会还原买家原话、当时上下文和安全商品证据，不展示系统 Prompt 或模型推理。"/> : <div className="space-y-5 p-5"><section><p className="text-xs font-bold text-slate-500">买家原话</p><blockquote className="mt-2 rounded-xl bg-slate-950 px-4 py-3 text-[15px] leading-6 text-white">{selectedUnanswered.buyer_message}</blockquote></section><section><div className="flex items-center justify-between"><p className="text-xs font-bold text-slate-500">当时对话</p><span className="text-[11px] text-slate-400">{selectedUnanswered.context_messages?.length || 0} 条</span></div><div className="mt-2 space-y-2">{selectedUnanswered.context_messages?.map((row, index) => <div key={`${row.external_message_id || index}`} className={`max-w-[86%] rounded-xl px-3 py-2 text-sm leading-5 ${row.role === 'user' ? 'bg-slate-100 text-slate-800 dark:bg-slate-700 dark:text-slate-100' : 'ml-auto bg-emerald-50 text-emerald-950 dark:bg-emerald-950/40 dark:text-emerald-100'}`}><span className="mb-1 block text-[10px] font-bold opacity-55">{row.role === 'user' ? '买家' : '卖家'} · {row.origin || '历史'}</span>{row.content}</div>)}</div></section><section><p className="text-xs font-bold text-slate-500">安全商品证据</p>{selectedUnanswered.product_evidence?.length ? <pre className="mt-2 max-h-52 overflow-auto rounded-xl bg-slate-100 p-3 text-xs leading-5 text-slate-700 dark:bg-slate-900 dark:text-slate-200">{JSON.stringify(selectedUnanswered.product_evidence, null, 2)}</pre> : <p className="mt-2 rounded-xl border border-dashed border-slate-300 px-3 py-4 text-xs text-slate-500">当时没有可用商品证据</p>}</section></div>}
        </Pane>
        <Pane title="沉淀回答方式" meta={<Badge tone="emerald">人工编写</Badge>}>
          {!selectedUnanswered ? <Empty title="先选择问题" detail="写下真人卖家会怎么回答，再送到策略审核队列。"/> : <div className="space-y-4 p-4"><label className="block text-xs font-bold text-slate-600 dark:text-slate-300">归类<select className={agentFieldClass} value={intent} onChange={event => setIntent(event.target.value)}>{Object.entries(intentLabel).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><label className="block text-xs font-bold text-slate-600 dark:text-slate-300">真人卖家会怎么说<textarea className={`${agentFieldClass} min-h-44 resize-y text-[15px] leading-6`} value={answerDraft} onChange={event => setAnswerDraft(event.target.value)} maxLength={2000} placeholder="写自然口语，不写规则说明。例如：这款现在有货，你要哪个颜色？"/></label><div className="rounded-xl bg-slate-50 p-3 text-xs leading-5 text-slate-600 dark:bg-slate-900/40 dark:text-slate-300"><strong className="text-slate-900 dark:text-white">送审后：</strong>它会成为待审核策略，不会直接进入模型。只有人工审批发布后，Runtime 才会按意图召回。</div><div className="flex justify-end gap-2"><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform('dismiss', async () => { await dismissUnansweredReview(selectedUnanswered.id, '人工判断无需沉淀'); setSelectedUnanswered(null); setAnswerDraft('') }, '已忽略该问题')}><Archive size={15}/>无需沉淀</button><button type="button" className={agentPrimaryButtonClass} disabled={!!busy || !answerDraft.trim()} onClick={() => void perform('promote', async () => { await createCandidateFromUnanswered(selectedUnanswered.id, { response_guideline: answerDraft.trim(), intent }); setSelectedUnanswered(null); setAnswerDraft(''); setWorkspace('review') }, '已送入策略审核队列')}><Sparkles size={15}/>送入审核</button></div></div>}
        </Pane>
      </div>}

      {workspace === 'history' && <div className="grid h-full min-h-0 grid-cols-[320px_minmax(520px,1fr)_320px] gap-3">
        <Pane title="历史会话" actions={<label className="relative block"><Search className="absolute left-2.5 top-2.5 text-slate-400" size={14}/><input id="conversation-policy-search" name="conversation_policy_search" aria-label="搜索历史会话" className="h-9 w-40 rounded-lg border border-slate-300 bg-white pl-8 pr-2 text-xs outline-none focus:border-emerald-500 dark:border-slate-600 dark:bg-slate-900" value={search} onChange={event => setSearch(event.target.value)} placeholder="买家或商品"/></label>}>
          {filteredConversations.length === 0 ? <Empty title="没有可展示会话" detail="先同步会话列表，或调整搜索词。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{filteredConversations.map(row => { const live = liveConversations[row.platform_conversation_id]; return <button key={row.id} type="button" className={`w-full px-4 py-3 text-left ${selectedConversation === row.id ? 'bg-emerald-50 dark:bg-emerald-950/25' : 'hover:bg-slate-50 dark:hover:bg-slate-900/30'}`} onClick={() => setSelectedConversation(row.id)}><p className="truncate text-sm font-bold text-slate-900 dark:text-white">{conversationDisplayName(live, row)}</p><p className="mt-1 line-clamp-1 text-xs text-slate-500">{row.item_title || row.last_message_preview || '没有预览'}</p><div className="mt-2 flex justify-between text-[10px] text-slate-400"><span>{row.needs_message_sync ? '待同步消息' : '消息已同步'}</span><time>{localTime(row.last_message_at)}</time></div></button>})}</div>}
        </Pane>
        <Pane title={currentConversation ? conversationDisplayName(liveConversations[currentConversation.platform_conversation_id], currentConversation) : '统一消息流'} actions={currentConversation && <button type="button" className={agentPrimaryButtonClass} disabled={!!busy} onClick={() => void perform('sync-messages', async () => { await syncConversationMessages(currentConversation.account_id, currentConversation.platform_conversation_id); const refreshed = await listCanonicalMessages(currentConversation.id); setMessages(refreshed.items) }, '消息同步完成')}><RefreshCw size={14}/>同步消息</button>}>
          {messages.length === 0 ? <Empty title="选择会话查看聊天" detail="这里只展示 Canonical Store 的统一消息，不拼接 Draft 或 Run。"/> : <div className="space-y-3 p-5">{messages.map(message => { const seller = message.sender_role === 'seller'; return <article key={message.id} className={`max-w-[74%] ${seller ? 'ml-auto' : ''}`}><div className="mb-1 flex items-center gap-2 px-1 text-[10px] text-slate-400"><b className="text-slate-600 dark:text-slate-300">{seller ? '卖家' : '买家'}</b><span>{originLabel[message.content_origin] || message.content_origin}</span><time className="ml-auto">{localTime(message.remote_created_at)}</time></div><div className={`rounded-2xl px-4 py-3 text-[15px] leading-6 ${seller ? 'rounded-tr-md bg-emerald-700 text-white' : 'rounded-tl-md bg-slate-100 text-slate-900 dark:bg-slate-700 dark:text-white'}`}>{message.is_recalled ? '（消息已撤回）' : message.content || `［${message.message_type}］`}</div></article>})}</div>}
        </Pane>
        <Pane title="来源核对" meta={<Badge tone={ambiguous.length ? 'amber' : 'emerald'}>{ambiguous.length} 条</Badge>}>
          {ambiguous.length === 0 ? <Empty title="来源都已明确" detail="来源未知的卖家消息不会自动当成人工经验。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{ambiguous.map(row => <article key={row.id} className="p-4"><p className="line-clamp-3 text-sm leading-5 text-slate-800 dark:text-slate-100">{row.content}</p><div className="mt-3 flex items-center justify-between"><Badge tone="amber">{confidenceLabel[row.origin_confidence] || row.origin_confidence} · {reconciliationLabel[row.reconciliation_status] || row.reconciliation_status}</Badge>{canConfirmHumanOrigin(row) && <button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform(`origin-${row.id}`, () => correctMessageOrigin(row.id, '管理员在会话学习工作台确认人工来源'), '已确认为人工回复')}><Check size={14}/>确认人工</button>}</div></article>)}</div>}
        </Pane>
      </div>}

      {workspace === 'review' && <div className="grid h-full min-h-0 grid-cols-[380px_minmax(560px,1fr)] gap-3">
        <Pane title="待审核策略" meta={<Badge tone={candidates.length ? 'amber' : 'emerald'}>{candidates.length} 条</Badge>} actions={<button type="button" className={agentSecondaryButtonClass} disabled={!selectedConversation || !!busy} onClick={() => void perform('mine', () => generatePolicyCandidates(selectedConversation ? [selectedConversation] : []), '已从所选会话提炼候选')}><Sparkles size={14}/>从所选会话提炼</button>}>
          {candidates.length === 0 ? <Empty title="没有待审核策略" detail="可从人工会话提炼，也可从回答盲区送入。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{candidates.map(row => <button key={row.id} type="button" className={`w-full p-4 text-left ${selectedCandidate?.id === row.id ? 'bg-emerald-50 dark:bg-emerald-950/25' : 'hover:bg-slate-50 dark:hover:bg-slate-900/30'}`} onClick={() => void openCandidate(row)}><div className="flex items-center justify-between gap-3"><strong className="text-sm text-slate-900 dark:text-white">{intentLabel[row.intent] || row.intent}</strong><Badge tone={row.risk_level === 'high' ? 'amber' : 'slate'}>{row.candidate_type === 'unanswered_resolution' ? '盲区改进' : '人工会话'}</Badge></div><p className="mt-2 line-clamp-2 text-xs leading-5 text-slate-500">{row.proposed_rule || '打开查看完整建议'}</p><div className="mt-2 flex gap-3 text-[10px] text-slate-400"><span>证据 {row.support_count}</span><span>冲突 {row.conflict_count}</span><span>置信 {Math.round(row.confidence * 100)}%</span></div></button>)}</div>}
        </Pane>
        <Pane title={selectedCandidate ? `${intentLabel[selectedCandidate.intent] || selectedCandidate.intent} · 策略审阅` : '策略证据与发布'} meta={selectedCandidate && <AgentStatusTag value={selectedCandidate.status}/>}>
          {!selectedCandidate ? <Empty title="选择一条策略候选" detail="对照问题现场、人工回复和约束，编辑后再发布。"/> : <div className="grid h-full min-h-0 grid-cols-[minmax(0,1fr)_360px]"><div className="min-h-0 overflow-y-auto p-5"><section className="rounded-xl bg-slate-50 p-4 dark:bg-slate-900/40"><p className="text-xs font-bold text-slate-500">触发与建议</p><p className="mt-2 text-sm leading-6 text-slate-800 dark:text-slate-100">{selectedCandidate.proposed_rule}</p></section>{selectedCandidate.unanswered_review && <section className="mt-4"><p className="text-xs font-bold text-slate-500">回答盲区原话</p><blockquote className="mt-2 rounded-xl bg-slate-950 px-4 py-3 text-sm leading-6 text-white">{selectedCandidate.unanswered_review.buyer_message}</blockquote></section>}<section className="mt-4"><p className="text-xs font-bold text-slate-500">人工会话证据</p>{selectedCandidate.evidence?.length ? <div className="mt-2 space-y-2">{selectedCandidate.evidence.map(row => <div key={row.message_id} className="rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700"><p className="text-slate-500">买家：{row.buyer_question_context || '无前序文本'}</p><p className="mt-2 font-semibold text-slate-900 dark:text-white">卖家：{row.seller_reply}</p></div>)}</div> : <p className="mt-2 text-xs text-slate-400">该候选来自回答盲区，没有可信人工回复样本。</p>}</section></div><aside className="border-l border-slate-200 p-4 dark:border-slate-700"><label className="block text-xs font-bold text-slate-600 dark:text-slate-300">发布后注入模型的指令<textarea className={`${agentFieldClass} min-h-56 resize-y text-sm leading-6`} value={reviewText} onChange={event => setReviewText(event.target.value)} maxLength={4000}/></label><div className="mt-4 rounded-xl bg-amber-50 p-3 text-xs leading-5 text-amber-900 dark:bg-amber-950/35 dark:text-amber-100"><strong>发布前检查：</strong>必须是可复用的回答方式，不能写一次性价格、库存数量、联系方式或绕过安全规则的内容。</div><div className="mt-5 flex flex-wrap justify-end gap-2"><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform('exception', () => rejectPolicyCandidate(selectedCandidate.id, '仅适用于这一次', true), '已标记为一次性情况')}>仅这一次</button><button type="button" className="inline-flex items-center gap-2 rounded-lg border border-rose-300 bg-white px-3 py-2 text-sm font-semibold text-rose-700 hover:bg-rose-50" disabled={!!busy} onClick={() => void perform('reject', () => rejectPolicyCandidate(selectedCandidate.id, '人工审核拒绝'), '候选已拒绝')}>拒绝</button><button type="button" className={agentPrimaryButtonClass} disabled={!!busy || !reviewText.trim()} onClick={() => void perform('approve', () => approvePolicyCandidate(selectedCandidate.id, { instructions: reviewText.trim() }), '策略已发布')}><BookOpenCheck size={15}/>审批并发布</button></div></aside></div>}
        </Pane>
      </div>}

      {workspace === 'published' && <div className="grid h-full min-h-0 grid-cols-[minmax(520px,1fr)_420px] gap-3">
        <Pane title="已发布策略" meta={<Badge tone="emerald">Runtime 只读取当前版本</Badge>}>
          {policies.length === 0 ? <Empty title="还没有正式策略" detail="候选通过人工审批后才会出现在这里。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{policies.map(row => <button key={row.id} type="button" className={`grid w-full grid-cols-[minmax(0,1fr)_100px_150px] items-center gap-4 px-5 py-4 text-left ${selectedPolicy?.id === row.id ? 'bg-emerald-50 dark:bg-emerald-950/25' : 'hover:bg-slate-50 dark:hover:bg-slate-900/30'}`} onClick={() => { setSelectedPolicy(row); setRevisionText(row.instructions) }}><div><strong className="text-sm text-slate-900 dark:text-white">{policyDisplayTitle(row.instructions)}</strong><p className="mt-1 line-clamp-1 text-xs text-slate-500">{row.instructions}</p></div><span className="text-xs font-bold tabular-nums text-slate-600 dark:text-slate-300">v{row.version}</span><div className="text-right"><AgentStatusTag value={row.status === 'published' && !row.effective_until ? 'enabled' : row.status}/><p className="mt-1 text-[10px] text-slate-400">{localTime(row.effective_from)}</p></div></button>)}</div>}
        </Pane>
        <Pane title="版本维护" meta={selectedPolicy && <Badge tone="sky">v{selectedPolicy.version + 1}</Badge>}>
          {!selectedPolicy ? <Empty title="选择一条正式策略" detail="可修订为新版本或结束当前版本，不会覆盖历史。"/> : <div className="space-y-4 p-4"><div><p className="text-xs font-bold text-slate-500">当前作用域</p><pre className="mt-2 overflow-auto rounded-xl bg-slate-100 p-3 text-xs text-slate-700 dark:bg-slate-900 dark:text-slate-200">{JSON.stringify(selectedPolicy.scope, null, 2)}</pre></div><label className="block text-xs font-bold text-slate-600 dark:text-slate-300">新版本指令<textarea className={`${agentFieldClass} min-h-56 resize-y text-sm leading-6`} value={revisionText} onChange={event => setRevisionText(event.target.value)} maxLength={4000}/></label><div className="flex justify-end gap-2"><button type="button" className={agentSecondaryButtonClass} disabled={!!busy || selectedPolicy.status !== 'published' || !!selectedPolicy.effective_until} onClick={() => void perform('disable', () => disableReviewedPolicy(selectedPolicy.id), '当前策略已停用')}><Archive size={15}/>停用</button><button type="button" className={agentPrimaryButtonClass} disabled={!!busy || !revisionText.trim() || revisionText.trim() === selectedPolicy.instructions} onClick={() => void perform('revise', () => reviseReviewedPolicy(selectedPolicy.id, revisionText.trim()), '新版本已发布')}><BookOpenCheck size={15}/>发布新版本</button></div></div>}
        </Pane>
      </div>}
    </main>
  </div></AgentPageShell>
}

function syncTone(state: string): 'slate' | 'amber' | 'emerald' | 'rose' | 'sky' {
  if (state === 'completed' || state === 'success') return 'emerald'
  if (state === 'failed') return 'rose'
  if (state === 'running' || state === 'queued') return 'sky'
  if (state === 'partial') return 'amber'
  return 'slate'
}

function SyncWorkspace({
  overview,
  selectedAccountId,
  onSelectAccount,
  conversations,
  queue,
  expandedQueueIds,
  queueDetails,
  onToggleQueue,
  onRetry,
  busy,
}: {
  overview: SyncOverview
  selectedAccountId: string
  onSelectAccount: (accountId: string) => void
  conversations: CanonicalConversation[]
  queue: SyncQueuePage
  expandedQueueIds: Set<string>
  queueDetails: Record<string, SyncQueueDetail>
  onToggleQueue: (syncRunId: string) => void
  onRetry: (job: SyncQueueItem) => void
  busy: string
}) {
  const [queueFilter, setQueueFilter] = useState<'all' | 'active' | 'failed' | 'completed'>('all')
  const [expandedConversations, setExpandedConversations] = useState<Set<number>>(new Set())
  const selected = overview.items.find(row => row.account_id === selectedAccountId)
  const filteredQueue = queue.items.filter(job => queueFilter === 'all'
    || (queueFilter === 'active' && ['queued', 'running'].includes(job.status))
    || (queueFilter === 'failed' && ['failed', 'partial'].includes(job.status))
    || (queueFilter === 'completed' && job.status === 'completed'))
  const filters = [
    ['all', '全部', queue.items.length],
    ['active', '进行中', queue.summary.queued + queue.summary.running],
    ['failed', '需处理', queue.summary.failed],
    ['completed', '已完成', queue.summary.completed],
  ] as const
  const toggleConversation = (id: number) => setExpandedConversations(current => {
    const next = new Set(current); next.has(id) ? next.delete(id) : next.add(id); return next
  })
  return <div className="flex h-full min-h-0 flex-col gap-3">
    <section className="flex h-16 shrink-0 items-center rounded-xl border border-slate-200 bg-white px-4 shadow-sm shadow-slate-950/[0.03] dark:border-slate-700 dark:bg-slate-800">
      <div className="flex min-w-0 flex-1 items-center gap-3"><span className={`h-2.5 w-2.5 rounded-full ${queue.summary.running ? 'animate-pulse bg-sky-500 motion-reduce:animate-none' : queue.summary.failed ? 'bg-rose-500' : 'bg-emerald-500'}`}/><div><p className="text-xs font-bold text-slate-900 dark:text-white">同步服务{queue.summary.running ? '正在处理任务' : queue.summary.failed ? '存在待处理异常' : '运行正常'}</p><p className="mt-0.5 text-[10px] text-slate-500">只读同步 · 首次全量 · 完成后回看最近 1 天</p></div></div>
      <div className="flex h-9 items-stretch divide-x divide-slate-200 dark:divide-slate-700">
        {[['账号', overview.summary.account_total], ['完整', overview.summary.account_completed], ['需关注', overview.summary.account_attention], ['会话', overview.summary.conversation_total], ['消息', overview.summary.message_total]].map(([label, value]) => <div key={String(label)} className="min-w-24 px-4 text-right"><p className="text-[10px] font-semibold text-slate-400">{label}</p><p className="mt-0.5 text-base font-black tabular-nums text-slate-900 dark:text-white">{Number(value).toLocaleString()}</p></div>)}
      </div>
    </section>
    <div className="grid min-h-0 flex-1 grid-cols-[minmax(600px,1.02fr)_minmax(680px,1.18fr)] gap-3">
      <Pane title="同步队列" meta={<Badge tone={queue.summary.failed ? 'amber' : queue.summary.running ? 'sky' : 'emerald'}>{queue.summary.queued + queue.summary.running} 个进行中</Badge>} actions={<div className="flex rounded-lg bg-slate-100 p-0.5 dark:bg-slate-900">{filters.map(([value, label, count]) => <button key={value} type="button" className={`rounded-md px-2.5 py-1 text-[11px] font-bold transition ${queueFilter === value ? 'bg-white text-slate-950 shadow-sm dark:bg-slate-700 dark:text-white' : 'text-slate-500 hover:text-slate-900 dark:hover:text-white'}`} onClick={() => setQueueFilter(value)}>{label} {count}</button>)}</div>}>
        {filteredQueue.length === 0 ? <Empty title="当前筛选没有任务" detail="手工同步或周期调度入队后，会在这里显示实时阶段、进度和处置建议。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{filteredQueue.map(job => <QueueJobRow key={job.sync_run_id} job={job} expanded={expandedQueueIds.has(job.sync_run_id)} detail={queueDetails[job.sync_run_id]} onToggle={() => onToggleQueue(job.sync_run_id)} onRetry={() => onRetry(job)} retryBusy={busy === `retry-${job.sync_run_id}`}/>)}</div>}
      </Pane>
      <div className="grid min-h-0 grid-rows-[minmax(210px,.38fr)_minmax(0,1fr)] gap-3">
        <Pane title="账号与数据状态" meta={<Badge tone={overview.summary.account_attention ? 'amber' : 'emerald'}>{overview.items.length} 个账号</Badge>}>
          {overview.items.length === 0 ? <Empty title="没有可同步账号" detail="当前用户没有带有效 Cookie 的在线聊天账号。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{overview.items.map(account => <AccountSyncRow key={account.account_id} account={account} active={account.account_id === selectedAccountId} onClick={() => onSelectAccount(account.account_id)}/>)}</div>}
        </Pane>
        <Pane title={selected ? `${selected.display_name} · 会话同步明细` : '会话同步明细'} meta={selected && <Badge tone={syncTone(selected.sync_state)}>{syncStateLabel[selected.sync_state] || selected.sync_state}</Badge>} actions={<span className="text-[10px] text-slate-400">最近 {conversations.length} 个会话</span>}>
          {!selected ? <Empty title="选择账号查看明细" detail="账号列表和会话列表均可折叠，异常范围会显示可恢复信息。"/> : conversations.length === 0 ? <Empty title="尚未发现会话" detail="启动一次账号同步后，会话列表和消息回填状态会显示在这里。"/> : <div className="divide-y divide-slate-100 dark:divide-slate-700">{conversations.map(row => <ConversationSyncRow key={row.id} row={row} expanded={expandedConversations.has(row.id)} onToggle={() => toggleConversation(row.id)}/>)}</div>}
        </Pane>
      </div>
    </div>
  </div>
}

function AccountSyncRow({ account, active, onClick }: { account: SyncOverviewAccount; active: boolean; onClick: () => void }) {
  return <button type="button" aria-expanded={active} className={`w-full px-4 py-3 text-left transition ${active ? 'bg-emerald-50/80 dark:bg-emerald-950/25' : 'hover:bg-slate-50 dark:hover:bg-slate-900/30'}`} onClick={onClick}>
    <div className="flex items-center gap-3"><ChevronRight size={15} className={`shrink-0 text-slate-400 transition-transform duration-200 ${active ? 'rotate-90' : ''}`}/><span className={`h-2 w-2 shrink-0 rounded-full ${account.account_connected ? 'bg-emerald-500' : 'bg-slate-300'}`}/><strong className="min-w-0 flex-1 truncate text-sm text-slate-900 dark:text-white">{account.display_name}</strong><span className="text-[10px] text-slate-400">{account.account_connected ? '已连接' : '未连接'}</span><Badge tone={syncTone(account.sync_state)}>{syncStateLabel[account.sync_state] || account.sync_state}</Badge></div>
    {active && <div className="ml-8 mt-3 grid grid-cols-4 gap-3 border-t border-emerald-100 pt-3 text-[11px] dark:border-emerald-900"><span>会话 <b className="block text-sm text-slate-900 dark:text-white">{account.conversation_total}</b></span><span>消息 <b className="block text-sm text-slate-900 dark:text-white">{account.message_total}</b></span><span>待处理 <b className="block text-sm text-slate-900 dark:text-white">{account.conversation_pending}</b></span><span>可续传 <b className="block text-sm text-slate-900 dark:text-white">{account.resumable_scope_count}</b></span><span className="col-span-4 truncate text-[10px] text-slate-500" title={account.latest_run?.diagnostic?.action || undefined}>{account.latest_run?.diagnostic?.title || `最近成功 ${localTime(account.last_success_at)}`}</span></div>}
  </button>
}

function QueueJobRow({ job, expanded, detail, onToggle, onRetry, retryBusy }: { job: SyncQueueItem; expanded: boolean; detail?: SyncQueueDetail; onToggle: () => void; onRetry: () => void; retryBusy: boolean }) {
  const active = ['queued', 'running'].includes(job.status)
  const phase = job.status === 'queued'
    ? `队列第 ${job.queue_position || 1} 位`
    : job.status === 'completed'
      ? '已完成'
      : ['failed', 'partial'].includes(job.status)
        ? job.diagnostic?.title || '执行异常'
        : job.current_scope === 'conversations'
          ? '读取会话列表'
          : job.current_scope === 'messages'
            ? '回填聊天消息'
            : job.current_scope || '正在启动'
  return <article className={expanded ? 'bg-slate-50/80 dark:bg-slate-900/30' : ''}>
    <button type="button" aria-expanded={expanded} className="w-full px-4 py-3 text-left hover:bg-slate-50 dark:hover:bg-slate-900/30" onClick={onToggle}>
      <div className="flex items-center gap-3"><ChevronDown size={15} className={`shrink-0 text-slate-400 transition-transform duration-200 ${expanded ? '' : '-rotate-90'}`}/><span className={`h-2 w-2 shrink-0 rounded-full ${job.status === 'running' ? 'animate-pulse bg-sky-500 motion-reduce:animate-none' : job.status === 'queued' ? 'bg-amber-500' : ['failed', 'partial'].includes(job.status) ? 'bg-rose-500' : 'bg-emerald-500'}`}/><div className="min-w-0 flex-1"><div className="flex items-center gap-2"><strong className="truncate text-sm text-slate-900 dark:text-white">{job.account_display_name}</strong><span className="text-[10px] text-slate-400">第 {job.attempt} 次</span>{job.retry_of_sync_run_id && <Badge tone="sky">重试</Badge>}</div><p className="mt-0.5 truncate text-[10px] text-slate-500">{phase} · {localTime(job.started_at)}</p></div><Badge tone={syncTone(job.status)}>{job.stalled ? '心跳超时' : syncStateLabel[job.status] || job.status}</Badge></div>
      <div className="ml-8 mt-2 flex items-center gap-3"><div className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700"><span className={`block h-full rounded-full transition-[width] duration-200 ${['failed', 'partial'].includes(job.status) ? 'bg-rose-500' : active ? 'bg-sky-500' : 'bg-emerald-500'}`} style={{ width: `${job.status === 'completed' ? 100 : job.progress_percent}%` }}/></div><span className="w-24 text-right text-[10px] tabular-nums text-slate-500">{job.total_count ? `${job.processed_count}/${job.total_count}` : phase}</span></div>
    </button>
    {expanded && <div className="border-t border-slate-200 px-4 py-4 dark:border-slate-700">{!detail ? <div className="space-y-2"><div className="h-12 animate-pulse rounded-lg bg-slate-200 motion-reduce:animate-none dark:bg-slate-700"/><div className="h-20 animate-pulse rounded-lg bg-slate-200 motion-reduce:animate-none dark:bg-slate-700"/></div> : <div className="space-y-4">
      {job.diagnostic && <section className={`rounded-lg border p-3 ${job.diagnostic.severity === 'error' ? 'border-rose-200 bg-rose-50 text-rose-950 dark:border-rose-900 dark:bg-rose-950/30 dark:text-rose-100' : job.diagnostic.severity === 'warning' ? 'border-amber-200 bg-amber-50 text-amber-950 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-100' : 'border-sky-200 bg-sky-50 text-sky-950 dark:border-sky-900 dark:bg-sky-950/30 dark:text-sky-100'}`}><div className="flex items-start justify-between gap-3"><div><p className="text-xs font-black">{job.diagnostic.title}</p><p className="mt-1 text-[11px] leading-5 opacity-80">{job.diagnostic.message}</p><p className="mt-1 text-[11px] font-semibold leading-5">处置：{job.diagnostic.action}</p></div>{job.diagnostic.retryable && ['failed', 'partial'].includes(job.status) && <button type="button" className={agentSecondaryButtonClass} disabled={retryBusy} onClick={event => { event.stopPropagation(); onRetry() }}>{retryBusy ? <Loader2 className="animate-spin" size={14}/> : <RotateCcw size={14}/>}重试</button>}</div><code className="mt-2 block text-[9px] opacity-60">{job.diagnostic.code}</code></section>}
      <section className="grid grid-cols-6 divide-x divide-slate-200 rounded-lg border border-slate-200 bg-white py-3 dark:divide-slate-700 dark:border-slate-700 dark:bg-slate-800">{[['子任务', detail.children.total], ['完成', detail.children.completed], ['局部', detail.children.partial], ['失败', detail.children.failed], ['读取', job.fetched_count], ['页数', job.page_count]].map(([label, value]) => <div key={String(label)} className="px-3 text-center"><p className="text-[9px] font-semibold text-slate-400">{label}</p><p className="mt-1 text-sm font-black tabular-nums text-slate-900 dark:text-white">{value}</p></div>)}</section>
      <div className="grid grid-cols-2 gap-x-6 gap-y-2 text-[11px] text-slate-500"><span>批次 <code className="text-slate-700 dark:text-slate-300">{job.batch_id?.slice(0, 12)}</code></span><span>耗时 <b className="text-slate-700 dark:text-slate-300">{formatDuration(job.duration_seconds)}</b></span><span>最后心跳 <b className="text-slate-700 dark:text-slate-300">{localTime(job.heartbeat_at)}</b></span><span>窗口 <b className="text-slate-700 dark:text-slate-300">{localTime(job.window_start_at)} 至 {localTime(job.window_end_at)}</b></span></div>
      {detail.failures.length > 0 && <section><p className="mb-2 text-[10px] font-black text-slate-500">失败子任务</p><div className="max-h-32 space-y-1 overflow-y-auto">{detail.failures.map(row => <ChildRunRow key={row.sync_run_id} row={row}/>)}</div></section>}
    </div>}</div>}
  </article>
}

function ChildRunRow({ row }: { row: SyncRun }) {
  return <div className="flex items-center gap-2 rounded-md bg-white px-2.5 py-2 text-[10px] dark:bg-slate-800"><Badge tone={syncTone(row.status)}>{syncStateLabel[row.status] || row.status}</Badge><span className="min-w-0 flex-1 truncate text-slate-600 dark:text-slate-300">{row.scope === 'conversations' ? '会话列表' : row.platform_conversation_id || '聊天消息'}</span><code className="max-w-52 truncate text-rose-600" title={row.error_code || undefined}>{row.error_code || '—'}</code></div>
}

function ConversationSyncRow({ row, expanded, onToggle }: { row: CanonicalConversation; expanded: boolean; onToggle: () => void }) {
  const state = row.message_sync?.last_error_code ? 'failed' : row.message_sync?.resumable || row.needs_message_sync ? 'partial' : row.message_sync?.backfill_completed ? 'completed' : 'never'
  return <button type="button" aria-expanded={expanded} className="w-full px-3 py-2.5 text-left hover:bg-slate-50 dark:hover:bg-slate-900/30" onClick={onToggle}><div className="grid grid-cols-[18px_minmax(200px,1fr)_80px_100px_145px] items-center gap-3 text-xs"><ChevronRight size={14} className={`text-slate-400 transition-transform duration-200 ${expanded ? 'rotate-90' : ''}`}/><div className="min-w-0"><p className="truncate font-bold text-slate-800 dark:text-slate-100">{row.counterparty_name || row.item_title || '未命名会话'}</p><p className="mt-0.5 truncate text-[10px] text-slate-400">{row.platform_conversation_id}</p></div><span className="font-bold tabular-nums text-slate-700 dark:text-slate-200">{row.message_count}</span><Badge tone={syncTone(state)}>{syncStateLabel[state]}</Badge><time className="text-[10px] text-slate-400">{localTime(row.message_sync?.last_success_at)}</time></div>{expanded && <div className="ml-8 mt-2 grid grid-cols-[minmax(0,1fr)_180px] gap-4 rounded-lg bg-slate-100 px-3 py-2 text-[10px] text-slate-600 dark:bg-slate-900 dark:text-slate-300"><span className="line-clamp-2">{row.last_message_preview || row.item_title || '没有可展示的消息预览'}</span><span><b>最近尝试</b> {localTime(row.message_sync?.last_attempt_at)}{row.message_sync?.last_error_code && <code className="mt-1 block truncate text-rose-600">{row.message_sync.last_error_code}</code>}</span></div>}</button>
}

function formatDuration(seconds: number) {
  if (seconds < 60) return `${seconds} 秒`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} 分 ${seconds % 60} 秒`
}

function inferIntent(message: string) {
  if (/价格|多少钱|优惠|便宜|降价|议价|还价|砍价/.test(message)) return 'price'
  if (/库存|现货|还有吗/.test(message)) return 'inventory'
  if (/发货|快递|多久到|包邮|运费/.test(message)) return 'shipping'
  if (/售后|退货|退款|质量/.test(message)) return 'after_sales'
  return 'general'
}

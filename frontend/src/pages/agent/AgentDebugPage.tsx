import { startTransition, useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Activity, Archive, Check, ChevronDown, ChevronLeft, ChevronRight, Clipboard,
  Database, Filter, HelpCircle, Loader2, MoreHorizontal, PanelLeftClose, PanelRightClose,
  Pencil, Plus, RefreshCw, Search, SendHorizontal, Sparkles,
} from 'lucide-react'
import {
  archiveAgentDebugSession, cleanupAgentDebugFixture, cleanupOrphanedAgentDebugTraces,
  getAgentCredentials, getAgentDebugFixture, getAgentDebugRuns, getAgentDebugSession,
  getAgentDebugTrace, getAgentSettings, getProductCatalogHealth, initializeAgentDebugFixture,
  listAgentDebugSessions, renameAgentDebugSession, rerunAgentDebugRun, runAgentDebug,
  setAgentDebugFixtureMode,
  type AgentCredential, type AgentSettings, type DebugFixtureMode,
  type DebugFixtureStatus, type DebugHistoricalTrace, type DebugRunHistory, type DebugSession,
  type DebugSessionListItem, type DebugTraceEvent,
} from '@/api/agent'
import { useAuthStore } from '@/store/authStore'
import { getApiErrorMessage } from '@/utils/apiError'
import { copyToClipboard } from '@/utils/clipboard'
import { normalizeChatPlainText } from '@/utils/plainText'
import { presentAgentError } from './agentErrorPresentation'
import { AgentExecutionStepDrawer } from './AgentExecutionStepDrawer'
import { AgentExecutionStepTimeline } from './AgentExecutionStepTimeline'
import { AgentPageShell, AgentStatusTag, CompactEmpty, SafeErrorPanel, agentFieldClass, agentPrimaryButtonClass, agentSecondaryButtonClass } from './AgentPageLayout'
import { AGENT_DEBUG_SESSION_STORAGE_KEY, getInitialDebugSession, isDebugSessionNotFound } from './agentDebugSessionState'
import { runAfterAuthHydration } from './agentDebugHydrationPolicy'
import { shouldSubmitDebugComposer } from './agentDebugComposer'
import { appendUniquePage, mergeLatestPage, visibleSegment } from './agentDebugCollections'
import { getDebugPollDelay, isAgentDebugFixtureAvailable } from './agentDebugPolling'
import {
  AGENT_DEBUG_LAYOUT_STORAGE_KEY, DEFAULT_AGENT_DEBUG_LAYOUT, clampPanelWidth,
  parseAgentDebugLayout, saveAgentDebugLayout, type AgentDebugLayoutPreference,
} from './agentDebugLayout'
import { filterExecutionSteps, TRACE_FILTER_STORAGE_KEY, type TraceFilter } from './agentExecutionTimeline'

type ResourceState = 'initial' | 'loading' | 'refreshing' | 'empty' | 'ready' | 'running' | 'stale' | 'partial' | 'failed'

const quickQuestions = [
  ['普通聊天', '请用一句话介绍你能如何帮助闲鱼卖家回复买家。'],
  ['查询分类', '请查询商品库里有哪些商品分类，只根据工具结果回答。'],
  ['搜索商品', '请搜索商品库中的网球拍，最多列出 3 个，只使用商品库事实。'],
  ['查看详情', '请查询 debug-racket-100 的详细信息，只回答商品库中有依据的内容。'],
] as const

const date = (value?: string | null) => value ? new Date(value).toLocaleString() : '—'
const shortTime = (value?: string | null) => value ? new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—'
const duration = (value?: number | null) => value == null ? '—' : value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`
const isRunningStatus = (status?: string | null) => status === 'queued' || status === 'running' || status === 'in_progress'
const isFailedStatus = (status?: string | null) => Boolean(status && !['queued', 'running', 'in_progress', 'generated'].includes(status))
const statusLabel = (value?: string | null) => value === 'generated' ? '已生成' : isRunningStatus(value) ? '运行中' : value ? '失败' : '未运行'
const traceFilterValues: TraceFilter[] = ['all', 'provider', 'tool', 'validation', 'failed']

function PanelSeparator({ side, value, onChange, onReset }: { side: 'left' | 'right'; value: number; onChange: (value: number) => void; onReset: () => void }) {
  const drag = useRef<{ startX: number; startWidth: number } | null>(null)
  const onPointerDown = (event: ReactPointerEvent<HTMLButtonElement>) => {
    drag.current = { startX: event.clientX, startWidth: value }
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  const onPointerMove = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (!drag.current) return
    const delta = event.clientX - drag.current.startX
    onChange(clampPanelWidth(drag.current.startWidth + (side === 'left' ? delta : -delta), side))
  }
  return <button
    type="button"
    className="agent-separator"
    role="separator"
    aria-orientation="vertical"
    aria-label={`调整${side === 'left' ? '会话导航' : '执行追踪'}宽度`}
    aria-valuemin={side === 'left' ? 248 : 340}
    aria-valuemax={side === 'left' ? 420 : 600}
    aria-valuenow={value}
    onPointerDown={onPointerDown}
    onPointerMove={onPointerMove}
    onPointerUp={() => { drag.current = null }}
    onDoubleClick={onReset}
    onKeyDown={event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(event.key)) return
      event.preventDefault()
      if (event.key === 'Home') return onReset()
      const direction = event.key === 'ArrowLeft' ? -1 : 1
      onChange(clampPanelWidth(value + direction * (side === 'left' ? 16 : -16), side))
    }}
  />
}

function HeaderFact({ label, value, tone = 'normal' }: { label: string; value: string; tone?: 'normal' | 'success' | 'warning' }) {
  return <span className="flex items-center gap-1 whitespace-nowrap text-xs"><span className="text-slate-500 dark:text-slate-400">{label}</span><strong className={tone === 'success' ? 'text-emerald-700 dark:text-emerald-300' : tone === 'warning' ? 'text-amber-700 dark:text-amber-300' : 'text-slate-800 dark:text-slate-100'}>{value}</strong></span>
}

function RunFailure({ run, busy, onRerun, onNavigate }: { run: DebugRunHistory; busy: boolean; onRerun: () => void; onNavigate: (path: string) => void }) {
  const error = presentAgentError(run.error_code, run.error)
  const configTarget = error?.code === 'source_not_configured' || error?.code === 'source_schema_invalid'
    ? '/admin/agent/config?section=product'
    : error?.code === 'provider_auth_failed' ? '/admin/agent/config?section=credentials' : null
  return <section role="alert" className="border-l-4 border-rose-500 bg-rose-50 px-4 py-3 text-sm text-rose-950 dark:bg-rose-950/20 dark:text-rose-100">
    <p className="font-semibold">{error?.message || '本次运行未生成回答'}</p>
    <p className="mt-1 leading-6 opacity-90">{error?.safe_detail || '运行在生成最终回答前结束。'}</p>
    <p className="mt-1 text-xs opacity-75">{error?.action} · <span className="font-mono">{error?.code || run.error_code || 'agent_run_failed'}</span></p>
    <div className="mt-3 flex flex-wrap gap-2">
      {error?.retryable && <button type="button" className={agentSecondaryButtonClass} disabled={busy} onClick={onRerun}>{busy ? <Loader2 className="animate-spin" size={14}/> : <RefreshCw size={14}/>}重新运行</button>}
      {configTarget && <button type="button" className={agentSecondaryButtonClass} onClick={() => onNavigate(configTarget)}>前往相关配置</button>}
    </div>
  </section>
}

export function AgentDebugPage() {
  const navigate = useNavigate()
  const { user, _hasHydrated: authReady } = useAuthStore()
  const fixtureNamespace = `debug-${user?.user_id || 'current'}`
  const fixtureAvailable = isAgentDebugFixtureAvailable(import.meta.env.MODE)
  const initial = useRef(getInitialDebugSession(window.location.search, localStorage.getItem(AGENT_DEBUG_SESSION_STORAGE_KEY)))
  const [settings, setSettings] = useState<AgentSettings | null>(null)
  const [productSourceName, setProductSourceName] = useState<string | null>(null)
  const [credentials, setCredentials] = useState<AgentCredential[]>([])
  const [sessions, setSessions] = useState<DebugSessionListItem[]>([])
  const [sessionTotal, setSessionTotal] = useState(0)
  const [sessionPage, setSessionPage] = useState(1)
  const [sessionState, setSessionState] = useState<ResourceState>('initial')
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [showArchived, setShowArchived] = useState(false)
  const [selectedSession, setSelectedSession] = useState<string | null>(initial.current.sessionId)
  const [history, setHistory] = useState<DebugSession | null>(null)
  const [historyState, setHistoryState] = useState<ResourceState>('initial')
  const [runs, setRuns] = useState<DebugRunHistory[]>([])
  const [runTotal, setRunTotal] = useState(0)
  const [runPage, setRunPage] = useState(1)
  const [runFilter, setRunFilter] = useState<'all' | 'failed' | 'running' | 'generated'>('all')
  const [selectedRun, setSelectedRun] = useState<number | null>(() => Number(new URLSearchParams(window.location.search).get('run_id')) || null)
  const [trace, setTrace] = useState<DebugHistoricalTrace | null>(null)
  const [traceState, setTraceState] = useState<ResourceState>('initial')
  const [selectedStep, setSelectedStep] = useState<DebugTraceEvent | null>(null)
  const [traceFilter, setTraceFilter] = useState<TraceFilter>(() => {
    const stored = localStorage.getItem(TRACE_FILTER_STORAGE_KEY) as TraceFilter | null
    return stored && traceFilterValues.includes(stored) ? stored : 'all'
  })
  const [traceSearch, setTraceSearch] = useState(() => localStorage.getItem(`${TRACE_FILTER_STORAGE_KEY}:query`) || '')
  const [traceVisible, setTraceVisible] = useState(120)
  const [fixture, setFixture] = useState<DebugFixtureStatus | null>(null)
  const [fixtureBusy, setFixtureBusy] = useState(false)
  const [input, setInput] = useState(() => (new URLSearchParams(window.location.search).get('question') || '').slice(0, 1000))
  const [running, setRunning] = useState(false)
  const [rerunBusy, setRerunBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [layout, setLayout] = useState<AgentDebugLayoutPreference>(() => parseAgentDebugLayout(localStorage.getItem(AGENT_DEBUG_LAYOUT_STORAGE_KEY)))
  const selectedSessionRef = useRef(selectedSession)
  const selectedRunRef = useRef(selectedRun)
  const sessionsRef = useRef(sessions)
  const historyRef = useRef(history)
  const traceRef = useRef(trace)
  const sessionsRequest = useRef(0)
  const sessionRequest = useRef(0)
  const traceRequest = useRef(0)
  const submittingRef = useRef(false)
  const rerunBusyRef = useRef(false)
  const composingRef = useRef(false)
  const messageViewport = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const nearBottom = useRef(true)

  useEffect(() => { selectedSessionRef.current = selectedSession }, [selectedSession])
  useEffect(() => { selectedRunRef.current = selectedRun }, [selectedRun])
  useEffect(() => { sessionsRef.current = sessions }, [sessions])
  useEffect(() => { historyRef.current = history }, [history])
  useEffect(() => { traceRef.current = trace }, [trace])
  useEffect(() => { saveAgentDebugLayout(layout) }, [layout])
  useEffect(() => { localStorage.setItem(TRACE_FILTER_STORAGE_KEY, traceFilter) }, [traceFilter])
  useEffect(() => { localStorage.setItem(`${TRACE_FILTER_STORAGE_KEY}:query`, traceSearch) }, [traceSearch])

  const refreshScope = useCallback(async () => {
    const [nextSettings, nextCredentials, catalogHealth] = await Promise.all([getAgentSettings(), getAgentCredentials(), getProductCatalogHealth().catch(() => null)])
    setSettings(nextSettings); setCredentials(nextCredentials); setProductSourceName(catalogHealth?.source.name || null)
  }, [])

  const resetNewSession = useCallback(() => {
    sessionRequest.current += 1; traceRequest.current += 1
    localStorage.removeItem(AGENT_DEBUG_SESSION_STORAGE_KEY)
    selectedSessionRef.current = null; selectedRunRef.current = null
    setSelectedSession(null); setSelectedRun(null); setHistory(null); setRuns([]); setTrace(null); setSelectedStep(null); setInput('')
    window.history.replaceState(null, '', '/admin/agent/debug')
  }, [])

  const selectSession = useCallback((sessionId: string, runId: number | null = null) => {
    sessionRequest.current += 1; traceRequest.current += 1
    localStorage.setItem(AGENT_DEBUG_SESSION_STORAGE_KEY, sessionId)
    selectedSessionRef.current = sessionId; selectedRunRef.current = runId
    startTransition(() => {
      setSelectedSession(sessionId); setSelectedRun(runId); setSelectedStep(null); setHistory(null); setRuns([]); setTrace(null)
      setHistoryState('loading'); setTraceState('initial')
    })
    window.history.replaceState(null, '', `/admin/agent/debug?session_id=${encodeURIComponent(sessionId)}${runId ? `&run_id=${runId}` : ''}`)
  }, [])

  const refreshSessions = useCallback(async (nextPage = 1, search = appliedQuery, append = false) => {
    const identity = ++sessionsRequest.current
    setSessionState(current => current === 'ready' || current === 'stale' ? 'refreshing' : 'loading')
    try {
      const result = await listAgentDebugSessions({ page: nextPage, page_size: 30, query: search, archived: showArchived })
      if (identity !== sessionsRequest.current) return
      setSessions(current => append ? appendUniquePage(current, result.items, item => item.session_id) : result.items)
      setSessionTotal(result.total); setSessionPage(result.page); setSessionState(result.items.length || append ? 'ready' : 'empty'); setError(null)
      if (!selectedSessionRef.current && result.items[0] && !showArchived) selectSession(result.items[0].session_id)
    } catch (cause) {
      if (identity !== sessionsRequest.current) return
      setSessionState(sessionsRef.current.length ? 'stale' : 'failed')
      setError(getApiErrorMessage(cause, '调试会话暂时无法加载'))
    }
  }, [appliedQuery, selectSession, showArchived])

  const loadTrace = useCallback(async (runId: number, preserve = false) => {
    const identity = ++traceRequest.current
    if (!preserve) setTrace(null)
    setTraceState(current => preserve && current === 'ready' ? 'refreshing' : 'loading')
    try {
      const next = await getAgentDebugTrace(runId)
      if (identity !== traceRequest.current || selectedRunRef.current !== runId) return
      setTrace(next); setTraceState(next.trace.length ? 'ready' : 'empty'); setError(null)
    } catch (cause) {
      if (identity !== traceRequest.current) return
      setTraceState(traceRef.current ? 'stale' : 'failed')
      setError(getApiErrorMessage(cause, '执行追踪暂时无法加载'))
    }
  }, [])

  const loadSession = useCallback(async (sessionId: string, preserve = false) => {
    const identity = ++sessionRequest.current
    if (!preserve) { setHistory(null); setRuns([]) }
    setHistoryState(current => preserve && current === 'ready' ? 'refreshing' : 'loading')
    try {
      const [nextHistory, nextRuns] = await Promise.all([getAgentDebugSession(sessionId), getAgentDebugRuns(sessionId, { page: 1, page_size: 50 })])
      if (identity !== sessionRequest.current || selectedSessionRef.current !== sessionId) return
      setHistory(nextHistory); setRuns(nextRuns.items); setRunTotal(nextRuns.total); setRunPage(nextRuns.page)
      setHistoryState(nextHistory.messages.length || nextRuns.items.length ? 'ready' : 'empty'); setError(null)
      const requested = selectedRunRef.current
      const nextRunId = requested || nextRuns.items[0]?.run_id || null
      if (nextRunId) {
        selectedRunRef.current = nextRunId; setSelectedRun(nextRunId)
        window.history.replaceState(null, '', `/admin/agent/debug?session_id=${encodeURIComponent(sessionId)}&run_id=${nextRunId}`)
        void loadTrace(nextRunId, preserve && traceRef.current?.run.id === nextRunId)
      } else { setSelectedRun(null); setTrace(null); setTraceState('empty') }
    } catch (cause) {
      if (identity !== sessionRequest.current) return
      if (isDebugSessionNotFound(cause)) {
        resetNewSession(); void refreshSessions(1, '')
      } else {
        setHistoryState(historyRef.current ? 'stale' : 'failed')
        setError(getApiErrorMessage(cause, '调试会话暂时无法加载'))
      }
    }
  }, [loadTrace, refreshSessions, resetNewSession])

  const selectRun = useCallback((runId: number) => {
    selectedRunRef.current = runId; traceRequest.current += 1
    startTransition(() => {
      setSelectedRun(runId); setSelectedStep(null); setTrace(null); setTraceState('loading'); setTraceVisible(120)
    })
    if (selectedSessionRef.current) window.history.replaceState(null, '', `/admin/agent/debug?session_id=${encodeURIComponent(selectedSessionRef.current)}&run_id=${runId}`)
    void loadTrace(runId)
  }, [loadTrace])

  useEffect(() => { void runAfterAuthHydration(authReady, refreshScope).catch(cause => setError(getApiErrorMessage(cause, '当前用户状态暂时无法加载'))) }, [authReady, refreshScope])
  useEffect(() => { if (!fixtureAvailable || !authReady || !user?.user_id) return; void getAgentDebugFixture(`debug-${user.user_id}`).then(value => setFixture(value.active ? value : null)).catch(() => setFixture(null)) }, [authReady, fixtureAvailable, user?.user_id])
  useEffect(() => { void runAfterAuthHydration(authReady, () => refreshSessions(1, appliedQuery)) }, [appliedQuery, authReady, refreshSessions, showArchived])
  useEffect(() => { if (selectedSession) void runAfterAuthHydration(authReady, () => loadSession(selectedSession)) }, [authReady, loadSession, selectedSession])

  useEffect(() => {
    if (!authReady || !selectedSession) return
    let active = true
    let timer: number | undefined
    let attempt = 0
    const schedule = (delay: number) => { if (active) timer = window.setTimeout(() => void poll(), delay) }
    const poll = async () => {
      if (!active || selectedSessionRef.current !== selectedSession) return
      const hiddenDelay = getDebugPollDelay({ hidden: document.hidden, inProgress: true, attempt })
      if (document.hidden && hiddenDelay != null) return schedule(hiddenDelay)
      try {
        const page = await getAgentDebugRuns(selectedSession, { page: 1, page_size: 50 })
        if (!active || selectedSessionRef.current !== selectedSession) return
        setRuns(currentRuns => mergeLatestPage(currentRuns, page.items, item => item.run_id)); setRunTotal(page.total); setHistoryState('ready')
        const currentRun = page.items.find(item => item.run_id === selectedRunRef.current)
        const inProgress = page.items.some(item => isRunningStatus(item.status))
        if (currentRun && selectedRunRef.current) void loadTrace(selectedRunRef.current, true)
        if (inProgress) {
          const delay = getDebugPollDelay({ hidden: false, inProgress, attempt })
          attempt += 1
          if (delay != null) schedule(delay)
        } else attempt = 0
      } catch {
        if (active) {
          setHistoryState('stale')
          const delay = getDebugPollDelay({ hidden: false, inProgress: true, attempt, failed: true })
          attempt += 1
          if (delay != null) schedule(delay)
        }
      }
    }
    const onVisibility = () => { if (!document.hidden) { attempt = 0; if (timer) window.clearTimeout(timer); schedule(400) } }
    document.addEventListener('visibilitychange', onVisibility)
    schedule(1_500)
    return () => { active = false; if (timer) window.clearTimeout(timer); document.removeEventListener('visibilitychange', onVisibility) }
  }, [authReady, loadTrace, selectedSession])

  useEffect(() => { const viewport = messageViewport.current; if (viewport && nearBottom.current) viewport.scrollTop = viewport.scrollHeight }, [history, runs, running])

  const send = useCallback(async () => {
    const content = input.trim()
    if (!content || running || submittingRef.current) return
    submittingRef.current = true; setRunning(true); setHistoryState('running'); setError(null); setNotice('问题已提交，正在生成回答。')
    try {
      const result = await runAgentDebug({ session_id: selectedSession || undefined, message: content, request_id: crypto.randomUUID() })
      if (!result.run_id) throw new Error(result.status === 'in_progress' ? '当前会话已有运行中的任务' : '调试运行未创建')
      const reloadCurrentSession = result.session_id === selectedSession
      setInput(''); selectSession(result.session_id, result.run_id)
      await Promise.all([reloadCurrentSession ? loadSession(result.session_id) : Promise.resolve(), refreshSessions(1, '')])
      setNotice(result.status === 'generated' ? '回答已生成。' : '运行已记录，请查看执行追踪。')
    } catch (cause) {
      setHistoryState(history ? 'partial' : 'failed'); setError(getApiErrorMessage(cause, '本次问题未能完成，输入内容已保留'))
    } finally { submittingRef.current = false; setRunning(false) }
  }, [history, input, loadSession, refreshSessions, running, selectSession, selectedSession])

  const rerun = useCallback(async (run: DebugRunHistory) => {
    if (rerunBusyRef.current || !presentAgentError(run.error_code, run.error)?.retryable) return
    rerunBusyRef.current = true; setRerunBusy(true); setError(null); setNotice(`正在基于 Run #${run.run_id} 创建新的运行。`)
    try {
      const result = await rerunAgentDebugRun(run.run_id, crypto.randomUUID())
      if (!result.run_id) throw new Error('重新运行未创建新的 Run')
      const reloadCurrentSession = result.session_id === selectedSessionRef.current
      selectSession(result.session_id, result.run_id)
      await Promise.all([reloadCurrentSession ? loadSession(result.session_id) : Promise.resolve(), refreshSessions(1, '')])
      setNotice(`已创建 Run #${result.run_id}，原 Run #${run.run_id} 保持不变。`)
    } catch (cause) { setError(getApiErrorMessage(cause, '重新运行未完成')) }
    finally { rerunBusyRef.current = false; setRerunBusy(false) }
  }, [loadSession, refreshSessions, selectSession])

  const renameSession = async (item: DebugSessionListItem) => {
    const next = window.prompt('输入新的会话名称（最多 80 个字符）', item.title)?.trim()
    if (!next || next === item.title) return
    try { await renameAgentDebugSession(item.session_id, next); setSessions(current => current.map(row => row.session_id === item.session_id ? { ...row, title: next } : row)); setNotice('会话名称已更新。') }
    catch (cause) { setError(getApiErrorMessage(cause, '会话重命名失败')) }
  }

  const archiveSession = async (item: DebugSessionListItem) => {
    if (!window.confirm(`归档“${item.title}”？审计历史会保留，可在“已归档”中查看。`)) return
    try { await archiveAgentDebugSession(item.session_id); if (selectedSession === item.session_id) resetNewSession(); await refreshSessions(1, appliedQuery); setNotice('会话已归档，审计历史未删除。') }
    catch (cause) { setError(getApiErrorMessage(cause, '会话归档失败')) }
  }

  const loadMoreRuns = async () => {
    if (!selectedSession) return
    try { const next = await getAgentDebugRuns(selectedSession, { page: runPage + 1, page_size: 50 }); setRuns(current => appendUniquePage(current, next.items, item => item.run_id)); setRunPage(next.page); setRunTotal(next.total) }
    catch (cause) { setError(getApiErrorMessage(cause, '更多运行记录暂时无法加载')) }
  }

  const current = useMemo(() => runs.find(item => item.run_id === selectedRun) || null, [runs, selectedRun])
  const filteredRuns = useMemo(() => runs.filter(run => runFilter === 'all' || runFilter === 'failed' ? runFilter === 'all' || isFailedStatus(run.status) : run.status === runFilter || (runFilter === 'running' && isRunningStatus(run.status))), [runFilter, runs])
  const filteredTrace = useMemo(() => filterExecutionSteps(trace?.trace || [], traceFilter, traceSearch), [trace?.trace, traceFilter, traceSearch])
  const visibleTrace = useMemo(() => visibleSegment(filteredTrace, traceVisible), [filteredTrace, traceVisible])
  const activeCredential = credentials.find(item => item.active)
  const currentError = current ? presentAgentError(current.error_code, current.error) : null
  const updateLayout = (next: Partial<AgentDebugLayoutPreference>) => setLayout(currentLayout => ({ ...currentLayout, ...next }))

  const initializeFixture = async () => {
    if (fixtureBusy) return
    setFixtureBusy(true); setError(null)
    try { const next = await initializeAgentDebugFixture(fixtureNamespace); setFixture(next); await refreshScope(); setNotice('调试数据已初始化。') }
    catch (cause) { setError(getApiErrorMessage(cause, '调试数据初始化失败')) }
    finally { setFixtureBusy(false) }
  }
  const setFixtureMode = async (mode: DebugFixtureMode) => {
    if (fixtureBusy || !fixture) return
    setFixtureBusy(true)
    try { await setAgentDebugFixtureMode(fixture.namespace, mode); setFixture(await getAgentDebugFixture(fixture.namespace)); setNotice('失败场景已切换，仅影响当前用户调试数据。') }
    catch (cause) { setError(getApiErrorMessage(cause, '失败场景切换失败')) }
    finally { setFixtureBusy(false) }
  }
  const removeFixture = async () => {
    if (fixtureBusy || !fixture || !window.confirm('清理当前用户的临时调试数据？普通 Debug Session 与审计事件不会删除。')) return
    setFixtureBusy(true)
    try { await cleanupAgentDebugFixture(fixture.namespace); setFixture(null); await refreshScope(); setNotice('临时调试数据已清理。') }
    catch (cause) { setError(getApiErrorMessage(cause, '调试数据清理失败')) }
    finally { setFixtureBusy(false) }
  }
  const cleanupOrphans = async () => {
    if (!window.confirm('清理当前用户早期遗留、没有会话且没有 Draft 的孤立轨迹？')) return
    try { const result = await cleanupOrphanedAgentDebugTraces(); setNotice(`已清理 ${result.runs} 个孤立 Run 和 ${result.events} 条事件。`); await refreshSessions(1, appliedQuery) }
    catch (cause) { setError(getApiErrorMessage(cause, '孤立轨迹清理失败')) }
  }

  const gridColumns = `${layout.leftCollapsed ? 0 : layout.leftWidth}px ${layout.leftCollapsed ? 0 : 7}px minmax(460px,1fr) ${layout.rightCollapsed ? 0 : 7}px ${layout.rightCollapsed ? 0 : layout.rightWidth}px`

  return <AgentPageShell workspace>
    <div className="flex h-full min-h-0 flex-col gap-2 p-2">
      <header className="flex shrink-0 items-center justify-between gap-4 border-b border-slate-200 px-1 pb-2 dark:border-slate-800">
        <div className="min-w-0"><nav className="mb-0.5 flex items-center gap-1 text-[11px] font-medium text-slate-500 dark:text-slate-400" aria-label="面包屑"><span>Agent 管理</span><ChevronRight size={11} aria-hidden="true"/><span className="text-emerald-700 dark:text-emerald-300" aria-current="page">Agent 调试</span></nav><div className="flex items-center gap-2"><span className="rounded-[6px] bg-slate-900 px-2 py-1 text-[11px] font-semibold text-white dark:bg-slate-100 dark:text-slate-900">DEBUG</span><h1 className="truncate text-xl font-semibold tracking-tight">Agent 调试</h1></div><p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">隔离问答与结构化执行追踪 · 不创建 Draft · 不发送消息</p></div>
        <div className="flex shrink-0 items-center gap-1.5">
          <button type="button" className={agentSecondaryButtonClass} onClick={() => updateLayout({ leftCollapsed: !layout.leftCollapsed })} aria-label={layout.leftCollapsed ? '展开会话导航' : '折叠会话导航'} title={layout.leftCollapsed ? '展开会话导航' : '折叠会话导航'}>{layout.leftCollapsed ? <ChevronRight size={15}/> : <PanelLeftClose size={15}/>}<span className="hidden 2xl:inline">会话</span></button>
          <button type="button" className={agentSecondaryButtonClass} onClick={() => updateLayout({ rightCollapsed: !layout.rightCollapsed })} aria-label={layout.rightCollapsed ? '展开执行追踪' : '折叠执行追踪'} title={layout.rightCollapsed ? '展开执行追踪' : '折叠执行追踪'}>{layout.rightCollapsed ? <ChevronLeft size={15}/> : <PanelRightClose size={15}/>}<span className="hidden 2xl:inline">追踪</span></button>
          <button type="button" className={agentSecondaryButtonClass} onClick={() => { void refreshScope(); void refreshSessions(1, appliedQuery); if (selectedSession) void loadSession(selectedSession, true) }} aria-label="刷新调试工作台"><RefreshCw size={15}/>刷新</button>
          {fixtureAvailable && <details className="relative"><summary className={`${agentSecondaryButtonClass} cursor-pointer list-none`}><Database size={15}/>调试数据<ChevronDown size={13}/></summary><div className="absolute right-0 z-20 mt-2 w-72 rounded-[9px] border border-slate-200 bg-white p-3 text-sm shadow-xl dark:border-slate-700 dark:bg-slate-900"><p className="font-semibold">仅 development/test</p><p className="mt-1 text-xs leading-5 text-slate-500 dark:text-slate-400">提供隔离虚构商品数据，用于验证真实 product.* Registry/Router 链路。</p><div className="mt-3 flex gap-2">{!fixture ? <button type="button" className={agentPrimaryButtonClass} disabled={fixtureBusy} onClick={() => void initializeFixture()}>初始化</button> : <button type="button" className={agentSecondaryButtonClass} disabled={fixtureBusy} onClick={() => void removeFixture()}>清理</button>}</div>{fixture && <div className="mt-3 border-t border-slate-200 pt-3 dark:border-slate-700"><p className="text-xs font-semibold">失败场景</p><div className="mt-2 grid grid-cols-3 gap-1">{([['timeout','超时'],['schema_invalid','结构错误'],['upstream_500','服务异常']] as const).map(([mode, label]) => <button type="button" key={mode} className={`rounded-[6px] px-2 py-1.5 text-xs ${fixture.mode === mode ? 'bg-amber-100 font-semibold text-amber-900 dark:bg-amber-950 dark:text-amber-100' : 'bg-slate-100 dark:bg-slate-800'}`} onClick={() => void setFixtureMode(mode)}>{label}</button>)}</div><button type="button" className="mt-2 text-xs font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => void setFixtureMode('success')}>恢复成功场景</button></div>}<button type="button" className="mt-3 border-t border-slate-200 pt-3 text-xs text-slate-500 hover:text-rose-700 dark:border-slate-700 dark:text-slate-400" onClick={() => void cleanupOrphans()}>维护：清理孤立轨迹</button></div></details>}
          <details className="relative"><summary className="inline-flex cursor-pointer list-none rounded-[7px] p-2 text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800" aria-label="查看快捷键和帮助"><HelpCircle size={18}/></summary><div className="absolute right-0 z-20 mt-2 w-64 rounded-[9px] border border-slate-200 bg-white p-3 text-xs leading-6 shadow-xl dark:border-slate-700 dark:bg-slate-900"><strong>快捷键</strong><p>Enter 发送 · Shift+Enter 换行</p><p>分隔条方向键调宽 · Home/双击复位</p><p>Esc 关闭事件详情</p></div></details>
          <button type="button" className={agentPrimaryButtonClass} onClick={resetNewSession}><Plus size={16}/>新建 Session</button>
        </div>
      </header>

      <section className="flex min-h-9 shrink-0 items-center gap-x-5 overflow-x-auto border-b border-slate-200 px-1 pb-2 dark:border-slate-800" aria-label="调试运行状态">
        <HeaderFact label="自动触发" value={settings?.enabled ? '已开启' : '已关闭'} tone={settings?.enabled ? 'warning' : 'normal'}/><HeaderFact label="调试运行" value="可用" tone="success"/><HeaderFact label="模型" value={`${settings?.provider_preset === 'deepseek_official' ? 'DeepSeek' : settings?.provider_preset || '未配置'} / ${settings?.default_model || '未配置'}`}/><HeaderFact label="凭据" value={activeCredential ? (activeCredential.last_test_status === 'healthy' ? '健康' : '已激活') : '未配置'} tone={activeCredential ? 'success' : 'warning'}/><HeaderFact label="商品源" value={fixture?.product_source?.name || productSourceName || (settings?.active_product_source_id ? '已配置' : '未配置')}/><HeaderFact label="工具" value={String(settings?.allowed_tools?.length || 0)}/><HeaderFact label="价格策略" value="服务端校验"/><HeaderFact label="Session" value={selectedSession ? selectedSession.slice(0, 8) : '新会话'}/><HeaderFact label="Run" value={current ? `#${current.run_id} ${statusLabel(current.status)}` : '未选择'}/>
      </section>

      <div className="shrink-0" aria-live="polite">{error ? <SafeErrorPanel title="操作未完成" detail={error} code="agent_debug_request_failed"/> : notice ? <p className="flex items-center gap-2 border-l-2 border-emerald-500 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 dark:bg-emerald-950/20 dark:text-emerald-100"><Check size={14}/>{notice}</p> : null}</div>

      <div className="agent-workspace-grid" style={{ gridTemplateColumns: gridColumns }}>
        <aside className={`agent-panel grid grid-rows-[auto_minmax(160px,1fr)_auto_minmax(180px,1fr)] ${layout.leftCollapsed ? 'invisible' : ''}`} aria-label="Session 和 Run 导航">
          <div className="agent-panel-header p-3"><div className="relative"><Search className="absolute left-2.5 top-2.5 text-slate-400" size={15}/><label className="sr-only" htmlFor="agent-debug-session-search">搜索 Session</label><input id="agent-debug-session-search" name="agent-debug-session-search" className={`${agentFieldClass} mt-0 py-1.5 pl-8 text-xs`} value={query} placeholder="搜索 Session" onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') setAppliedQuery(query.trim()) }}/></div><div className="mt-2 flex items-center justify-between"><button type="button" className="text-xs font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => setAppliedQuery(query.trim())}>搜索</button><button type="button" className={`text-xs ${showArchived ? 'font-semibold text-amber-700 dark:text-amber-300' : 'text-slate-500 dark:text-slate-400'}`} onClick={() => { resetNewSession(); setShowArchived(value => !value) }}>{showArchived ? '返回活跃' : '查看已归档'}</button></div></div>
          <div className="min-h-0 overflow-y-auto" aria-label="Session 列表">{sessions.map(item => <div key={item.session_id} className={`group border-b border-slate-100 dark:border-slate-800 ${item.session_id === selectedSession ? 'bg-[var(--agent-selected)]' : 'hover:bg-[var(--agent-hover)]'}`}><div className="flex items-start"><button type="button" className="min-w-0 flex-1 px-3 py-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500" onClick={() => selectSession(item.session_id)}><span className="flex items-start justify-between gap-2"><strong className="line-clamp-1 text-[13px]">{item.title}</strong><span className={`shrink-0 text-[11px] ${isFailedStatus(item.last_run_status) ? 'text-rose-600 dark:text-rose-300' : 'text-slate-500 dark:text-slate-400'}`}>{statusLabel(item.last_run_status)}</span></span><span className="mt-1 line-clamp-1 block text-xs text-slate-500 dark:text-slate-400">{item.last_message_preview}</span><span className="mt-1.5 flex gap-3 text-[11px] text-slate-400"><span>{date(item.last_active_at)}</span><span>{item.run_count} Run</span>{isFailedStatus(item.last_run_status) && <span>最近失败</span>}</span></button><details className="relative mr-1 mt-1"><summary className="cursor-pointer list-none rounded-[6px] p-1.5 text-slate-400 opacity-0 hover:bg-slate-100 group-hover:opacity-100 focus:opacity-100 dark:hover:bg-slate-800" aria-label={`管理 Session ${item.title}`}><MoreHorizontal size={16}/></summary><div className="absolute right-0 z-10 w-28 rounded-[7px] border border-slate-200 bg-white p-1 text-xs shadow-lg dark:border-slate-700 dark:bg-slate-900"><button type="button" className="flex w-full items-center gap-2 rounded px-2 py-1.5 hover:bg-slate-100 dark:hover:bg-slate-800" onClick={() => void renameSession(item)}><Pencil size={13}/>重命名</button>{!item.archived && <button type="button" className="flex w-full items-center gap-2 rounded px-2 py-1.5 hover:bg-slate-100 dark:hover:bg-slate-800" onClick={() => void archiveSession(item)}><Archive size={13}/>归档</button>}</div></details></div></div>)}{sessionState === 'loading' && <p className="p-4 text-center text-xs text-slate-500" role="status">正在加载 Session…</p>}{sessionState === 'empty' && <div className="p-3"><CompactEmpty title={showArchived ? '没有已归档 Session' : '暂无 Session'} description={showArchived ? '归档会话会保留完整审计历史。' : '从中间输入问题开始一次隔离调试。'}/></div>}{sessionState === 'stale' && <p className="p-2 text-center text-xs text-amber-700 dark:text-amber-300">刷新失败，继续显示上次数据</p>}{sessionTotal > sessions.length && <button type="button" className="w-full p-2 text-xs font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => void refreshSessions(sessionPage + 1, appliedQuery, true)}>加载更多 Session <ChevronDown className="inline" size={13}/></button>}</div>
          <div className="agent-panel-header flex items-center justify-between px-3 py-2"><div><h2 className="text-[13px] font-semibold">运行记录</h2><p className="text-[11px] text-slate-500 dark:text-slate-400">{selectedSession ? `${runTotal} 个 Run` : '选择 Session 后查看'}</p></div><label className="sr-only" htmlFor="agent-debug-run-filter">筛选运行状态</label><select id="agent-debug-run-filter" name="agent-debug-run-filter" className="rounded-[6px] border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-600 dark:bg-slate-900" value={runFilter} onChange={event => setRunFilter(event.target.value as typeof runFilter)}><option value="all">全部</option><option value="failed">只看失败</option><option value="running">运行中</option><option value="generated">已生成</option></select></div>
          <div className="min-h-0 overflow-y-auto" aria-label="Run 列表">{filteredRuns.map(run => <button type="button" key={run.run_id} className={`grid w-full grid-cols-[18px_minmax(0,1fr)] gap-2 border-b border-slate-100 px-3 py-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500 dark:border-slate-800 ${run.run_id === selectedRun ? 'bg-[var(--agent-selected)]' : 'hover:bg-[var(--agent-hover)]'}`} onClick={() => selectRun(run.run_id)}><span className={`mt-1 h-2.5 w-2.5 rounded-full ${run.status === 'generated' ? 'bg-emerald-500' : isRunningStatus(run.status) ? 'bg-sky-500' : 'bg-rose-500'}`}/><span className="min-w-0"><span className="flex items-center justify-between"><strong className="text-xs">Run #{run.run_id}</strong><span className="text-[11px] text-slate-500 dark:text-slate-400">{shortTime(run.created_at)}</span></span><span className="mt-1 flex flex-wrap gap-x-2 text-[11px] text-slate-500 dark:text-slate-400"><span>{statusLabel(run.status)}</span><span>模型 {run.provider_call_count}</span><span>工具 {run.tool_call_count}</span><span>{run.total_tokens} token</span><span>{duration(run.elapsed_ms)}</span></span>{run.failure_phase && <span className="mt-1 block truncate text-[11px] text-rose-600 dark:text-rose-300">{run.failure_phase} · {run.error_code}</span>}{run.source_run_id && <span className="mt-1 block text-[11px] text-slate-400">来源 Run #{run.source_run_id}</span>}</span></button>)}{selectedSession && !filteredRuns.length && <p className="p-4 text-center text-xs text-slate-500">没有匹配的 Run</p>}{runTotal > runs.length && <button type="button" className="w-full p-2 text-xs font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => void loadMoreRuns()}>加载更多 Run</button>}</div>
        </aside>

        {layout.leftCollapsed ? <div/> : (
          <PanelSeparator
            side="left"
            value={layout.leftWidth}
            onChange={value => updateLayout({ leftWidth: value })}
            onReset={() => updateLayout({ leftWidth: DEFAULT_AGENT_DEBUG_LAYOUT.leftWidth })}
          />
        )}

        <main className="agent-panel flex min-h-0 flex-col" aria-label="对话工作区">
          <div className="agent-panel-header flex shrink-0 items-center justify-between px-4 py-2"><div className="min-w-0"><h2 className="truncate text-[15px] font-semibold">{sessions.find(item => item.session_id === selectedSession)?.title || '新调试会话'}</h2><p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{selectedSession ? `Session ${selectedSession.slice(0, 8)}…` : '问题仅进入隔离 Debug，不进入真实买家聊天'}</p></div>{current && <AgentStatusTag value={current.status}/>}</div>
          <div ref={messageViewport} onScroll={event => { const element = event.currentTarget; nearBottom.current = element.scrollHeight - element.scrollTop - element.clientHeight < 72 }} className="min-h-0 flex-1 overflow-y-auto bg-[var(--agent-page)] px-5 py-4" aria-label="会话消息区域">{history?.messages.map(message => <article key={message.id} className={`group mb-5 flex ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}><div className={`max-w-[78%] ${message.role === 'user' ? 'border-r-2 border-emerald-500 pr-3 text-right' : 'border-l-2 border-slate-300 pl-3 dark:border-slate-600'}`}><div className="flex items-center gap-2 text-[11px] text-slate-500 dark:text-slate-400"><span className="font-semibold">{message.role === 'user' ? '你' : 'Agent'}</span><span>{date(message.created_at)}</span>{message.agent_run_id && <span>Run #{message.agent_run_id}</span>}</div><p className="mt-1 whitespace-pre-wrap break-words text-sm leading-7 text-slate-900 dark:text-slate-100">{normalizeChatPlainText(message.content)}</p><div className={`mt-1 flex gap-2 opacity-0 group-hover:opacity-100 focus-within:opacity-100 ${message.role === 'user' ? 'justify-end' : ''}`}><button type="button" className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-emerald-700 dark:text-slate-400 dark:hover:text-emerald-300" onClick={() => void copyToClipboard(normalizeChatPlainText(message.content))} aria-label={`复制${message.role === 'user' ? '问题' : '回答'}`}><Clipboard size={12}/>复制</button>{message.agent_run_id && <button type="button" className="text-[11px] font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => selectRun(message.agent_run_id!)}>查看执行追踪</button>}</div></div></article>)}{current && isRunningStatus(current.status) && <div className="flex items-center gap-3 border-l-2 border-sky-500 px-3 py-4 text-sm text-sky-800 dark:text-sky-200"><Loader2 className="animate-spin" size={16}/><div><p className="font-semibold">正在生成回答</p><p className="mt-1 text-xs opacity-80">已保留当前内容，完成后会自动更新。</p></div></div>}{current && isFailedStatus(current.status) && !current.final_reply && <RunFailure run={current} busy={rerunBusy} onRerun={() => void rerun(current)} onNavigate={navigate}/>} {!history && historyState !== 'loading' && <div className="flex h-full min-h-[200px] items-center justify-center"><div className="max-w-md text-center"><Sparkles className="mx-auto text-emerald-600" size={24}/><h3 className="mt-3 font-semibold">开始一次隔离问答</h3><p className="mt-1 text-sm leading-6 text-slate-500 dark:text-slate-400">新建或选择 Session，在下方输入问题。最终回答显示在这里，模型、工具与校验显示在右侧。</p></div></div>}{historyState === 'loading' && <div className="space-y-4" aria-hidden="true"><div className="h-16 w-2/3 animate-pulse rounded-[7px] bg-slate-200 dark:bg-slate-800"/><div className="ml-auto h-12 w-1/2 animate-pulse rounded-[7px] bg-slate-200 dark:bg-slate-800"/></div>}</div>
          <div className="shrink-0 border-t border-slate-200 bg-[var(--agent-raised)] p-3 dark:border-slate-800"><div className="mb-2 flex items-center justify-between"><details className="relative"><summary className="cursor-pointer list-none text-xs font-semibold text-slate-600 hover:text-emerald-700 dark:text-slate-300 dark:hover:text-emerald-300">测试用例 <ChevronDown className="inline" size={13}/></summary><div className="absolute bottom-6 left-0 z-10 w-64 rounded-[7px] border border-slate-200 bg-white p-1 shadow-lg dark:border-slate-700 dark:bg-slate-900">{quickQuestions.map(([label, question]) => <button type="button" key={label} className="block w-full rounded px-2 py-2 text-left text-xs hover:bg-slate-100 dark:hover:bg-slate-800" title={question} onClick={() => setInput(question)}>{label}<span className="mt-0.5 line-clamp-1 text-slate-500 dark:text-slate-400">{question}</span></button>)}</div></details><span className={`text-[11px] tabular-nums ${input.length > 900 ? 'text-amber-700 dark:text-amber-300' : 'text-slate-400'}`}>{input.length}/1000</span></div>{!activeCredential && <div className="mb-2 flex items-center justify-between border-l-2 border-amber-500 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-950/20 dark:text-amber-100"><span>当前用户没有已激活凭据，无法调用 DeepSeek。</span><button type="button" className="font-semibold underline" onClick={() => navigate('/admin/agent/config?section=credentials')}>前往配置</button></div>}<div className="flex items-end gap-2"><label className="sr-only" htmlFor="agent-debug-composer">输入调试问题</label><textarea ref={textareaRef} id="agent-debug-composer" name="agent-debug-composer" className={`${agentFieldClass} mt-0 max-h-40 min-h-[46px] resize-none py-3`} rows={1} maxLength={1000} value={input} disabled={history?.archived} placeholder={history?.archived ? '已归档 Session 为只读状态' : selectedSession ? '继续提问；Enter 发送，Shift+Enter 换行' : '输入问题以创建新的 Session'} onCompositionStart={() => { composingRef.current = true }} onCompositionEnd={() => { composingRef.current = false }} onChange={event => { setInput(event.target.value); event.currentTarget.style.height = 'auto'; event.currentTarget.style.height = `${Math.min(160, event.currentTarget.scrollHeight)}px` }} onKeyDown={event => { if (shouldSubmitDebugComposer({ key: event.key, shiftKey: event.shiftKey, isComposing: event.nativeEvent.isComposing, composingRef: composingRef.current, running: running || submittingRef.current, value: input })) { event.preventDefault(); void send() } }}/><button type="button" className="inline-flex h-[46px] w-[46px] shrink-0 items-center justify-center rounded-[7px] bg-emerald-600 text-white hover:bg-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50" disabled={!input.trim() || running || history?.archived || !activeCredential} onClick={() => void send()} aria-label="发送调试问题">{running ? <Loader2 className="animate-spin" size={18}/> : <SendHorizontal size={18}/>}</button></div></div>
        </main>

        {layout.rightCollapsed ? <div/> : (
          <PanelSeparator
            side="right"
            value={layout.rightWidth}
            onChange={value => updateLayout({ rightWidth: value })}
            onReset={() => updateLayout({ rightWidth: DEFAULT_AGENT_DEBUG_LAYOUT.rightWidth })}
          />
        )}

        <aside className={`agent-panel flex min-h-0 flex-col ${layout.rightCollapsed ? 'invisible' : ''}`} aria-label="执行追踪">
          <div className="agent-panel-header shrink-0 px-4 py-2"><div className="flex items-center justify-between"><div><h2 className="flex items-center gap-2 text-[15px] font-semibold"><Activity size={16}/>执行追踪</h2><p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">仅展示服务端持久化安全事件</p></div>{traceState === 'refreshing' && <span className="flex items-center gap-1 text-[11px] text-sky-600 dark:text-sky-300"><Loader2 className="animate-spin" size={12}/>更新中</span>}</div></div>
          {trace?.run && <section className="shrink-0 border-b border-slate-200 px-4 py-3 dark:border-slate-800" aria-label="Run 摘要"><div className="flex items-start justify-between"><div><p className="text-xs text-slate-500 dark:text-slate-400">Run #{trace.run.id}{trace.run.source_run_id ? ` · 来源 #${trace.run.source_run_id}` : ''}</p><div className="mt-1"><AgentStatusTag value={trace.run.status}/></div></div>{currentError?.retryable && current && <button type="button" className={agentSecondaryButtonClass} disabled={rerunBusy} onClick={() => void rerun(current)}><RefreshCw size={13}/>重新运行</button>}</div><dl className="mt-3 grid grid-cols-4 gap-x-3 gap-y-2 text-xs"><div><dt className="text-slate-500 dark:text-slate-400">耗时</dt><dd className="mt-0.5 font-semibold tabular-nums">{duration(trace.run.elapsed_ms)}</dd></div><div><dt className="text-slate-500 dark:text-slate-400">Token</dt><dd className="mt-0.5 font-semibold tabular-nums">{trace.run.total_tokens}</dd></div><div><dt className="text-slate-500 dark:text-slate-400">模型调用</dt><dd className="mt-0.5 font-semibold tabular-nums">{trace.run.provider_call_count}</dd></div><div><dt className="text-slate-500 dark:text-slate-400">工具调用</dt><dd className="mt-0.5 font-semibold tabular-nums">{trace.run.tool_call_count}</dd></div><div><dt className="text-slate-500 dark:text-slate-400">重试</dt><dd className="mt-0.5 font-semibold">{trace.run.retry_count}</dd></div><div className="col-span-3"><dt className="text-slate-500 dark:text-slate-400">Correlation ID</dt><dd className="mt-0.5 flex items-center gap-1 font-mono text-[11px]"><span>{trace.run.correlation_id}</span><button type="button" aria-label="复制 Run correlation ID" className="text-emerald-700 dark:text-emerald-300" onClick={() => void copyToClipboard(trace.run.correlation_id)}><Clipboard size={12}/></button></dd></div><div className="col-span-2"><dt className="text-slate-500 dark:text-slate-400">开始</dt><dd className="mt-0.5">{date(trace.run.started_at)}</dd></div><div className="col-span-2"><dt className="text-slate-500 dark:text-slate-400">完成</dt><dd className="mt-0.5">{date(trace.run.finished_at)}</dd></div></dl></section>}
          <div className="shrink-0 border-b border-slate-200 px-3 py-2 dark:border-slate-800"><div className="relative"><Search className="absolute left-2.5 top-2 text-slate-400" size={14}/><label className="sr-only" htmlFor="agent-debug-trace-search">搜索执行事件</label><input id="agent-debug-trace-search" name="agent-debug-trace-search" className="w-full rounded-[6px] border border-slate-300 bg-white py-1.5 pl-8 pr-2 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900" placeholder="错误码、工具名、Correlation ID" value={traceSearch} onChange={event => { setTraceSearch(event.target.value); setTraceVisible(120) }}/></div><div className="mt-2 flex flex-wrap gap-1" aria-label="执行事件筛选"><Filter className="mr-1 mt-1 text-slate-400" size={13}/>{([['all','全部'],['provider','模型'],['tool','工具'],['validation','校验'],['failed','失败']] as const).map(([value, label]) => <button type="button" key={value} className={`rounded-[6px] px-2 py-1 text-[11px] font-semibold ${traceFilter === value ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900' : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'}`} aria-pressed={traceFilter === value} onClick={() => { setTraceFilter(value); setTraceVisible(120) }}>{label}</button>)}</div></div>
          <div className="min-h-0 flex-1 overflow-y-auto" aria-label="执行 Timeline">{traceState === 'loading' && <div className="space-y-2 p-4" aria-hidden="true">{[1,2,3,4].map(row => <div key={row} className="h-14 animate-pulse rounded-[7px] bg-slate-100 dark:bg-slate-800"/>)}</div>}<AgentExecutionStepTimeline steps={visibleTrace} onSelect={setSelectedStep}/>{filteredTrace.length > visibleTrace.length && <button type="button" className="w-full border-t border-slate-200 p-3 text-xs font-semibold text-emerald-700 dark:border-slate-800 dark:text-emerald-300" onClick={() => setTraceVisible(value => value + 120)}>继续显示 {Math.min(120, filteredTrace.length - visibleTrace.length)} 个事件</button>}{!trace && traceState !== 'loading' && <div className="p-4"><CompactEmpty title="尚未选择 Run" description="从左侧 Run 或中间消息选择一次运行。"/></div>}{traceState === 'stale' && <p className="border-l-2 border-amber-500 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-950/20 dark:text-amber-100">刷新失败，继续显示上次成功的执行轨迹。</p>}</div>
        </aside>
      </div>
      <div className="sr-only" aria-live="polite">{running ? '调试运行进行中' : current?.status === 'generated' ? '调试运行已完成' : currentError?.message || ''}</div>
      <AgentExecutionStepDrawer step={selectedStep} onClose={() => setSelectedStep(null)}/>
    </div>
  </AgentPageShell>
}

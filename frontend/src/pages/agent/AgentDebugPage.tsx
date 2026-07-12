import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Bot, ChevronDown, Loader2, Plus, Search, SendHorizontal, Trash2 } from 'lucide-react'
import { deleteAgentDebugSession, getAgentCredentials, getAgentDebugRuns, getAgentDebugSession, getAgentDebugTrace, getAgentMetrics, getAgentSettings, listAgentDebugSessions, runAgentDebug, type AgentCredential, type AgentMetrics, type AgentSettings, type DebugHistoricalTrace, type DebugRunHistory, type DebugSession, type DebugSessionListItem } from '@/api/agent'
import { getApiErrorMessage } from '@/utils/apiError'
import { presentAgentError } from './agentErrorPresentation'
import { normalizeChatPlainText } from '@/utils/plainText'
import { AgentPageHeader, AgentPageShell, AgentSectionCard, AgentStatusTag, agentFieldClass, agentPrimaryButtonClass } from './AgentPageLayout'
import { AGENT_DEBUG_SESSION_STORAGE_KEY, getInitialDebugSession, isDebugSessionNotFound } from './agentDebugSessionState'

const quickQuestions = ['帮我查一下有没有 Wilson 的网球拍，大概多少钱？', '便宜一点的还有吗？', '这个商品还有多少库存？', '这个价格还能便宜吗？']

const date = (value?: string | null) => value ? new Date(value).toLocaleString() : '-'
const runTone = (value?: string | null) => value === 'generated'
  ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/40 dark:text-emerald-200'
  : value ? 'border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900/70 dark:bg-amber-950/35 dark:text-amber-200'
    : 'border-slate-200 bg-slate-100 text-slate-700 dark:border-slate-600 dark:bg-slate-700 dark:text-slate-200'

function ErrorDetails({ code, backend }: { code?: string | null; backend?: Parameters<typeof presentAgentError>[1] }) {
  const error = presentAgentError(code, backend)
  if (!error) return null
  return <div className="mt-2 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-950 dark:border-amber-900/70 dark:bg-amber-950/25 dark:text-amber-100">
    <p className="font-semibold">{error.message}{error.retryable ? ' · 可重试' : ''}</p>
    <p className="mt-1 leading-5">{error.safe_detail}</p>
    <p className="mt-1 leading-5">建议：{error.action}</p>
    <p className="mt-1 text-[11px] opacity-75">错误代码：{error.code}</p>
  </div>
}

export function AgentDebugPage() {
  const [settings, setSettings] = useState<AgentSettings | null>(null)
  const [credentials, setCredentials] = useState<AgentCredential[]>([])
  const [metrics, setMetrics] = useState<AgentMetrics | null>(null)
  const [sessions, setSessions] = useState<DebugSessionListItem[]>([])
  const [sessionTotal, setSessionTotal] = useState(0)
  const [sessionPage, setSessionPage] = useState(1)
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [sessionsLoading, setSessionsLoading] = useState(true)
  const [selectedSession, setSelectedSession] = useState<string | null>(() => getInitialDebugSession(location.search, localStorage.getItem(AGENT_DEBUG_SESSION_STORAGE_KEY)).sessionId)
  const [history, setHistory] = useState<DebugSession | null>(null)
  const [historyPage, setHistoryPage] = useState(1)
  const [runs, setRuns] = useState<DebugRunHistory[]>([])
  const [selectedRun, setSelectedRun] = useState<number | null>(() => {
    const value = new URLSearchParams(location.search).get('run_id')
    return value ? Number(value) : null
  })
  const [trace, setTrace] = useState<DebugHistoricalTrace | null>(null)
  const [input, setInput] = useState('')
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const sessionLoadSequence = useRef(0)
  const sessionListSequence = useRef(0)
  const selectedSessionRef = useRef(selectedSession)
  const selectedRunRef = useRef(selectedRun)
  const activeCredential = credentials.find(item => item.active)

  useEffect(() => { selectedSessionRef.current = selectedSession }, [selectedSession])
  useEffect(() => { selectedRunRef.current = selectedRun }, [selectedRun])

  const refreshStatus = useCallback(async () => {
    const [nextSettings, nextCredentials, nextMetrics] = await Promise.all([
      getAgentSettings(), getAgentCredentials(), getAgentMetrics('24h'),
    ])
    setSettings(nextSettings)
    setCredentials(nextCredentials)
    setMetrics(nextMetrics)
  }, [])

  const refreshSessions = useCallback(async (page = 1, search = appliedQuery, append = false) => {
    const requestId = ++sessionListSequence.current
    if (!append) setSessionsLoading(true)
    try {
      const response = await listAgentDebugSessions({ page, page_size: 20, query: search })
      if (requestId !== sessionListSequence.current) return response
      setSessions(current => append
        ? [...current, ...response.items.filter(item => !current.some(existing => existing.session_id === item.session_id))]
        : response.items)
      setSessionTotal(response.total)
      setSessionPage(response.page)
      return response
    } finally {
      if (requestId === sessionListSequence.current) setSessionsLoading(false)
    }
  }, [appliedQuery])

  const loadTrace = useCallback(async (runId: number) => {
    try {
      setTrace(await getAgentDebugTrace(runId))
    } catch (cause) {
      setError(getApiErrorMessage(cause, '无法加载历史调用过程'))
    }
  }, [])

  const loadSession = useCallback(async (sessionId: string, page = 1, prepend = false) => {
    const requestId = ++sessionLoadSequence.current
    const [nextHistory, nextRuns] = await Promise.all([getAgentDebugSession(sessionId, page), getAgentDebugRuns(sessionId)])
    if (requestId !== sessionLoadSequence.current) return
    setHistory(current => prepend && current?.session_id === sessionId
      ? { ...nextHistory, messages: [...nextHistory.messages, ...current.messages] }
      : nextHistory)
    setHistoryPage(page)
    setRuns(nextRuns.items)
    const requestedRun = selectedRunRef.current && nextRuns.items.some(run => run.run_id === selectedRunRef.current)
      ? selectedRunRef.current
      : nextRuns.items[0]?.run_id ?? null
    setSelectedRun(requestedRun)
    if (requestedRun) void loadTrace(requestedRun)
  }, [loadTrace])

  const selectSession = useCallback((sessionId: string, runId: number | null = null) => {
    localStorage.setItem(AGENT_DEBUG_SESSION_STORAGE_KEY, sessionId)
    setSelectedSession(sessionId)
    setSelectedRun(runId)
    window.history.replaceState(null, '', `/admin/agent/debug?session_id=${encodeURIComponent(sessionId)}${runId ? `&run_id=${runId}` : ''}`)
  }, [])

  useEffect(() => {
    void refreshStatus().catch(cause => setError(getApiErrorMessage(cause, '无法加载调试台状态')))
  }, [refreshStatus])

  useEffect(() => {
    void refreshSessions(1, appliedQuery).then(response => {
      // An empty search result does not clear a persisted or URL-selected session.
      if (!selectedSessionRef.current && response.items[0]) selectSession(response.items[0].session_id)
    }).catch(cause => setError(getApiErrorMessage(cause, '无法加载调试会话')))
  }, [appliedQuery, refreshSessions, selectSession])

  useEffect(() => {
    if (!selectedSession) {
      setHistory(null)
      setRuns([])
      setTrace(null)
      return
    }
    void loadSession(selectedSession).catch(async cause => {
      if (!isDebugSessionNotFound(cause)) {
        setError(getApiErrorMessage(cause, '无法加载会话历史'))
        return
      }
      // Only a detail 404 proves a saved ID is stale; a temporary empty list cannot.
      localStorage.removeItem(AGENT_DEBUG_SESSION_STORAGE_KEY)
      const response = await refreshSessions(1, '')
      if (selectedSessionRef.current !== selectedSession) return
      if (response.items[0]) selectSession(response.items[0].session_id)
      else {
        setSelectedSession(null)
        setSelectedRun(null)
        window.history.replaceState(null, '', '/admin/agent/debug')
      }
    })
  }, [loadSession, refreshSessions, selectSession, selectedSession])

  const selectRun = (runId: number) => {
    setSelectedRun(runId)
    if (selectedSession) window.history.replaceState(null, '', `/admin/agent/debug?session_id=${encodeURIComponent(selectedSession)}&run_id=${runId}`)
    void loadTrace(runId)
  }

  const clearSelection = () => {
    localStorage.removeItem(AGENT_DEBUG_SESSION_STORAGE_KEY)
    setSelectedSession(null)
    setSelectedRun(null)
    setHistory(null)
    setRuns([])
    setTrace(null)
    setInput('')
    setError(null)
    window.history.replaceState(null, '', '/admin/agent/debug')
  }

  const deleteSession = async (sessionId: string) => {
    if (!confirm('删除调试会话会移除其聊天记录，但保留 Run、Provider 与 Tool 审计历史。是否继续？')) return
    try {
      const wasSelected = selectedSessionRef.current === sessionId
      await deleteAgentDebugSession(sessionId)
      if (wasSelected) clearSelection()
      const response = await refreshSessions(1, '')
      if (wasSelected && response.items[0]) selectSession(response.items[0].session_id)
    } catch (cause) {
      setError(getApiErrorMessage(cause, '删除会话失败'))
    }
  }

  const send = async (message = input) => {
    const content = message.trim()
    if (!content || running) return
    setRunning(true)
    setError(null)
    try {
      const result = await runAgentDebug({ session_id: selectedSession || undefined, message: content })
      if (!result.run_id) throw new Error(result.trace.at(-1)?.summary || '调试运行未创建')
      selectSession(result.session_id, result.run_id)
      await refreshSessions(1, '')
      setInput('')
    } catch (cause) {
      setError(getApiErrorMessage(cause, '调试运行失败'))
    } finally {
      setRunning(false)
    }
  }

  const currentRun = useMemo(() => runs.find(run => run.run_id === selectedRun) || null, [runs, selectedRun])
  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void send()
    }
  }

  return <AgentPageShell>
    <AgentPageHeader
      eyebrow="隔离调试历史"
      title="Agent 调试台"
      description="调试会话、模拟聊天和持久化调用过程均仅对当前管理员可见。"
      actions={<button type="button" className={agentPrimaryButtonClass} onClick={clearSelection}><Plus size={16}/>新建测试会话</button>}
    />
    {error && <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-900/70 dark:bg-rose-950/30 dark:text-rose-200">{error}</p>}

    <AgentSectionCard className="grid gap-3 sm:grid-cols-2 lg:grid-cols-7">
      {[
        ['Agent', settings?.enabled ? '已启用' : '已停用'], ['当前凭据', activeCredential?.name || '未配置'],
        ['版本', activeCredential ? `v${activeCredential.credential_version}` : '-'], ['模型', settings?.default_model || '-'],
        ['商品服务', metrics?.health.product_intelligence.status || 'unknown'], ['工具数', String(settings?.allowed_tools.length || 0)], ['历史会话', String(sessionTotal)],
      ].map(([label, value]) => <div key={label}>
        <p className="text-xs font-medium text-slate-600 dark:text-slate-300">{label}</p>
        <p className="mt-1 truncate text-sm font-semibold text-slate-950 dark:text-white">{label === '商品服务' ? <AgentStatusTag value={value}/> : value}</p>
      </div>)}
    </AgentSectionCard>

    <div className="grid gap-4 xl:grid-cols-[280px_minmax(0,1fr)_400px]">
      <AgentSectionCard className="flex min-h-[680px] flex-col overflow-hidden p-0">
        <div className="border-b border-slate-200 p-3 dark:border-slate-700">
          <div className="relative"><Search className="absolute left-3 top-3 text-slate-500 dark:text-slate-300" size={16}/>
            <input id="agent-debug-session-search" name="agent-debug-session-search" className={`${agentFieldClass} mt-0 pl-9`} value={query} placeholder="搜索会话内容" onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') setAppliedQuery(query.trim()) }}/>
          </div>
        </div>
        <div className="flex-1 overflow-auto p-2" aria-busy={sessionsLoading}>
          {sessions.map(item => <div key={item.session_id} className={`mb-1 rounded-xl transition ${item.session_id === selectedSession ? 'bg-emerald-50 ring-1 ring-emerald-400 dark:bg-emerald-950/30' : 'hover:bg-slate-50 dark:hover:bg-slate-700/40'}`}>
            <button type="button" className="w-full p-3 text-left" onClick={() => selectSession(item.session_id)}>
              <div className="flex justify-between gap-2"><p className="line-clamp-2 text-sm font-semibold text-slate-900 dark:text-white">{item.title}</p><span className={`h-fit rounded-full border px-1.5 py-0.5 text-[10px] font-semibold ${runTone(item.last_run_status)}`}>{item.last_run_status === 'generated' ? '成功' : item.last_run_status ? '失败' : '未运行'}</span></div>
              <p className="mt-1 line-clamp-1 text-xs text-slate-600 dark:text-slate-300">{item.last_message_preview}</p>
              <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-300"><span>{item.message_count} 条消息 · {item.run_count} 次 Run</span><span>{date(item.last_active_at)}</span></div>
            </button>
            <button type="button" className="mb-3 ml-3 inline-flex items-center gap-1 text-xs font-medium text-rose-700 hover:underline dark:text-rose-300" onClick={() => void deleteSession(item.session_id)}><Trash2 size={12}/>删除</button>
          </div>)}
          {sessionsLoading ? <p className="p-6 text-center text-sm text-slate-600 dark:text-slate-300">正在恢复调试会话…</p> : sessions.length === 0 && <p className="p-6 text-center text-sm text-slate-600 dark:text-slate-300">{appliedQuery ? '没有匹配的调试会话' : '暂无调试会话'}</p>}
        </div>
        {sessionTotal > sessions.length && <button type="button" className="border-t border-slate-200 p-3 text-sm font-semibold text-emerald-700 dark:border-slate-700 dark:text-emerald-300" onClick={() => void refreshSessions(sessionPage + 1, appliedQuery, true)}>加载更多 <ChevronDown size={14} className="inline"/></button>}
      </AgentSectionCard>

      <AgentSectionCard className="flex min-h-[680px] flex-col overflow-hidden p-0">
        <div className="flex items-center justify-between border-b border-slate-200 p-4 dark:border-slate-700"><div><h2 className="font-semibold text-slate-950 dark:text-white">模拟聊天记录</h2><p className="mt-1 text-xs text-slate-600 dark:text-slate-300">{selectedSession ? `会话 ${selectedSession.slice(0, 8)}…` : '新建会话后发送模拟问题'}</p></div>{history && history.total_messages > history.messages.length && <button type="button" className="text-xs font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => void loadSession(selectedSession!, historyPage + 1, true)}>加载更早记录</button>}</div>
        <div className="flex-1 space-y-3 overflow-auto bg-slate-50/70 p-4 dark:bg-slate-950/25">
          {history?.messages.map(message => <button type="button" key={message.id} onClick={() => message.agent_run_id && selectRun(message.agent_run_id)} className={`block max-w-[85%] rounded-xl p-3 text-left text-sm shadow-sm ${message.role === 'user' ? 'ml-auto bg-emerald-600 text-white' : 'border border-slate-200 bg-white text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100'} ${message.agent_run_id ? 'cursor-pointer hover:ring-1 hover:ring-emerald-400' : ''}`}><p className="mb-1 text-xs font-medium opacity-70">{message.role === 'user' ? '模拟客户' : 'Agent 回复'}</p><p className="whitespace-pre-wrap break-words leading-6">{normalizeChatPlainText(message.content)}</p><p className="mt-2 text-[11px] opacity-60">{date(message.created_at)} {message.agent_run_id ? `· Run #${message.agent_run_id}` : ''}</p></button>)}
          {runs.filter(run => !run.final_reply).map(run => <div key={`failure-${run.run_id}`} className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-left text-sm text-amber-900 dark:border-amber-900/70 dark:bg-amber-950/25 dark:text-amber-100"><button type="button" className="w-full text-left" onClick={() => selectRun(run.run_id)}><AlertCircle size={15} className="mr-1 inline"/>Run #{run.run_id} 未生成回复<span className="ml-2 text-xs">Provider {run.provider_call_count} · Tool {run.tool_call_count}</span></button><ErrorDetails code={run.error_code} backend={run.error}/></div>)}
          {!history && <div className="pt-32 text-center text-sm text-slate-600 dark:text-slate-300"><Bot className="mx-auto mb-2" size={20}/>选择历史会话，或创建一个新的测试会话。</div>}
          {running && <div className="flex items-center gap-2 text-sm font-medium text-emerald-700 dark:text-emerald-300"><Loader2 size={16} className="animate-spin"/>正在执行安全调试…</div>}
        </div>
        <div className="border-t border-slate-200 p-3 dark:border-slate-700"><div className="mb-2 flex flex-wrap gap-1">{quickQuestions.map(question => <button type="button" key={question} className="rounded-full border border-emerald-200 px-2 py-1 text-xs font-medium text-emerald-800 hover:bg-emerald-50 dark:border-emerald-900/70 dark:text-emerald-200 dark:hover:bg-emerald-950/30" onClick={() => void send(question)}>{question}</button>)}</div><div className="flex gap-2"><textarea id="agent-debug-message" name="agent-debug-message" className={`${agentFieldClass} mt-0 min-h-16 resize-none`} value={input} placeholder="输入模拟客户问题；Enter 发送，Shift+Enter 换行。" onChange={event => setInput(event.target.value)} onKeyDown={onKeyDown}/><button type="button" className="self-end rounded-lg bg-emerald-600 p-3 text-white shadow-sm transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50" disabled={!input.trim() || running} onClick={() => void send()} aria-label="发送模拟问题"><SendHorizontal size={18}/></button></div></div>
      </AgentSectionCard>

      <AgentSectionCard className="min-h-[680px] overflow-auto"><h2 className="font-semibold text-slate-950 dark:text-white">Agent 调用过程</h2><p className="mt-1 text-xs text-slate-600 dark:text-slate-300">只展示安全摘要与已验证的商品依据。</p>{currentRun && <div className="mt-4 grid grid-cols-2 gap-2 text-xs">{[['状态', currentRun.status], ['模型', currentRun.model], ['凭据', trace?.run.credential_name || '-'], ['版本', `v${currentRun.credential_version}`], ['Provider', String(currentRun.provider_call_count)], ['Tool', String(currentRun.tool_call_count)], ['Prompt', String(currentRun.prompt_tokens)], ['Completion', String(currentRun.completion_tokens)], ['Total', String(currentRun.total_tokens)], ['耗时', trace?.run.elapsed_ms ? `${trace.run.elapsed_ms} ms` : '-']].map(([label, value]) => <div className="rounded-lg bg-slate-100 p-2.5 dark:bg-slate-950/55" key={label}><p className="text-slate-600 dark:text-slate-300">{label}</p><p className="mt-1 truncate font-semibold text-slate-950 dark:text-white">{value}</p></div>)}</div>}<ol className="relative mt-5 border-l border-slate-200 dark:border-slate-700">{trace?.trace.map(event => <li className="relative mb-4 ml-5" key={event.sequence}><span className={`absolute -left-[25px] top-1 h-3 w-3 rounded-full ${event.status === 'success' ? 'bg-emerald-500' : 'bg-amber-500'}`}/><div className="rounded-xl border border-slate-200 p-3 dark:border-slate-700"><div className="flex justify-between gap-2"><p className="text-sm font-semibold text-slate-900 dark:text-white">{event.title}</p><span className="text-xs text-slate-600 dark:text-slate-300">{event.latency_ms == null ? '-' : `${event.latency_ms} ms`}</span></div><p className="mt-1 text-xs leading-5 text-slate-700 dark:text-slate-200">{event.summary}</p><ErrorDetails code={event.error_code} backend={event.error}/><p className="mt-2 text-[11px] text-slate-600 dark:text-slate-300">{event.provider_call_index ? `Provider #${event.provider_call_index} · ` : ''}{event.tool_name ? `${event.tool_name} · 结果 ${event.result_count ?? 0}` : ''}</p>{event.tool_name && <details className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50/70 p-2 text-xs text-slate-700 dark:border-emerald-900/70 dark:bg-emerald-950/25 dark:text-slate-100"><summary className="cursor-pointer font-semibold text-emerald-800 dark:text-emerald-200">本轮商品依据</summary>{event.query ? <p className="mt-2">查询词：{event.query}</p> : <p className="mt-2 text-slate-600 dark:text-slate-300">历史记录未保存查询词。</p>}{event.top_matches?.length ? <div className="mt-2 space-y-2">{event.top_matches.map(match => <div className="rounded bg-white p-2 dark:bg-slate-950/70" key={match.product_id}><p className="font-medium">{match.title}</p><p className="mt-1 text-slate-600 dark:text-slate-300">品牌：{match.brand || '-'} · 分类：{match.category_path || '-'}</p><p className="mt-1 text-slate-600 dark:text-slate-300">参考价格：{match.reference_price ?? '未记录'} · 系统记录数量：{match.reported_quantity ?? '未记录'}</p></div>)}</div> : <p className="mt-2 text-slate-600 dark:text-slate-300">历史记录未保存该字段。</p>}</details>}</div></li>)}</ol>{!trace && <p className="mt-20 text-center text-sm text-slate-600 dark:text-slate-300">点击回复、失败 Run 或会话后查看持久化 Trace。</p>}</AgentSectionCard>
    </div>
  </AgentPageShell>
}

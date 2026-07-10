import { useCallback, useEffect, useState } from 'react'
import { Bot, Eraser, Loader2, Plus, SendHorizontal, ShieldCheck } from 'lucide-react'
import { deleteAgentDebugSession, getAgentCredentials, getAgentDebugSession, getAgentMetrics, getAgentSettings, runAgentDebug, type AgentCredential, type AgentMetrics, type AgentSettings, type DebugRunResult } from '@/api/agent'
import { getApiErrorMessage } from '@/utils/apiError'

const quickQuestions = ['帮我查一下有没有 Wilson 的网球拍，大概多少钱？', '便宜一点的还有吗？', '这个商品还有多少库存？', '这个价格还能便宜吗？', '可以保证明天发货吗？']
const lastSessionStorageKey = 'agent-debug:last-session-id'
const card = 'rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-700 dark:bg-slate-800'
const field = 'w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-emerald-500 dark:border-slate-600 dark:bg-slate-900'

export function AgentDebugPage() {
  const [settings, setSettings] = useState<AgentSettings | null>(null); const [credentials, setCredentials] = useState<AgentCredential[]>([]); const [metrics, setMetrics] = useState<AgentMetrics | null>(null)
  const [sessionId, setSessionId] = useState<string | null>(() => localStorage.getItem(lastSessionStorageKey)); const [messages, setMessages] = useState<Array<{ role:'user'|'assistant'; content:string }>>([]); const [input, setInput] = useState(''); const [last, setLast] = useState<DebugRunResult | null>(null); const [loading, setLoading] = useState(false); const [error, setError] = useState<string | null>(null)
  const loadStatus = useCallback(async () => { try { const [s, c, m] = await Promise.all([getAgentSettings(), getAgentCredentials(), getAgentMetrics('24h')]); setSettings(s); setCredentials(c); setMetrics(m) } catch (e) { setError(getApiErrorMessage(e, '无法加载调试台状态')) } }, [])
  useEffect(() => { void loadStatus() }, [loadStatus])
  useEffect(() => {
    if (!sessionId) return
    void getAgentDebugSession(sessionId)
      .then(session => setMessages(session.messages.filter(message => message.role === 'user' || message.role === 'assistant').map(message => ({ role: message.role, content: message.content }))))
      .catch(() => { localStorage.removeItem(lastSessionStorageKey); setSessionId(null) })
  }, [sessionId])
  const active = credentials.find(item => item.active)
  const createSession = () => { localStorage.removeItem(lastSessionStorageKey); setSessionId(null); setMessages([]); setLast(null); setInput(''); setError(null) }
  const clearSession = async () => { try { if (sessionId) await deleteAgentDebugSession(sessionId); createSession() } catch (e) { setError(getApiErrorMessage(e, '清空会话失败')) } }
  const send = async (message = input) => {
    const content = message.trim(); if (!content || loading) return
    setLoading(true); setError(null); setMessages(rows => [...rows, { role: 'user', content }]); setInput('')
    try {
      const result = await runAgentDebug({ session_id: sessionId || undefined, message: content }); const nextSessionId = result.run_id ? result.session_id : null; setSessionId(nextSessionId); if (nextSessionId) localStorage.setItem(lastSessionStorageKey, nextSessionId); setLast(result)
      if (result.reply_text) setMessages(rows => [...rows, { role: 'assistant', content: result.reply_text! }])
      if (result.status !== 'generated') setError(result.trace.at(-1)?.summary || '调试运行未生成回复')
    } catch (e) { setError(getApiErrorMessage(e, '调试运行失败')); setMessages(rows => rows.slice(0, -1)) } finally { setLoading(false) }
  }
  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void send() } }
  const status = settings?.enabled ? '已启用' : '已停用'
  const stats = last ? [['Provider 调用', last.usage.provider_calls], ['Tool Call', last.usage.tool_calls], ['Prompt Tokens', last.usage.prompt_tokens], ['Completion Tokens', last.usage.completion_tokens], ['Total Tokens', last.usage.total_tokens], ['总耗时', `${last.usage.elapsed_ms} ms`]] : []
  return <div className="mx-auto max-w-[1500px]"><header className="mb-5 flex flex-wrap items-end justify-between gap-3"><div><p className="mb-1 flex items-center gap-2 text-sm font-medium text-emerald-600"><ShieldCheck size={16}/>隔离调试环境</p><h1 className="text-2xl font-semibold text-slate-900 dark:text-white">Agent 调试台</h1><p className="mt-1 text-sm text-slate-500">模拟客户提问，复用生产 Agent Tool Loop；仅生成调试结果，不创建草稿，也没有发送权限。</p></div><button className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-700" onClick={createSession}><Plus size={16}/>新建测试会话</button></header>
    {error && <p className="mb-4 rounded-lg bg-red-50 p-3 text-sm text-red-700 dark:bg-red-950/30 dark:text-red-300">{error}</p>}
    <section className={`${card} mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-6`}>
      {[['Agent', status], ['当前凭据', active?.name || '未配置'], ['凭据版本', active ? `v${active.credential_version}` : '-'], ['当前模型', settings?.default_model || '-'], ['Thinking', settings?.thinking_enabled ? '已开启' : '关闭'], ['商品服务', metrics?.health.product_intelligence.status || 'unknown'], ['允许工具', String(settings?.allowed_tools.length ?? 0)]].map(([label, value]) => <div key={label}><p className="text-xs text-slate-500">{label}</p><p className="mt-1 truncate text-sm font-semibold text-slate-800 dark:text-slate-100">{value}</p></div>)}
    </section>
    <div className="grid gap-5 xl:grid-cols-[minmax(0,0.95fr)_minmax(420px,1.05fr)]">
      <section className={`${card} flex min-h-[640px] flex-col`}><div className="mb-4 flex items-center justify-between"><div><h2 className="font-semibold">模拟客户对话</h2><p className="text-xs text-slate-500">{sessionId ? `会话 ${sessionId.slice(0, 8)}…（仅当前管理员可见）` : '首次发送时创建独立会话'}</p></div><button className="inline-flex items-center gap-1 rounded border px-3 py-1.5 text-sm" onClick={() => void clearSession()}><Eraser size={14}/>清空当前会话</button></div>
        <div className="flex-1 space-y-3 overflow-auto rounded-lg bg-slate-50 p-3 dark:bg-slate-900/60">{messages.length === 0 ? <div className="pt-16 text-center text-sm text-slate-500"><Bot className="mx-auto mb-3 text-emerald-600"/>从快捷问题开始，或输入一条模拟客户消息。</div> : messages.map((message, index) => <div key={`${message.role}-${index}`} className={message.role === 'user' ? 'ml-10 rounded-xl bg-emerald-600 p-3 text-sm text-white' : 'mr-10 rounded-xl border bg-white p-3 text-sm text-slate-800 dark:bg-slate-800 dark:text-slate-100'}><p className="mb-1 text-xs opacity-70">{message.role === 'user' ? '模拟客户' : 'Agent 回复'}</p>{message.content}</div>)}{loading && <div className="mr-10 flex items-center gap-2 rounded-xl border bg-white p-3 text-sm dark:bg-slate-800"><Loader2 className="animate-spin text-emerald-600" size={16}/>正在安全执行 Tool Loop…</div>}</div>
        <div className="mt-4"><div className="mb-2 flex flex-wrap gap-2">{quickQuestions.map(question => <button key={question} className="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs text-emerald-700 hover:bg-emerald-100 dark:bg-emerald-950/30" onClick={() => void send(question)}>{question}</button>)}</div><div className="flex gap-2"><textarea className={`${field} min-h-20 resize-none`} value={input} placeholder="输入模拟客户问题。Enter 发送，Shift+Enter 换行。" onChange={event => setInput(event.target.value)} onKeyDown={onKeyDown}/><button className="self-end rounded-lg bg-emerald-600 p-3 text-white disabled:opacity-50" disabled={!input.trim() || loading} onClick={() => void send()} aria-label="发送模拟问题"><SendHorizontal size={18}/></button></div></div>
      </section>
      <section className={`${card} min-h-[640px]`}><h2 className="font-semibold">调用过程</h2><p className="mb-5 text-xs text-slate-500">仅显示安全结构化 Trace；不会展示隐藏推理、提示词、密钥或原始响应。</p>{last ? <><ol className="relative ml-2 border-l border-slate-200 dark:border-slate-700">{last.trace.map(event => <li className="relative mb-5 ml-5" key={event.sequence}><span className={`absolute -left-[27px] top-1 h-3 w-3 rounded-full ${event.status === 'success' ? 'bg-emerald-500' : 'bg-red-500'}`}/><div className="rounded-lg border p-3"><div className="flex items-center justify-between gap-2"><p className="font-medium text-slate-800 dark:text-slate-100">{event.title}</p><span className="text-xs text-slate-500">{event.latency_ms == null ? '-' : `${event.latency_ms} ms`}</span></div><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">{event.summary}</p><p className="mt-2 text-xs text-slate-500">{event.prompt_tokens != null ? `Tokens ${event.prompt_tokens} / ${event.completion_tokens} / ${event.total_tokens}` : ''}{event.result_count != null ? `结果数量 ${event.result_count}` : ''}{event.error_code ? `错误码 ${event.error_code}` : ''}</p></div></li>)}</ol><div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3">{stats.map(([label,value]) => <div className="rounded-lg bg-slate-50 p-3 dark:bg-slate-900" key={label}><p className="text-xs text-slate-500">{label}</p><p className="mt-1 text-base font-semibold">{value}</p></div>)}</div></> : <div className="flex h-96 items-center justify-center text-center text-sm text-slate-500">运行一次模拟会话后，这里会展示预检、上下文、Provider、工具、输出校验和完成状态。</div>}</section>
    </div>
  </div>
}

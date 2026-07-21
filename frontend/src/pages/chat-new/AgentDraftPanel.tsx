import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, CircleSlash2, Clock3, FilePenLine, FlaskConical, Loader2, Send } from 'lucide-react'
import type { AgentConversationInput, ObservedBuyerMessage } from '@/api/agentDrafts'
import { updateAgentSettings } from '@/api/agent'
import { useUIStore } from '@/store/uiStore'
import { type DraftStatus, type DraftTransport, type DraftView, realDraftTransport } from './agentDraftTransport'
import { DevFixtureDraftTransport, type FixtureRetryOutcome, type FixtureState } from './devFixtureDraftTransport'

const MAX_DRAFT_LENGTH = 500
const statusMeta: Record<DraftStatus, { label: string; className: string }> = {
  generating: { label: '生成中', className: 'border-sky-200 bg-sky-50 text-sky-800 dark:border-sky-800 dark:bg-sky-950/50 dark:text-sky-200' },
  pending: { label: '待人工确认', className: 'border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200' },
  edited: { label: '已人工编辑', className: 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200' },
  approved: { label: '已批准', className: 'border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200' },
  sending: { label: '发送中', className: 'border-sky-200 bg-sky-50 text-sky-800 dark:border-sky-800 dark:bg-sky-950/50 dark:text-sky-200' },
  sent: { label: '已发送', className: 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200' },
  dismissed: { label: '已忽略', className: 'border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200' },
  expired: { label: '已过期', className: 'border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200' },
  superseded: { label: '已失效', className: 'border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200' },
  send_failed: { label: '发送失败', className: 'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-200' },
  send_unknown: { label: '发送状态未知', className: 'border-orange-200 bg-orange-50 text-orange-800 dark:border-orange-800 dark:bg-orange-950/50 dark:text-orange-200' },
}

type ConfirmState = { draft: DraftView; content: string } | null

export function AgentDraftPanel({ accountId, chatId, buyerId, recentBuyerMessages = [], onSelectConversation, onSent, transport = realDraftTransport, fixtureTransport, embedded = false }:{ accountId:string; chatId:string; buyerId?:string; recentBuyerMessages?:ObservedBuyerMessage[]; onSelectConversation?:(chatId:string)=>void; onSent?:(text:string)=>void; transport?:DraftTransport; fixtureTransport?:DevFixtureDraftTransport; embedded?:boolean }) {
  const { addToast } = useUIStore()
  const [draft, setDraft] = useState<DraftView | null>(null)
  const [pending, setPending] = useState<DraftView[]>([])
  const [runtimeEnabled, setRuntimeEnabled] = useState<boolean | null>(null)
  const [triggerMode, setTriggerMode] = useState<'manual'|'incoming_draft'>('manual')
  const [autoSendEnabled, setAutoSendEnabled] = useState(false)
  const [configBusy, setConfigBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState<'save' | 'dismiss' | 'send' | null>(null)
  const [confirm, setConfirm] = useState<ConfirmState>(null)
  const [fixtureRevision, setFixtureRevision] = useState(0)
  const latestRequest = useRef(0)
  const latestConversation = useRef('')
  const cancelButtonRef = useRef<HTMLButtonElement>(null)
  const editingRef = useRef(editing)
  const attemptedObservationRef = useRef('')
  useEffect(() => { editingRef.current = editing }, [editing])

  const load = useCallback(async () => {
    if (!accountId || !chatId) { setDraft(null); setPending([]); setLoading(false); return }
    const requestId = ++latestRequest.current
    const conversationKey = `${accountId}:${chatId}`
    latestConversation.current = conversationKey
    setLoading(true)
    try {
      const input: AgentConversationInput = { cookie_id: accountId, chat_id: chatId, buyer_id: buyerId, observed_buyer_messages: recentBuyerMessages }
      const [nextDraft, nextPending, runtime] = await Promise.all([transport.current(input), transport.pending(), transport.runtime()])
      if (latestRequest.current !== requestId || latestConversation.current !== conversationKey) return
      let resolvedDraft = nextDraft
      const observationKey = recentBuyerMessages.map((message) => `${message.source_message_id || ''}:${message.sent_at}`).join('|')
      const terminal = !nextDraft || ['sent','dismissed','expired','superseded'].includes(nextDraft.status)
      if (!fixtureTransport && runtime.enabled && runtime.trigger_mode === 'incoming_draft' && terminal && observationKey && attemptedObservationRef.current !== observationKey) {
        attemptedObservationRef.current = observationKey
        try { resolvedDraft = await transport.generate(input) }
        catch { addToast({ message: '近期买家消息已保留，草稿生成失败，可稍后重试', type: 'error' }) }
      }
      setDraft(resolvedDraft)
      setPending(nextPending.filter((item) => item.account_id === accountId))
      setRuntimeEnabled(runtime.enabled)
      setTriggerMode(runtime.trigger_mode)
      setAutoSendEnabled(runtime.auto_send_enabled)
      if (!editingRef.current) setText(resolvedDraft?.effective_content || '')
    } catch {
      if (latestRequest.current !== requestId || latestConversation.current !== conversationKey) return
      setDraft(null); setPending([])
      addToast({ message: '草稿工作台暂时无法刷新，请稍后重试', type: 'error' })
    } finally {
      if (latestRequest.current === requestId && latestConversation.current === conversationKey) setLoading(false)
    }
  }, [accountId, addToast, buyerId, chatId, fixtureTransport, recentBuyerMessages, transport])

  useEffect(() => { attemptedObservationRef.current=''; setEditing(false); setText(''); void load() }, [accountId, chatId, fixtureRevision, load])
  useEffect(() => {
    if (fixtureTransport || !accountId || !chatId) return
    const timer = window.setInterval(() => { void load() }, 10_000)
    return () => window.clearInterval(timer)
  }, [accountId, chatId, fixtureTransport, load])
  useEffect(() => { if (confirm) cancelButtonRef.current?.focus() }, [confirm])

  const refreshFixture = () => setFixtureRevision((value) => value + 1)
  const beginEdit = () => { setText(draft?.effective_content || ''); setEditing(true) }
  const cancelEdit = () => { setText(draft?.effective_content || ''); setEditing(false) }
  const save = async () => {
    if (!draft || busy) return null
    const content = text.trim()
    if (!content) { addToast({ message: '草稿内容不能为空', type: 'error' }); return null }
    setBusy('save')
    try {
      const next = await transport.update(draft.id, content, draft.version)
      setDraft(next); setText(next.effective_content); setEditing(false)
      addToast({ message: '修改已保存，发送前仍需人工确认', type: 'success' })
      return next
    } catch {
      addToast({ message: '草稿保存失败，已保留当前输入', type: 'error' })
      return null
    } finally { setBusy(null) }
  }
  const dismiss = async () => {
    if (!draft || busy) return
    setBusy('dismiss')
    try {
      const next = await transport.dismiss(draft.id)
      setDraft(next); setEditing(false); setPending((items) => items.filter((item) => item.id !== next.id))
      addToast({ message: '草稿已忽略，不会发送', type: 'success' })
    } catch { addToast({ message: '忽略草稿失败，请稍后重试', type: 'error' }) } finally { setBusy(null) }
  }
  const openConfirmation = async () => {
    if (!draft || busy) return
    let active = draft
    if (editing || text.trim() !== draft.effective_content) {
      const saved = await save()
      if (!saved) return
      active = saved
    }
    setConfirm({ draft: active, content: active.effective_content })
  }
  const approve = async () => {
    if (!confirm || busy) return
    setBusy('send')
    const active = confirm.draft
    setConfirm(null)
    try {
      setDraft({ ...active, status: 'sending' })
      const sent = await transport.approve(active.id)
      setDraft(sent); setText(sent.effective_content); setPending((items) => items.filter((item) => item.id !== sent.id))
      onSent?.(sent.effective_content)
      addToast({ message: fixtureTransport ? 'Fixture 已安全模拟发送结果' : '草稿已发送', type: 'success' })
    } catch {
      try {
        const refreshed = await transport.current({ cookie_id: accountId, chat_id: chatId, buyer_id: buyerId })
        if (refreshed) {
          setDraft(refreshed); setText(refreshed.effective_content)
          addToast({ message: refreshed.status === 'send_unknown' ? '发送状态未知，需要管理员确认' : '发送失败，草稿仍保留，可人工重试', type: 'error' })
          return
        }
      } catch { /* Preserve the fail-closed local state below if refresh fails. */ }
      setDraft((current) => current ? { ...current, status: 'send_failed' } : current)
      addToast({ message: '发送失败，草稿仍保留，可人工重试', type: 'error' })
    } finally { setBusy(null) }
  }
  const reconcile = async (sent: boolean) => {
    if (!draft || busy) return
    setBusy('send')
    try { const next = await transport.reconcile(draft.id, sent, sent ? '管理员已确认外部消息已发送' : '管理员已确认外部消息未发送'); setDraft(next); addToast({ message: sent ? '已确认发送' : '已确认未发送，可人工重试', type: 'success' }) }
    catch { addToast({ message: '人工确认失败，请刷新后重试', type: 'error' }) } finally { setBusy(null) }
  }
  const saveDraftEnabled = async (enabled: boolean) => {
    if (configBusy || fixtureTransport) return
    setConfigBusy(true)
    try {
      const next = await updateAgentSettings({
        enabled,
        trigger_mode: enabled ? 'incoming_draft' : 'manual',
        auto_send_enabled: enabled ? autoSendEnabled : false,
      })
      setRuntimeEnabled(next.enabled); setTriggerMode(next.trigger_mode); setAutoSendEnabled(next.auto_send_enabled)
      addToast({ message: enabled ? '已启用收到消息生成草稿' : '已停用消息草稿', type: 'success' })
      if (enabled) { attemptedObservationRef.current=''; await load() }
    } catch { addToast({ message: '草稿开关保存失败', type: 'error' }) }
    finally { setConfigBusy(false) }
  }
  const saveAutoSend = async (enabled: boolean) => {
    if (configBusy || fixtureTransport) return
    setConfigBusy(true)
    try {
      const next = await updateAgentSettings({
        enabled: enabled ? true : Boolean(runtimeEnabled),
        trigger_mode: enabled ? 'incoming_draft' : triggerMode,
        auto_send_enabled: enabled,
      })
      setRuntimeEnabled(next.enabled); setTriggerMode(next.trigger_mode); setAutoSendEnabled(next.auto_send_enabled)
      addToast({ message: enabled ? '自动发送已启用；仍受报价与发送校验约束' : '自动发送已关闭', type: 'success' })
      if (enabled) { attemptedObservationRef.current=''; await load() }
    } catch { addToast({ message: '自动发送开关保存失败', type: 'error' }) }
    finally { setConfigBusy(false) }
  }
  // Older rows used `approved` as a pre-send state. Present them as pending
  // so operators can complete, edit, or dismiss them instead of seeing a
  // permanent sending indicator.
  const state = draft?.status === 'approved' ? 'pending' : draft?.status
  const canAct = state === 'pending' || state === 'edited' || state === 'send_failed'
  const isFixture = !!fixtureTransport
  const currentPending = pending.length
  const draftEnabled = Boolean(runtimeEnabled && triggerMode === 'incoming_draft')
  const confirmEnabled = Boolean(draft && canAct && !busy)

  return <section aria-label="Agent 草稿工作台" className={`${embedded ? "h-full min-h-0 bg-white dark:bg-slate-900" : "overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-900"} flex flex-col`}>
    <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
      {(state || currentPending > 0 || isFixture) && <div className="flex min-h-7 items-center justify-between gap-2">
        <div className="flex items-center gap-2">{state && <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-1 text-xs font-medium ${statusMeta[state].className}`}>{statusMeta[state].label}</span>}{isFixture && <span className="inline-flex items-center gap-1 text-xs font-semibold text-amber-800"><FlaskConical className="h-3.5 w-3.5"/>Fixture</span>}</div>
        {currentPending > 0 && <button type="button" onClick={() => pending[0]?.chat_id && onSelectConversation?.(pending[0].chat_id)} className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-600 hover:text-emerald-700"><Clock3 className="h-3.5 w-3.5"/>待确认 {currentPending}</button>}
      </div>}
      {loading ? <div className="flex items-center gap-2 p-3 text-sm text-slate-600 dark:text-slate-300"><Loader2 className="h-4 w-4 animate-spin"/>正在刷新草稿…</div> : state === 'send_unknown' ? <div className="rounded-lg border border-orange-200 bg-orange-50 p-3 text-sm leading-6 text-orange-900 dark:border-orange-800 dark:bg-orange-950/40 dark:text-orange-100"><span className="flex items-center gap-2 font-medium"><AlertTriangle className="h-4 w-4"/>发送状态未知，禁止普通重试</span><p className="mt-1 text-xs">必须由管理员确认外部系统是否收到消息。</p><div className="mt-3 grid grid-cols-2 gap-2"><button type="button" onClick={() => void reconcile(false)} disabled={!!busy} className="rounded-md border border-orange-300 px-2 py-1.5 text-xs font-medium">确认未发送</button><button type="button" onClick={() => void reconcile(true)} disabled={!!busy} className="rounded-md bg-orange-700 px-2 py-1.5 text-xs font-medium text-white">确认已发送</button></div></div> : state === 'generating' ? <div className="rounded-lg border border-sky-200 bg-sky-50 p-3 text-sm leading-6 text-sky-900"><span className="flex items-center gap-2 font-medium"><Loader2 className="h-4 w-4 animate-spin"/>正在生成回复草稿</span></div> : state === 'dismissed' || state === 'superseded' || state === 'expired' ? <div className="p-3 text-sm leading-6 text-slate-600"><span className="flex items-center gap-2 font-medium"><CircleSlash2 className="h-4 w-4"/>该草稿已结束处理。</span></div> : state === 'sending' ? <div className="rounded-lg border border-sky-200 bg-sky-50 p-3 text-sm leading-6 text-sky-900"><span className="flex items-center gap-2 font-medium"><Loader2 className="h-4 w-4 animate-spin"/>正在发送，操作已锁定。</span></div> : state === 'sent' ? <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm leading-6 text-emerald-900"><span className="flex items-center gap-2 font-medium"><CheckCircle2 className="h-4 w-4"/>草稿已发送。</span></div> : state === 'send_failed' ? <><div className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm leading-6 text-rose-900"><span className="flex items-center gap-2 font-medium"><AlertTriangle className="h-4 w-4"/>发送没有完成，草稿已保留。</span></div><DraftText content={draft?.effective_content || ''}/></> : draft && canAct ? <>{editing ? <><Editor value={text} onChange={setText} disabled={busy === 'save'}/><div className="grid grid-cols-2 gap-2"><button type="button" onClick={() => void save()} disabled={busy === 'save' || !text.trim()} className="rounded-lg bg-emerald-600 px-3 py-2 text-sm font-medium text-white">保存编辑</button><button type="button" onClick={cancelEdit} disabled={busy === 'save'} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700">取消</button></div></> : <><DraftText content={draft.effective_content}/><div className="flex items-center justify-between gap-2 text-xs text-slate-500"><span>草稿版本 v{draft.version}</span><div className="flex gap-2"><button type="button" onClick={() => void dismiss()} disabled={!!busy} className="font-semibold hover:text-rose-700">忽略</button><button type="button" onClick={beginEdit} disabled={!!busy} className="font-semibold text-emerald-700"><FilePenLine className="mr-1 inline h-3.5 w-3.5"/>编辑</button></div></div></>}</> : <div className="flex min-h-24 items-center justify-center text-sm text-slate-400">暂无待处理草稿</div>}
      {fixtureTransport && <FixtureControls transport={fixtureTransport} chatId={chatId} onChange={refreshFixture}/>}
    </div>
    <div className="grid shrink-0 grid-cols-[auto_auto_minmax(96px,1fr)] items-center gap-3 border-t border-slate-200 bg-slate-50/80 px-3 py-2.5 dark:border-slate-700 dark:bg-slate-800/70">
      <label className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs font-semibold text-slate-700"><input id="agent-draft-enabled" name="agent_draft_enabled" type="checkbox" checked={draftEnabled} disabled={configBusy || isFixture} onChange={(event)=>void saveDraftEnabled(event.target.checked)} className="h-4 w-4 accent-emerald-700"/>启用草稿</label>
      <label className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs font-semibold text-slate-700"><input id="agent-auto-send-enabled" name="agent_auto_send_enabled" type="checkbox" checked={autoSendEnabled} disabled={configBusy || isFixture} onChange={(event)=>void saveAutoSend(event.target.checked)} className="h-4 w-4 accent-emerald-700"/>自动发送</label>
      <button type="button" onClick={() => void openConfirmation()} disabled={!confirmEnabled || configBusy} className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-emerald-700 px-3 text-sm font-semibold text-white transition hover:bg-emerald-800 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-500"><Send className="h-4 w-4"/>确认发送</button>
    </div>
    {confirm && <SendConfirmation confirm={confirm} buyerId={buyerId} busy={busy === 'send'} cancelRef={cancelButtonRef} onCancel={() => setConfirm(null)} onConfirm={() => void approve()} fixture={isFixture}/>}
  </section>
}

function DraftText({ content }:{content:string}) {
  const segments = content.split('；').map((item)=>item.trim()).filter(Boolean).slice(0,5)
  return <div className="max-h-64 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-800/70"><p className="mb-2 text-[11px] font-semibold text-slate-500">确认后将按顺序发送 {segments.length || 1} 条消息</p><div className="space-y-2">{(segments.length?segments:[content]).map((segment,index)=><div key={`${index}:${segment}`} className="ml-auto w-fit max-w-[92%] whitespace-pre-wrap break-words rounded-xl rounded-br-sm bg-emerald-600 px-3 py-2 text-sm leading-6 text-white"><span className="sr-only">第 {index+1} 条：</span>{segment}</div>)}</div></div>
}
function Editor({ value, onChange, disabled }:{value:string; onChange:(value:string)=>void; disabled:boolean}) { return <div><textarea aria-label="编辑草稿内容" value={value} onChange={(event) => onChange(event.target.value)} maxLength={MAX_DRAFT_LENGTH} disabled={disabled} className="min-h-36 w-full resize-y rounded-lg border border-emerald-300 bg-white p-3 text-sm leading-6 text-slate-900 outline-none focus:ring-2 focus:ring-emerald-500 disabled:opacity-60 dark:border-emerald-800 dark:bg-slate-950 dark:text-slate-100"/><p className="mt-1 text-right text-xs text-slate-500">{value.length}/{MAX_DRAFT_LENGTH}</p></div> }

function FixtureControls({ transport, chatId, onChange }:{transport:DevFixtureDraftTransport; chatId:string; onChange:()=>void}) {
  const [retryOutcome, setRetryOutcome] = useState<FixtureRetryOutcome>(() => transport.retryOutcome())
  const [simulatingRetry, setSimulatingRetry] = useState(false)
  const setState = (value: FixtureState) => { transport.setState(chatId, value); onChange() }
  const simulateRetry = async () => { setSimulatingRetry(true); try { await transport.simulateRetry(chatId) } catch {} finally { setSimulatingRetry(false); onChange() } }
  return <details className="border-t border-dashed border-amber-300 pt-3 dark:border-amber-700"><summary className="flex cursor-pointer list-none items-center justify-between text-xs font-semibold text-amber-800 dark:text-amber-200">开发状态切换器<ChevronDown className="h-3.5 w-3.5"/></summary><div className="mt-3 space-y-2"><label className="block text-xs text-slate-600 dark:text-slate-300" htmlFor="fixture-draft-state">当前会话状态<select id="fixture-draft-state" name="fixture_draft_state" aria-label="Fixture 草稿状态" defaultValue="" onChange={(event) => { if (event.target.value) setState(event.target.value as FixtureState); event.currentTarget.value = '' }} className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800"><option value="">选择状态…</option><option value="none">none</option><option value="generating">generating</option><option value="pending">pending</option><option value="edited">edited</option><option value="dismissed">dismissed</option><option value="superseded">superseded</option><option value="send_failed">send_failed</option></select></label><label className="block text-xs text-slate-600 dark:text-slate-300" htmlFor="fixture-retry-outcome">retry 模拟结果<select id="fixture-retry-outcome" name="fixture_retry_outcome" aria-label="Fixture retry 结果" value={retryOutcome} onChange={(event) => { const value = event.target.value as FixtureRetryOutcome; setRetryOutcome(value); transport.setRetryOutcome(value) }} className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-600 dark:bg-slate-800"><option value="success">成功（转为已发送）</option><option value="failure">再次失败（保持失败）</option></select></label><button type="button" onClick={() => void simulateRetry()} disabled={simulatingRetry} className="w-full rounded-md border border-amber-300 px-2 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-50 disabled:opacity-50 dark:border-amber-700 dark:text-amber-100 dark:hover:bg-amber-950/40">{simulatingRetry ? '正在模拟 retry…' : '安全模拟 retry（不发送）'}</button><button type="button" onClick={() => { transport.reset(); setRetryOutcome('success'); onChange() }} className="text-xs font-medium text-amber-800 underline underline-offset-2 dark:text-amber-200">重置全部 Fixture 数据</button></div></details>
}

function SendConfirmation({ confirm, buyerId, busy, cancelRef, onCancel, onConfirm, fixture }:{confirm:NonNullable<ConfirmState>; buyerId?:string; busy:boolean; cancelRef:RefObject<HTMLButtonElement>; onCancel:()=>void; onConfirm:()=>void; fixture:boolean}) { return <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4" role="presentation"><div role="dialog" aria-modal="true" aria-labelledby="agent-draft-send-title" className="w-full max-w-lg rounded-xl bg-white p-5 shadow-2xl dark:bg-slate-900"><h2 id="agent-draft-send-title" className="text-base font-semibold text-slate-950 dark:text-white">确认发送草稿</h2><p className="mt-2 text-sm leading-6 text-slate-600 dark:text-slate-300">目标会话：{buyerId || '当前买家会话'}。{fixture ? '这是开发 Fixture 模拟，不会连接任何真实闲鱼会话。' : '发送后将进入真实闲鱼会话，请确认内容无误。'}</p><div className="mt-3 max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-sm leading-6 text-slate-800 dark:bg-slate-800 dark:text-slate-100">{confirm.content}</div><div className="mt-5 flex justify-end gap-2"><button type="button" ref={cancelRef} autoFocus onClick={onCancel} disabled={busy} className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800">取消</button><button type="button" onClick={onConfirm} disabled={busy} className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-50">{busy && <Loader2 className="mr-1 inline h-4 w-4 animate-spin"/>}确认发送</button></div></div></div> }

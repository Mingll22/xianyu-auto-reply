import { useCallback, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, BookOpenCheck, DatabaseZap, Loader2, MessageSquareText, RefreshCw, ShieldCheck } from 'lucide-react'
import { getChatAccounts, type ChatAccount } from '@/api/chatNew'
import {
  approvePolicyCandidate,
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
  AgentSectionCard,
  AgentStatusTag,
  CompactEmpty,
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

export function ConversationPolicyPage() {
  const [view, setView] = useState<View>('sync')
  const [accounts, setAccounts] = useState<ChatAccount[]>([])
  const [accountId, setAccountId] = useState('')
  const [statuses, setStatuses] = useState<SyncStatus[]>([])
  const [runs, setRuns] = useState<SyncRun[]>([])
  const [conversations, setConversations] = useState<CanonicalConversation[]>([])
  const [selectedConversation, setSelectedConversation] = useState<number | null>(null)
  const [messages, setMessages] = useState<CanonicalMessage[]>([])
  const [ambiguous, setAmbiguous] = useState<CanonicalMessage[]>([])
  const [candidates, setCandidates] = useState<PolicyCandidate[]>([])
  const [candidateStatus, setCandidateStatus] = useState('pending')
  const [selectedCandidate, setSelectedCandidate] = useState<PolicyCandidate | null>(null)
  const [policies, setPolicies] = useState<ReviewedPolicy[]>([])
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [reviewText, setReviewText] = useState('')
  const [mergeKey, setMergeKey] = useState('')

  const load = useCallback(async () => {
    setError(null)
    try {
      const accountPage = await getChatAccounts(1, 100)
      setAccounts(accountPage.data)
      const resolved = accountId || accountPage.data[0]?.account_id || ''
      if (!accountId && resolved) setAccountId(resolved)
      const [statusData, runData, conversationData, ambiguousData, candidateData, policyData] = await Promise.all([
        getSyncStatus(resolved || undefined), getSyncRuns(resolved || undefined), listCanonicalConversations(resolved || undefined),
        listAmbiguousMessages(), listPolicyCandidates(candidateStatus || undefined), listReviewedPolicies(),
      ])
      setStatuses(statusData.items); setRuns(runData.items); setConversations(conversationData.items)
      setAmbiguous(ambiguousData.items); setCandidates(candidateData.items); setPolicies(policyData.items)
    } catch (reason) { setError(getApiErrorMessage(reason, '加载会话同步与策略数据失败')) }
  }, [accountId, candidateStatus])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!selectedConversation) { setMessages([]); return }
    void listCanonicalMessages(selectedConversation).then(result => setMessages(result.items)).catch(reason => setError(getApiErrorMessage(reason, '加载 Canonical 消息失败')))
  }, [selectedConversation])

  const perform = async (key: string, action: () => Promise<unknown>) => {
    setBusy(key); setError(null)
    try { await action(); await load() } catch (reason) { setError(getApiErrorMessage(reason, '操作未完成')) } finally { setBusy('') }
  }
  const selected = useMemo(() => conversations.find(item => item.id === selectedConversation) || null, [conversations, selectedConversation])

  const openCandidate = async (id: number) => {
    setBusy(`candidate-${id}`)
    try { const row = await getPolicyCandidate(id); setSelectedCandidate(row); setReviewText(row.response_guideline || row.proposed_rule || '') } catch (reason) { setError(getApiErrorMessage(reason, '加载候选详情失败')) } finally { setBusy('') }
  }

  return <AgentPageShell workspace>
    <div className="flex h-full min-h-0 flex-col gap-4">
      <AgentPageHeader title="会话与策略" description="只读同步在线会话，审计 Canonical 消息来源，并审核可信人工经验。这里不提供任何真实发送能力。" actions={<button type="button" className={agentSecondaryButtonClass} onClick={() => void load()} disabled={!!busy}><RefreshCw size={15}/>刷新</button>}/>
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-3 py-2 dark:border-slate-700 dark:bg-slate-800">
        <nav className="flex flex-wrap gap-1" aria-label="会话与策略页面">
          {([['sync', '同步状态', DatabaseZap], ['messages', 'Canonical 消息', MessageSquareText], ['candidates', '策略候选', ShieldCheck], ['policies', '正式策略', BookOpenCheck]] as const).map(([key, label, Icon]) => <button key={key} type="button" aria-current={view === key ? 'page' : undefined} className={`inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-semibold ${view === key ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900' : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-700'}`} onClick={() => setView(key)}><Icon size={15}/>{label}</button>)}
        </nav>
        <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">在线账号<select className={`${agentFieldClass} !mt-0 min-w-56`} value={accountId} onChange={event => { setAccountId(event.target.value); setSelectedConversation(null) }}><option value="">选择账号</option>{accounts.map(account => <option key={account.account_id} value={account.account_id}>{account.display_name || account.remark || shortId(account.account_id)} · {account.connected ? '已连接' : '未连接'}</option>)}</select></label>
      </div>
      {error && <SafeErrorPanel detail={error}/>}
      <main className="min-h-0 flex-1 overflow-auto">
        {view === 'sync' && <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(420px,.8fr)]">
          <AgentSectionCard><div className="mb-4 flex items-center justify-between gap-3"><div><h2 className="font-semibold text-slate-950 dark:text-white">增量同步游标</h2><p className="mt-1 text-xs text-slate-500">游标仅在事务成功后推进；手工操作仍为只读远端。</p></div><button type="button" className={agentPrimaryButtonClass} disabled={!accountId || !!busy} onClick={() => void perform('sync-list', () => syncConversationList(accountId))}>{busy === 'sync-list' ? <Loader2 className="animate-spin" size={15}/> : <DatabaseZap size={15}/>}同步会话列表</button></div>
            {statuses.length === 0 ? <CompactEmpty title="尚无同步游标" description="选择在线账号并执行首次会话列表同步。"/> : <div className="space-y-2">{statuses.map((row, index) => <div key={`${row.scope}-${row.platform_conversation_id || index}`} className="grid grid-cols-[minmax(0,1fr)_auto] gap-3 rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700"><div><div className="font-semibold text-slate-900 dark:text-white">{row.scope === 'account' ? '账号会话列表' : `会话 ${shortId(row.platform_conversation_id)}`}</div><div className="mt-1 text-xs text-slate-500">最后成功 {localTime(row.last_success_at)} · cursor v{row.cursor_version}</div></div><AgentStatusTag value={row.last_error_code ? 'failed' : row.last_success_at ? 'healthy' : 'unknown'}/></div>)}</div>}
          </AgentSectionCard>
          <AgentSectionCard><h2 className="mb-3 font-semibold text-slate-950 dark:text-white">最近同步运行</h2>{runs.length === 0 ? <CompactEmpty title="暂无运行记录" description="运行只保存计数和安全错误码，不保存原始聊天响应。"/> : <div className="space-y-2">{runs.slice(0, 12).map(row => <div key={row.sync_run_id} className="rounded-xl bg-slate-50 p-3 text-sm dark:bg-slate-950/30"><div className="flex items-center justify-between"><span className="font-semibold">{row.scope === 'account' ? '会话列表' : shortId(row.platform_conversation_id)}</span><AgentStatusTag value={row.status === 'completed' ? 'healthy' : row.status}/></div><div className="mt-2 grid grid-cols-5 gap-2 text-center text-xs text-slate-500"><span>读取 {row.fetched_count}</span><span>新增 {row.inserted_count}</span><span>更新 {row.updated_count}</span><span>去重 {row.deduplicated_count}</span><span>歧义 {row.ambiguous_count}</span></div></div>)}</div>}</AgentSectionCard>
        </div>}
        {view === 'messages' && <div className="grid min-h-[540px] gap-4 xl:grid-cols-[330px_minmax(0,1fr)_320px]">
          <AgentSectionCard className="overflow-auto"><div className="mb-3 flex items-center justify-between"><h2 className="font-semibold">会话</h2><span className="text-xs text-slate-500">{conversations.length} 条</span></div>{conversations.length === 0 ? <CompactEmpty title="暂无会话" description="请先同步会话列表。"/> : <div className="space-y-2">{conversations.map(row => <button key={row.id} type="button" className={`w-full rounded-xl border p-3 text-left ${selectedConversation === row.id ? 'border-emerald-500 bg-emerald-50 dark:bg-emerald-950/20' : 'border-slate-200 hover:border-slate-300 dark:border-slate-700'}`} onClick={() => setSelectedConversation(row.id)}><div className="flex justify-between gap-2"><span className="font-semibold">{shortId(row.platform_conversation_id)}</span>{row.needs_message_sync && <span className="text-xs text-amber-700">待同步</span>}</div><div className="mt-1 text-xs text-slate-500">{localTime(row.last_message_at)}</div></button>)}</div>}</AgentSectionCard>
          <AgentSectionCard className="overflow-auto"><div className="mb-3 flex flex-wrap items-center justify-between gap-2"><h2 className="font-semibold">统一消息流</h2><div className="flex gap-2">{selected && <><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform('summary', () => refreshConversationSummary(selected.id))}>刷新摘要</button><button type="button" className={agentPrimaryButtonClass} disabled={!!busy} onClick={() => void perform('sync-message', () => syncConversationMessages(selected.account_id, selected.platform_conversation_id))}>增量同步</button></>}</div></div>{messages.length === 0 ? <CompactEmpty title="选择一个会话" description="消息只从 Canonical Store 展示，不拼接 Draft 或 Run 输出。"/> : <div className="space-y-3">{messages.map(message => <article key={message.id} className={`max-w-[88%] rounded-xl border p-3 ${message.sender_role === 'seller' ? 'ml-auto border-emerald-200 bg-emerald-50/70 dark:border-emerald-900 dark:bg-emerald-950/25' : 'border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-950/30'}`}><div className="mb-2 flex flex-wrap items-center gap-2 text-xs"><strong>{message.sender_role === 'seller' ? '卖家' : message.sender_role === 'buyer' ? '买家' : '系统'}</strong><span className="rounded bg-white/70 px-1.5 py-0.5 dark:bg-slate-800">{originLabel[message.content_origin] || message.content_origin}</span><span className="text-slate-500">{message.dispatch_origin} · {message.origin_confidence}</span>{message.reconciliation_status === 'ambiguous' && <AlertTriangle className="text-amber-600" size={14}/>}</div><p className="whitespace-pre-wrap break-words text-sm text-slate-800 dark:text-slate-100">{message.is_recalled ? '（消息已撤回）' : message.content || `［${message.message_type}］`}</p><div className="mt-2 text-[11px] text-slate-400">#{message.id} · {localTime(message.remote_created_at)} · revision {message.revision}</div></article>)}</div>}</AgentSectionCard>
          <AgentSectionCard className="overflow-auto"><h2 className="mb-3 font-semibold">未匹配与歧义</h2>{ambiguous.length === 0 ? <CompactEmpty title="没有待处理项" description="未知卖家来源仍会保持 probable/unknown，不会自动转为可信人工。"/> : <div className="space-y-2">{ambiguous.map(row => <div key={row.id} className="rounded-xl border border-amber-200 bg-amber-50/60 p-3 text-sm dark:border-amber-900 dark:bg-amber-950/20"><div className="flex justify-between"><strong>消息 #{row.id}</strong><span className="text-xs">{row.reconciliation_status}</span></div><p className="mt-2 line-clamp-3 text-slate-600 dark:text-slate-300">{row.content}</p><div className="mt-2 text-xs text-slate-500">{row.reply_type} · {row.origin_confidence}</div></div>)}</div>}</AgentSectionCard>
        </div>}
        {view === 'candidates' && <div className="grid gap-4 xl:grid-cols-[minmax(420px,.8fr)_minmax(0,1.2fr)]">
          <AgentSectionCard><div className="mb-3 flex flex-wrap items-center justify-between gap-2"><h2 className="font-semibold">待审核候选</h2><div className="flex gap-2"><select className={`${agentFieldClass} !mt-0`} value={candidateStatus} onChange={event => setCandidateStatus(event.target.value)}><option value="pending">待审核</option><option value="approved">已通过</option><option value="rejected">已拒绝</option><option value="one_time_exception">一次性特例</option><option value="">全部</option></select><button type="button" className={agentPrimaryButtonClass} disabled={!selectedConversation || !!busy} onClick={() => void perform('generate', () => generatePolicyCandidates(selectedConversation ? [selectedConversation] : []))}>从所选会话提炼</button></div></div>{candidates.length === 0 ? <CompactEmpty title="暂无候选" description="仅高置信人工回复或实质性人工修改可进入提炼。"/> : <div className="space-y-2">{candidates.map(row => <button key={row.id} type="button" className="w-full rounded-xl border border-slate-200 p-3 text-left hover:border-emerald-400 dark:border-slate-700" onClick={() => void openCandidate(row.id)}><div className="flex justify-between gap-2"><strong>{row.intent || '未分类意图'}</strong><AgentStatusTag value={row.status}/></div><div className="mt-2 flex gap-3 text-xs text-slate-500"><span>支持 {row.support_count}</span><span>冲突 {row.conflict_count}</span><span>置信度 {Math.round(row.confidence * 100)}%</span><span className={row.risk_level === 'high' ? 'font-semibold text-rose-700' : ''}>{row.risk_level} risk</span></div></button>)}</div>}</AgentSectionCard>
          <AgentSectionCard>{!selectedCandidate ? <CompactEmpty title="选择候选查看证据" description="审核前请确认触发条件、来源消息和风险提示。"/> : <div className="space-y-4"><div><div className="flex items-center justify-between"><h2 className="text-lg font-semibold">{selectedCandidate.intent}</h2><AgentStatusTag value={selectedCandidate.status}/></div><p className="mt-2 text-sm text-slate-600 dark:text-slate-300">{selectedCandidate.proposed_rule}</p></div><div className="rounded-xl bg-slate-50 p-3 dark:bg-slate-950/30"><h3 className="text-sm font-semibold">脱敏证据</h3>{selectedCandidate.evidence?.map(item => <div key={item.message_id} className="mt-3 border-t border-slate-200 pt-3 text-sm dark:border-slate-700"><p className="text-slate-500">买家：{item.buyer_question_context || '无可用前序问题'}</p><p className="mt-1">卖家：{item.seller_reply}</p><p className="mt-1 text-xs text-slate-500">{originLabel[item.content_origin]} · {item.origin_confidence}</p></div>)}</div><label className="block text-sm font-medium">审核后的正式指令<textarea className={`${agentFieldClass} min-h-28`} value={reviewText} onChange={event => setReviewText(event.target.value)} maxLength={4000}/></label><label className="block text-sm font-medium">合并到 policy key（可选）<input className={agentFieldClass} value={mergeKey} onChange={event => setMergeKey(event.target.value)} maxLength={120}/></label><div className="flex flex-wrap gap-2"><button type="button" className={agentPrimaryButtonClass} disabled={!!busy || !reviewText.trim()} onClick={() => void perform('approve', () => approvePolicyCandidate(selectedCandidate.id, { instructions: reviewText.trim(), merge_policy_key: mergeKey.trim() || undefined }))}>编辑后通过并发布</button><button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform('one-time', () => rejectPolicyCandidate(selectedCandidate.id, '审核标记为一次性特例', true))}>一次性特例</button><button type="button" className="rounded-lg border border-rose-300 px-3 py-2 text-sm font-semibold text-rose-700" disabled={!!busy} onClick={() => void perform('reject', () => rejectPolicyCandidate(selectedCandidate.id, '人工审核拒绝'))}>拒绝</button></div></div>}</AgentSectionCard>
        </div>}
        {view === 'policies' && <AgentSectionCard><div className="mb-4 flex items-center justify-between"><div><h2 className="font-semibold">版本化正式策略</h2><p className="mt-1 text-xs text-slate-500">Runtime 只召回已发布、未过期且作用域匹配的版本。</p></div></div>{policies.length === 0 ? <CompactEmpty title="暂无正式策略" description="候选通过人工审核后才会发布。"/> : <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-left text-sm"><thead className="text-xs uppercase tracking-wide text-slate-500"><tr><th className="pb-3">Policy</th><th className="pb-3">版本</th><th className="pb-3">状态</th><th className="pb-3">优先级</th><th className="pb-3">指令</th><th className="pb-3 text-right">操作</th></tr></thead><tbody>{policies.map(row => <tr key={row.id} className="border-t border-slate-200 dark:border-slate-700"><td className="py-3 font-mono text-xs">{row.policy_key}</td><td>v{row.version}</td><td><AgentStatusTag value={row.status === 'published' ? 'enabled' : row.status}/></td><td>{row.priority}</td><td className="max-w-xl py-3 pr-4 text-slate-600 dark:text-slate-300">{row.instructions}</td><td className="text-right">{row.status === 'published' && <button type="button" className={agentSecondaryButtonClass} disabled={!!busy} onClick={() => void perform(`disable-${row.id}`, () => disableReviewedPolicy(row.id))}>停用</button>}</td></tr>)}</tbody></table></div>}</AgentSectionCard>}
      </main>
    </div>
  </AgentPageShell>
}

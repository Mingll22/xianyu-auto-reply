import { useEffect, useRef, useState } from 'react'
import { Check, Copy, ExternalLink, X } from 'lucide-react'
import type { DebugLinkedItem, DebugStepDetail, DebugTraceEvent } from '@/api/agent'
import { copyToClipboard } from '@/utils/clipboard'
import { presentAgentError } from './agentErrorPresentation'
import { executionStepDuration, executionStepTitle } from './agentExecutionSteps'

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="border-b border-slate-200/70 py-2.5 last:border-0 dark:border-slate-800"><dt className="text-[11px] font-medium text-slate-500 dark:text-slate-400">{label}</dt><dd className="mt-1 whitespace-pre-wrap break-words text-sm leading-6 text-slate-900 dark:text-slate-100">{children}</dd></div>
}

function Rows({ values }: { values: Array<[string, React.ReactNode | null | undefined]> }) {
  const rows = values.filter(([, value]) => value !== null && value !== undefined && value !== '')
  return rows.length ? <dl className="rounded-lg border border-slate-200/80 bg-slate-50/70 px-3 dark:border-slate-800 dark:bg-slate-900/50">{rows.map(([label, value]) => <Field key={label} label={label}>{value}</Field>)}</dl> : null
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return children ? <section className="mt-5"><h3 className="text-xs font-bold tracking-[.06em] text-slate-500 uppercase dark:text-slate-400">{title}</h3><div className="mt-2">{children}</div></section> : null
}

const yn = (value: boolean | null | undefined) => value == null ? null : value ? '是' : '否'
const ruleStatus = (value: string | undefined) => value === 'PASS' ? 'PASS' : value === 'FAIL' ? 'FAIL' : 'NOT_APPLICABLE'
const displayItemStatus = (value: string) => value === 'cataloged' ? '商品管理中（本地目录）' : value

function LinkedItemCard({ item }: { item?: DebugLinkedItem | null }) {
  if (!item) return null
  return <div className="grid grid-cols-[56px_minmax(0,1fr)] gap-3 rounded-lg border border-emerald-200 bg-emerald-50/60 p-3 dark:border-emerald-900 dark:bg-emerald-950/20">
    {item.image_url ? <img src={item.image_url} alt="" className="h-14 w-14 rounded-md object-cover"/> : <div className="flex h-14 w-14 items-center justify-center rounded-md bg-white text-[10px] font-bold text-slate-400 dark:bg-slate-900">ITEM</div>}
    <div className="min-w-0"><p className="truncate text-sm font-semibold text-slate-950 dark:text-white">{item.title}</p><p className="mt-1 text-xs text-slate-600 dark:text-slate-300">Item ID · {item.item_id}</p><p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{[displayItemStatus(item.status), item.category, item.linked_product_id ? `Product ${item.linked_product_id}` : null].filter(Boolean).join(' · ')}</p><a href={item.detail_path} className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-300">商品管理详情<ExternalLink size={12}/></a></div>
  </div>
}

function RequestDetail({ detail }: { detail: DebugStepDetail }) {
  return <>{detail.linked_item ? <Section title="咨询商品"><LinkedItemCard item={detail.linked_item}/></Section> : null}<Section title="咨询内容"><Rows values={[["用户问题", detail.user_message], ["字符数", detail.user_message?.length], ["接收时间", detail.received_at ? new Date(detail.received_at).toLocaleString() : null], ["Session", detail.session_id], ["Run", detail.run_id != null ? `#${detail.run_id}` : null], ["Request ID", detail.request_id], ["Correlation ID", detail.correlation_id]]}/></Section></>
}

function EnvironmentDetail({ detail }: { detail: DebugStepDetail }) {
  const history = detail.history_messages || []
  return <>
    <Section title="用户和运行范围"><Rows values={[["Owner scope", detail.owner_isolation], ["Debug 模式", yn(detail.debug_mode)], ["允许运行", '是（管理员手动触发）'], ["关联真实买家", '否'], ["允许发送", '否']]}/></Section>
    {detail.linked_item || detail.grounded_product_ids?.length ? <Section title="关联商品"><LinkedItemCard item={detail.linked_item}/><Rows values={[["库存 Product ID", detail.linked_item?.linked_product_id], ["Grounded Product IDs", detail.grounded_product_ids?.join(', ')]]}/></Section> : null}
    <Section title="模型配置"><Rows values={[["Provider", detail.provider], ["Model", detail.model], ["Credential 健康", detail.credential_health || (detail.credential_version != null ? 'healthy' : null)], ["Timeout", detail.timeout_seconds != null ? `${detail.timeout_seconds}s` : null], ["Max tool rounds", detail.max_tool_rounds], ["Token budget", detail.token_budget]]}/></Section>
    <Section title="业务规则"><Rows values={[["Business Prompt snapshot", detail.business_prompt], ["Platform safety prompt", detail.system_prompt_hash ? `[平台安全规则已隐藏] · ${detail.platform_prompt_version || 'versioned'} · ${detail.system_prompt_hash}` : null], ["Settings version", detail.settings_version], ["Prompt version", detail.prompt_version]]}/></Section>
    <Section title="数据能力"><Rows values={[["Product Source", detail.source_id != null ? `#${detail.source_id} · v${detail.source_version}` : null], ["Source hash", detail.source_hash], ["授权工具", detail.tool_names?.join('\n')], ["Pricing", detail.pricing_status]]}/></Section>
    {history.length ? <Section title="会话上下文"><div className="space-y-2">{history.map((message, index) => <div key={`${message.role}-${index}`} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-800"><p className="text-[10px] font-bold tracking-wider text-slate-500 uppercase">{message.role}{message.created_at ? ` · ${message.created_at}` : ''}</p><p className="mt-1 whitespace-pre-wrap text-sm leading-6">{message.content}</p></div>)}</div><Rows values={[["Role counts", detail.role_counts ? Object.entries(detail.role_counts).map(([role, count]) => `${role} ${count}`).join(' · ') : null], ["是否截断", yn(detail.truncated)], ["截断原因", detail.truncation_reason], ["Context hash", detail.context_hash]]}/></Section> : <Section title="会话上下文"><Rows values={[["纳入消息", detail.message_window_count === 0 ? '本轮无历史消息' : null], ["Context hash", detail.context_hash]]}/></Section>}
    <Section title="意图"><Rows values={[["商品咨询意图", detail.intent_details?.product_intent === true ? '是' : detail.intent_details?.product_intent === false ? '否' : null], ["计划动作", detail.intent_details?.requested_capability || detail.intent_details?.next_action], ["模糊型号", yn(detail.intent_details?.ambiguous_model as boolean | undefined)], ["价格意图", yn(detail.price_intent)], ["Quote 必需", yn(detail.quote_requested)]]}/></Section>
  </>
}

function ProviderDetail({ detail, phase }: { detail: DebugStepDetail; phase?: string | null }) {
  const isCorrection = phase === 'output_correction'
  const hasInput = Boolean(detail.provider || detail.model || detail.user_message || detail.linked_item || detail.business_prompt || detail.system_prompt_hash || detail.tool_names?.length || detail.tool_schema_summary || detail.tool_choice || detail.temperature != null || detail.max_tokens != null || detail.timeout_seconds != null || detail.safe_history?.length)
  const hasOutput = Boolean(detail.decision_type || detail.assistant_content || detail.tool_calls?.length || detail.finish_reason)
  const hasCorrection = Boolean(detail.correction_reason || detail.correction_instruction || detail.previous_candidate || detail.corrected_candidate)
  return <>
    {hasInput ? <Section title="模型输入"><Rows values={[["Provider / Model", [detail.provider, detail.model].filter(Boolean).join(' · ')], ["用户问题", detail.user_message], ["关联商品", detail.linked_item?.title], ["Business Prompt", detail.business_prompt], ["Platform Prompt", detail.system_prompt_hash ? `[平台安全规则已隐藏] · ${detail.system_prompt_hash}` : null], ["工具", detail.tool_names?.join(', ')], ["Tool schema", detail.tool_schema_summary], ["Tool choice", detail.tool_choice], ["Temperature", detail.temperature], ["Max tokens", detail.max_tokens], ["Timeout", detail.timeout_seconds != null ? `${detail.timeout_seconds}s` : null]]}/>{detail.safe_history?.length ? <div className="mt-2 space-y-2">{detail.safe_history.map((message, index) => <div key={`${message.role}-${index}`} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-800"><span className="text-[10px] font-bold uppercase text-slate-500">{message.role}</span><p className="mt-1 whitespace-pre-wrap text-sm leading-6">{message.content}</p></div>)}</div> : null}</Section> : null}
    {isCorrection && hasCorrection ? <Section title="修正依据"><Rows values={[["上一次失败规则", detail.correction_reason], ["公开修正要求", detail.correction_instruction], ["修正前回答", detail.previous_candidate], ["修正后回答", detail.corrected_candidate]]}/></Section> : null}
    {hasOutput ? <Section title="模型输出"><Rows values={[["Decision type", detail.decision_type], ["Assistant content", detail.assistant_content], ["Tool calls", detail.tool_calls?.map(call => `${call.name}\n${JSON.stringify(call.arguments, null, 2)}`).join('\n\n')], ["Finish reason", detail.finish_reason]]}/>{!detail.assistant_content && detail.tool_calls?.length ? <p className="rounded-lg bg-slate-100 px-3 py-2 text-sm dark:bg-slate-900">模型未生成回复正文，决定调用 {detail.tool_calls[0].name}。</p> : null}</Section> : null}
  </>
}

function ToolDetail({ detail }: { detail: DebugStepDetail }) {
  const hasInput = Boolean(detail.arguments && Object.keys(detail.arguments).length)
  const hasOutput = detail.result_count != null || Boolean(detail.grounded_product_ids?.length || detail.products?.length || detail.source_version != null || detail.latency_ms != null)
  return <><Section title="工具"><Rows values={[["稳定工具名", detail.tool_name], ["调用原因", detail.why], ["Attempt", detail.attempt], ["Timeout", detail.timeout_seconds != null ? `${detail.timeout_seconds}s` : null], ["Product Source", detail.source_id != null ? `#${detail.source_id} · v${detail.source_version}` : null]]}/></Section>{hasInput ? <Section title="输入"><Rows values={[["实际安全参数", JSON.stringify(detail.arguments, null, 2)]]}/></Section> : null}{hasOutput ? <Section title="输出"><Rows values={[["结果数", detail.result_count], ["Grounded Product IDs", detail.grounded_product_ids?.join(', ')], ["是否截断", yn(detail.truncated)], ["Source version", detail.source_version], ["Latency", detail.latency_ms != null ? `${detail.latency_ms}ms` : null]]}/>{detail.products?.length ? <div className="mt-2 space-y-2">{detail.products.map(item => <div key={item.product_id} className="rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800"><p className="font-semibold">{item.title}</p><p className="mt-1 text-xs leading-5 text-slate-600 dark:text-slate-300">{[item.product_id, item.brand, item.model_or_sku, item.sku, item.category_path, item.availability_state].filter(Boolean).join(' · ')}</p>{item.specification ? <p className="mt-2 text-xs">{item.specification}</p> : null}</div>)}</div> : null}</Section> : null}</>
}

function ValidationDetail({ detail }: { detail: DebugStepDetail }) {
  const checks = detail.validation_checks || detail.validation_rules || []
  const hasCandidate = Boolean(detail.candidate_answer || detail.validation_code || detail.failure_fragment || detail.failure_evidence || detail.allow_correction != null)
  return <>{hasCandidate ? <Section title="候选回复"><Rows values={[["实际候选", detail.candidate_answer], ["校验错误码", detail.validation_code], ["失败证据", detail.failure_fragment], ["检查对象", detail.failure_evidence], ["允许修正", yn(detail.allow_correction)]]}/></Section> : null}{checks.length ? <Section title="逐条规则"><div className="space-y-2">{checks.map((rule, index) => <div key={`${rule.name}-${index}`} className={`rounded-lg border p-3 text-sm ${rule.status === 'FAIL' ? 'border-rose-300 bg-rose-50 dark:border-rose-900 dark:bg-rose-950/25' : 'border-slate-200 dark:border-slate-800'}`}><div className="flex items-center justify-between gap-3"><span className="font-semibold">{rule.name}</span><span className={`text-[10px] font-bold ${rule.status === 'FAIL' ? 'text-rose-700 dark:text-rose-300' : 'text-slate-500'}`}>{ruleStatus(rule.status)}</span></div><Rows values={[["检查对象", 'check_object' in rule ? rule.check_object : null], ["Grounded evidence", 'grounded_evidence' in rule ? rule.grounded_evidence?.join(', ') : null], ["失败片段", 'failure_fragment' in rule ? rule.failure_fragment : null], ["错误码", rule.error_code], ["允许修正", 'allow_correction' in rule ? yn(rule.allow_correction) : null]]}/></div>)}</div></Section> : null}</>
}

function FinalDetail({ detail }: { detail: DebugStepDetail }) { return <Section title="输出"><Rows values={[["最终用户可见回答", detail.assistant_content], ["校验状态", detail.validation], ["进入 Draft", detail.debug_mode ? '否（Debug 模式）' : null]]}/></Section> }

export function AgentExecutionStepDrawer({ step, onClose }: { step: DebugTraceEvent | null; onClose: () => void }) {
  const closeRef = useRef<HTMLButtonElement>(null)
  const [copied, setCopied] = useState(false)
  useEffect(() => { if (!step) return; closeRef.current?.focus(); const onKeyDown = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose() }; window.addEventListener('keydown', onKeyDown); return () => window.removeEventListener('keydown', onKeyDown) }, [onClose, step])
  if (!step) return null
  const detail = step.detail || {}
  const error = presentAgentError(step.error_code, detail.error || step.error)
  const eventType = detail.event_type
  const copy = async () => { if (!detail.correlation_id) return; setCopied(await copyToClipboard(detail.correlation_id)); window.setTimeout(() => setCopied(false), 1500) }
  const detailView = eventType === 'request_received' ? <RequestDetail detail={detail}/> : eventType === 'environment_loaded' ? <EnvironmentDetail detail={detail}/> : step.kind === 'provider_call' ? <ProviderDetail detail={detail} phase={step.phase}/> : step.kind === 'tool_call' ? <ToolDetail detail={detail}/> : step.kind === 'output_validation' ? <ValidationDetail detail={detail}/> : <FinalDetail detail={detail}/>
  const state = step.status === 'success' ? '成功' : step.status === 'running' ? '运行中' : '失败'
  return <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label={`${executionStepTitle(step)}详情`}><button type="button" className="absolute inset-0 cursor-default bg-slate-950/35" onClick={onClose} aria-label="关闭步骤详情遮罩"/><aside className="relative flex h-full w-full max-w-[720px] flex-col bg-white shadow-2xl dark:bg-slate-950 sm:w-[620px] xl:w-[700px]"><header className="flex items-start justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800"><div className="min-w-0"><p className="text-[11px] font-bold tracking-[.1em] text-slate-500 uppercase">Step {step.display_order || step.sequence}</p><h2 className="mt-1 truncate text-lg font-semibold text-slate-950 dark:text-white">{executionStepTitle(step)}</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">{[state, step.started_at ? new Date(step.started_at).toLocaleString() : null, executionStepDuration(step), Number(detail.attempt || 1) > 1 ? `Attempt ${detail.attempt}` : null].filter(Boolean).join(' · ')}</p>{detail.correlation_id ? <button type="button" className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => void copy()}>{copied ? <Check size={13}/> : <Copy size={13}/>}{copied ? '已复制' : detail.correlation_id}</button> : null}</div><button ref={closeRef} type="button" className="rounded-md p-2 text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800" onClick={onClose} aria-label="关闭步骤详情"><X size={20}/></button></header><div className="min-h-0 flex-1 overflow-y-auto p-5"><Section title="为什么存在这个步骤"><p className="rounded-lg border-l-4 border-emerald-500 bg-emerald-50 px-4 py-3 text-sm leading-6 text-emerald-950 dark:bg-emerald-950/20 dark:text-emerald-100">{detail.why || '记录该串行操作的安全输入、处理结果和耗时。'}</p></Section><Section title="数据流"><Rows values={[["输入", detail.data_flow?.input], ["处理", detail.data_flow?.process], ["输出", detail.data_flow?.output || step.summary]]}/></Section>{detailView}<Section title="关键指标"><Rows values={[["耗时", executionStepDuration(step)], ["Prompt tokens", detail.prompt_tokens], ["Completion tokens", detail.completion_tokens], ["Total tokens", detail.total_tokens], ["结果数", detail.result_count]]}/></Section>{error ? <Section title="失败与处置"><Rows values={[["错误码", detail.validation_code || error.code], ["说明", error.safe_detail], ["失败片段", detail.failure_fragment], ["可修正", yn(detail.allow_correction)], ["处置建议", error.action]]}/></Section> : null}<details className="mt-6 border-t border-slate-200 pt-4 dark:border-slate-800"><summary className="cursor-pointer text-sm font-semibold text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-200">技术信息</summary><Rows values={[["Span ID", detail.span_id], ["Parent span", detail.parent_span_id], ["Operation", detail.operation_kind], ["Operation index", detail.operation_index], ["Event sequence", detail.event_sequence_start != null ? `${detail.event_sequence_start}–${detail.event_sequence_end}` : null], ["Event type", eventType], ["Prompt / Config hash", detail.system_prompt_hash]]}/></details></div></aside></div>
}

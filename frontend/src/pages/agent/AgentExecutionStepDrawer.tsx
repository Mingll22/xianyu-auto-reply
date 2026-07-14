import { useEffect, useRef, useState } from 'react'
import { Check, Copy, X } from 'lucide-react'
import type { DebugTraceEvent } from '@/api/agent'
import { copyToClipboard } from '@/utils/clipboard'
import { presentAgentError } from './agentErrorPresentation'
import { executionStepDuration, executionStepTitle } from './agentExecutionSteps'

const value = (input: string | number | boolean | null | undefined) => input == null || input === '' ? '未记录' : typeof input === 'boolean' ? (input ? '是' : '否') : String(input)
function Field({ label, children }: { label: string; children: React.ReactNode }) { return <div className="border-b border-slate-100 py-2.5 last:border-0 dark:border-slate-800"><dt className="text-xs text-slate-500 dark:text-slate-400">{label}</dt><dd className="mt-1 break-words text-sm text-slate-900 dark:text-slate-100">{children}</dd></div> }
function ErrorBlock({ step }: { step: DebugTraceEvent }) { const error = presentAgentError(step.error_code, step.detail?.error || step.error); return !error ? null : <section className="mt-5 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950 dark:border-amber-900/70 dark:bg-amber-950/25 dark:text-amber-100"><p className="font-semibold">{error.message}{error.retryable ? ' · 可重试' : ''}</p><p className="mt-2 leading-6">{error.safe_detail}</p><p className="mt-2 leading-6">建议：{error.action}</p><p className="mt-2 text-xs opacity-75">错误代码：{error.code}</p></section> }
function SafeErrorDetail({ step }: { step: DebugTraceEvent }) { const detail = step.detail || {}; const error = presentAgentError(step.error_code, detail.error || step.error); return <section className="mt-5"><h3 className="text-sm font-semibold text-slate-900 dark:text-white">安全错误与处置</h3><dl className="mt-2 rounded-xl bg-slate-50 px-3 dark:bg-slate-900/60"><Field label="安全错误码">{value(error?.code)}</Field><Field label="中文错误说明">{value(error?.message)}</Field><Field label="失败阶段">{value(step.phase || error?.stage)}</Field><Field label="Attempt">{value(detail.attempt)}</Field><Field label="是否可重试">{value(error?.retryable ?? detail.retryable ?? step.retryable ?? false)}</Field><Field label="操作建议">{value(error?.action ?? detail.action)}</Field><Field label="Correlation ID">{value(detail.correlation_id)}</Field></dl></section> }
function ProviderDetail({ step }: { step: DebugTraceEvent }) { const detail = step.detail || {}; return <dl><Field label="phase">{value(detail.phase || step.phase)}</Field><Field label="Provider">{value(detail.provider)}</Field><Field label="模型">{value(detail.model)}</Field><Field label="request_type">{value(detail.request_type)}</Field><Field label="run_source">{value(detail.run_source)}</Field><Field label="耗时">{value(detail.latency_ms ?? step.duration_ms)}</Field><Field label="Prompt tokens">{value(detail.prompt_tokens)}</Field><Field label="Completion tokens">{value(detail.completion_tokens)}</Field><Field label="Total tokens">{value(detail.total_tokens)}</Field><Field label="finish reason">{value(detail.finish_reason)}</Field><Field label="工具调用数">{value(detail.tool_call_count)}</Field><Field label="重试序号">{value(detail.retry_index ?? detail.attempt)}</Field><Field label="settings version">{value(detail.settings_version)}</Field><Field label="credential version">{value(detail.credential_version)}</Field><Field label="effective prompt hash">{value(detail.effective_prompt_hash)}</Field><Field label="resolved config hash">{value(detail.resolved_config_hash)}</Field></dl> }
function ToolDetail({ step }: { step: DebugTraceEvent }) { const detail = step.detail || {}; return <><dl><Field label="工具名">{value(detail.tool_name)}</Field><Field label="状态">{value(detail.status || step.status)}</Field><Field label="耗时">{value(detail.latency_ms ?? step.duration_ms)}</Field><Field label="重试次数">{value(detail.retry_count)}</Field><Field label="结果数量">{value(detail.result_count)}</Field><Field label="已验证商品 ID">{detail.grounded_product_ids?.join(', ') || '未记录'}</Field></dl><section className="mt-5"><h3 className="text-sm font-semibold text-slate-900 dark:text-white">安全参数摘要</h3>{Object.keys(detail.arguments || {}).length ? <dl className="mt-2 rounded-xl bg-slate-50 px-3 dark:bg-slate-900/60">{Object.entries(detail.arguments || {}).map(([key, entry]) => <Field key={key} label={key}>{value(entry)}</Field>)}</dl> : <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">未记录安全参数摘要。</p>}</section><section className="mt-5"><h3 className="text-sm font-semibold text-slate-900 dark:text-white">安全商品摘要</h3>{detail.products?.length ? <div className="mt-2 space-y-2">{detail.products.map(product => <div className="rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700" key={product.product_id}><p className="font-medium">{product.title}</p><p className="mt-1 text-xs text-slate-600 dark:text-slate-300">{product.product_id} · {product.brand || '未记录'} · {product.model_or_sku || '未记录'} · {product.category_path || '未记录'}</p><p className="mt-1 text-xs text-slate-600 dark:text-slate-300">{product.availability_state === 'recorded' ? '系统有记录，需人工确认' : '可用性未知'} · {product.image_available ? '有图片记录' : '无图片记录'}</p></div>)}</div> : <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">未记录安全商品摘要。</p>}</section></> }
function ContextDetail({ step }: { step: DebugTraceEvent }) { const detail = step.detail || {}; return <dl><Field label="当前会话消息数量">{value(detail.history_message_count ?? detail.message_window_count)}</Field><Field label="历史 Run 数量">{value(detail.historical_run_count)}</Field><Field label="grounded evidence 数量">{value(detail.grounded_evidence_count)}</Field><Field label="可信商品 ID 数量">{value(detail.trusted_product_id_count)}</Field><Field label="是否截断">{value(detail.truncated)}</Field><Field label="截断原因">{value(detail.truncation_reason)}</Field><Field label="token 预算摘要">{value(detail.token_budget_summary ?? detail.token_budget)}</Field><Field label="配置版本">{value(detail.settings_version)}</Field><Field label="凭据版本">{value(detail.credential_version)}</Field><Field label="授权工具数">{value(detail.allowed_tool_count)}</Field><Field label="商品源 ID / 版本">{detail.source_id == null ? '未记录' : `${detail.source_id} / ${value(detail.source_version)}`}</Field><Field label="商品源配置 hash">{value(detail.source_hash)}</Field></dl> }
function ValidationDetail({ step }: { step: DebugTraceEvent }) { const detail = step.detail || {}; return <dl><Field label="校验状态">{value(detail.status || step.status)}</Field><Field label="校验规则代码">{value(detail.validation_code)}</Field><Field label="纯文本校验">{value(detail.plain_text_check)}</Field><Field label="Markdown 校验">{value(detail.markdown_check)}</Field><Field label="商品数量限制">{value(detail.product_limit_check)}</Field><Field label="价格措辞校验">{value(detail.price_wording_check)}</Field><Field label="库存承诺校验">{value(detail.inventory_commitment_check)}</Field><Field label="内部字段泄漏校验">{value(detail.internal_field_leak_check)}</Field><Field label="触发 correction">{value(detail.correction_triggered)}</Field><Field label="correction 次数">{value(detail.correction_count)}</Field><Field label="建议">{value(detail.action)}</Field></dl> }

export function AgentExecutionStepDrawer({ step, onClose }: { step: DebugTraceEvent | null; onClose: () => void }) {
  const closeRef = useRef<HTMLButtonElement>(null)
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!step) return
    closeRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose, step])
  if (!step) return null
  const kind = step.kind || step.type
  const hasSafeErrorDetail = kind === 'provider_call' || kind === 'tool_call' || kind === 'output_validation'
  const error = presentAgentError(step.error_code, step.detail?.error || step.error)
  const correlationId = step.detail?.correlation_id
  const copyCorrelation = async () => {
    if (!correlationId) return
    setCopied(await copyToClipboard(correlationId))
    window.setTimeout(() => setCopied(false), 1500)
  }
  return <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label={`${executionStepTitle(step)}详情`}>
    <button type="button" className="absolute inset-0 cursor-default bg-slate-950/35" onClick={onClose} aria-label="关闭步骤详情遮罩"/>
    <aside className="relative flex h-full w-full max-w-[680px] flex-col bg-white shadow-2xl dark:bg-slate-950 sm:w-[560px] xl:w-[640px]">
      <header className="flex items-start justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
        <div className="min-w-0"><p className="text-[11px] font-semibold tracking-[.1em] text-slate-500 uppercase dark:text-slate-400">执行事件 #{step.sequence}</p><h2 className="mt-1 truncate text-lg font-semibold text-slate-950 dark:text-white">{executionStepTitle(step)}</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">{step.status === 'success' ? '已完成' : step.status === 'running' ? '进行中' : '失败'} · {executionStepDuration(step)}</p></div>
        <button ref={closeRef} type="button" className="rounded-[7px] p-2 text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-300 dark:hover:bg-slate-800" onClick={onClose} aria-label="关闭步骤详情"><X size={20}/></button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        <section aria-label="事件结论" className={`border-l-4 px-4 py-3 ${step.status === 'failed' ? 'border-rose-500 bg-rose-50 dark:bg-rose-950/20' : step.status === 'running' ? 'border-sky-500 bg-sky-50 dark:bg-sky-950/20' : 'border-emerald-500 bg-emerald-50 dark:bg-emerald-950/20'}`}>
          <p className="text-sm font-semibold">{error?.message || step.summary}</p>
          <p className="mt-1 text-sm leading-6 text-slate-700 dark:text-slate-200">{error?.safe_detail || step.summary}</p>
          <dl className="mt-3 grid grid-cols-2 gap-x-4 text-sm">
            <Field label="阶段">{value(step.phase || error?.stage)}</Field><Field label="尝试">{value(step.detail?.attempt)}</Field>
            <Field label="是否可重试">{error?.retryable ?? step.retryable ? '是' : '否'}</Field><Field label="错误码"><span className="font-mono text-xs">{value(error?.code)}</span></Field>
          </dl>
          {error?.action && <p className="mt-3 text-sm"><span className="font-semibold">处理建议：</span>{error.action}</p>}
          {correlationId && <div className="mt-3 flex items-center gap-2"><code className="text-xs">{correlationId}</code><button type="button" className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-emerald-300" onClick={() => void copyCorrelation()} aria-label="复制 correlation ID">{copied ? <Check size={13}/> : <Copy size={13}/>} {copied ? '已复制' : '复制'}</button></div>}
        </section>
        {step.phase_inferred && <p className="mt-4 border-l-2 border-sky-400 pl-3 text-sm text-sky-900 dark:text-sky-100">阶段由历史事件顺序安全推断，未回写数据库。</p>}
        <section className="mt-5"><h3 className="text-sm font-semibold text-slate-900 dark:text-white">安全执行详情</h3><div className="mt-2">{kind === 'provider_call' && <ProviderDetail step={step}/>} {kind === 'tool_call' && <ToolDetail step={step}/>} {kind === 'context_build' && <ContextDetail step={step}/>} {kind === 'output_validation' && <ValidationDetail step={step}/>} {kind === 'run_result' && <dl><Field label="运行状态">{value(step.detail?.status || step.status)}</Field><Field label="运行来源">{value(step.detail?.run_source)}</Field></dl>}</div></section>
        {hasSafeErrorDetail
          ? <SafeErrorDetail step={step}/>
          : <ErrorBlock step={step}/>
        }
        <details className="mt-5 border-t border-slate-200 pt-4 dark:border-slate-800"><summary className="cursor-pointer text-sm font-semibold text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 dark:text-slate-200">查看后端安全投影 JSON</summary><div className="mt-3 flex justify-end"><button type="button" className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 dark:text-emerald-300" onClick={() => void copyToClipboard(JSON.stringify(step.detail || {}, null, 2))}><Copy size={13}/>复制安全 JSON</button></div><pre className="mt-2 max-h-80 overflow-auto rounded-[7px] bg-slate-950 p-3 text-xs leading-5 text-slate-100">{JSON.stringify(step.detail || {}, null, 2)}</pre></details>
      </div>
    </aside>
  </div>
}

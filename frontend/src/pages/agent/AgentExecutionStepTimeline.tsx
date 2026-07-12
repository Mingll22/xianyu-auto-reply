import type { DebugTraceEvent } from '@/api/agent'
import { presentAgentError } from './agentErrorPresentation'
import { executionStepDuration, executionStepTitle } from './agentExecutionSteps'

export function AgentExecutionStepTimeline({ steps, onSelect }: { steps: DebugTraceEvent[]; onSelect: (step: DebugTraceEvent) => void }) {
  if (!steps.length) return <p className="mt-12 text-center text-sm text-slate-600 dark:text-slate-300">当前 Run 没有可用的执行步骤。</p>
  return <ol className="relative mt-5 border-l border-slate-200 dark:border-slate-700">{steps.map(step => {
    const error = presentAgentError(step.error_code, step.detail?.error || step.error)
    return <li className="relative mb-4 ml-5" key={step.id || step.sequence}><span className={`absolute -left-[25px] top-3 h-3 w-3 rounded-full ${step.status === 'success' ? 'bg-emerald-500' : 'bg-amber-500'}`}/><button type="button" className="w-full rounded-xl border border-slate-200 p-3 text-left transition hover:border-emerald-400 hover:bg-emerald-50/40 dark:border-slate-700 dark:hover:bg-emerald-950/20" onClick={() => onSelect(step)}><div className="flex justify-between gap-2"><p className="text-sm font-semibold text-slate-900 dark:text-white">{executionStepTitle(step)}</p><span className="text-xs text-slate-600 dark:text-slate-300">{executionStepDuration(step)}</span></div><p className="mt-1 text-xs leading-5 text-slate-700 dark:text-slate-200">{step.summary}</p><div className="mt-2 flex flex-wrap gap-1.5 text-[11px] text-slate-600 dark:text-slate-300"><span className="rounded bg-slate-100 px-1.5 py-0.5 dark:bg-slate-800">{step.status === 'success' ? '成功' : '失败'}</span>{step.phase_inferred && <span className="rounded bg-sky-100 px-1.5 py-0.5 text-sky-800 dark:bg-sky-950/50 dark:text-sky-200">历史推断</span>}{step.detail?.total_tokens != null && <span>Token {step.detail.total_tokens}</span>}{step.detail?.tool_call_count != null && <span>Tool {step.detail.tool_call_count}</span>}{step.retryable && <span>可重试</span>}</div>{error && <p className="mt-2 text-xs font-medium text-amber-800 dark:text-amber-200">{error.message} · 错误代码：{error.code}</p>}</button></li>
  })}</ol>
}

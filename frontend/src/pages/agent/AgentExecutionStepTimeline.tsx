import { memo, useMemo } from 'react'
import { CheckCircle2, Circle, Loader2, XCircle } from 'lucide-react'
import type { DebugTraceEvent } from '@/api/agent'
import { presentAgentError } from './agentErrorPresentation'
import { executionStepDuration, executionStepTitle } from './agentExecutionSteps'
import { groupExecutionSteps, type TraceGroup } from './agentExecutionTimeline'

const GROUP_LABELS: Record<TraceGroup, string> = {
  request: '请求与上下文',
  decision: '模型决策',
  tools: '工具执行',
  final: '最终生成与校验',
  failure: '失败根因',
}

const GROUP_ORDER: TraceGroup[] = ['request', 'decision', 'tools', 'final', 'failure']

function StatusIcon({ status }: { status: DebugTraceEvent['status'] }) {
  if (status === 'success') return <CheckCircle2 aria-hidden="true" className="text-emerald-600 dark:text-emerald-400" size={16}/>
  if (status === 'running') return <Loader2 aria-hidden="true" className="animate-spin text-sky-600 dark:text-sky-400" size={16}/>
  if (status === 'failed') return <XCircle aria-hidden="true" className="text-rose-600 dark:text-rose-400" size={16}/>
  return <Circle aria-hidden="true" className="text-slate-400" size={16}/>
}

function ExecutionStepItem({ step, rootFailure, onSelect }: { step: DebugTraceEvent; rootFailure: boolean; onSelect: (step: DebugTraceEvent) => void }) {
  const error = presentAgentError(step.error_code, step.detail?.error || step.error)
  const statusLabel = step.status === 'success' ? '已完成' : step.status === 'running' ? '进行中' : '失败'
  return <li>
    <button
      type="button"
      className={`grid w-full grid-cols-[20px_minmax(0,1fr)_auto] gap-2 border-l-2 px-4 py-3 text-left transition-colors hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500 dark:hover:bg-slate-800/60 ${rootFailure ? 'border-l-rose-500 bg-rose-50/70 dark:bg-rose-950/20' : 'border-l-transparent'}`}
      onClick={() => onSelect(step)}
    >
      <StatusIcon status={step.status}/>
      <span className="min-w-0">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="truncate text-[13px] font-semibold text-slate-900 dark:text-slate-100">{executionStepTitle(step)}</span>
          {rootFailure && <span className="text-[11px] font-semibold text-rose-700 dark:text-rose-300">根因</span>}
          <span className="text-[11px] text-slate-500 dark:text-slate-400">#{step.sequence}</span>
        </span>
        <span className="mt-0.5 line-clamp-2 block text-xs leading-5 text-slate-600 dark:text-slate-300">{error?.message || step.summary}</span>
        <span className="mt-1 flex flex-wrap gap-x-3 text-[11px] text-slate-500 dark:text-slate-400">
          <span>{statusLabel}</span>
          {step.detail?.attempt != null && <span>第 {step.detail.attempt} 次尝试</span>}
          {step.detail?.tool_name && <span className="font-mono">{step.detail.tool_name}</span>}
          {error?.code && <span className="font-mono">{error.code}</span>}
          {step.retryable && <span>可重新运行</span>}
        </span>
      </span>
      <span className="whitespace-nowrap text-[11px] tabular-nums text-slate-500 dark:text-slate-400">{executionStepDuration(step)}</span>
    </button>
  </li>
}

const MemoExecutionStepItem = memo(ExecutionStepItem)

export function AgentExecutionStepTimeline({ steps, onSelect }: { steps: DebugTraceEvent[]; onSelect: (step: DebugTraceEvent) => void }) {
  const grouped = useMemo(() => groupExecutionSteps(steps), [steps])
  if (!steps.length) return <p className="px-4 py-10 text-center text-sm text-slate-500 dark:text-slate-400">当前筛选没有执行步骤。</p>
  const rootFailureSequence = grouped.get('failure')?.find(step => step.kind !== 'run_result')?.sequence

  return <div className="divide-y divide-slate-200/80 dark:divide-slate-800">
    {GROUP_ORDER.map(group => {
      const items = grouped.get(group) || []
      if (!items.length) return null
      return <section key={group} aria-labelledby={`trace-group-${group}`}>
        <h3 id={`trace-group-${group}`} className="sticky top-0 z-[1] border-b border-slate-200/70 bg-slate-50/95 px-4 py-2 text-[11px] font-semibold tracking-[.08em] text-slate-500 uppercase backdrop-blur dark:border-slate-800 dark:bg-slate-900/95 dark:text-slate-400">{GROUP_LABELS[group]} · {items.length}</h3>
        <ol>{items.map(step => <MemoExecutionStepItem key={step.id || step.sequence} step={step} rootFailure={step.sequence === rootFailureSequence} onSelect={onSelect}/>)}</ol>
      </section>
    })}
  </div>
}

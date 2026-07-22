import { memo, useMemo } from 'react'
import {
  BrainCircuit,
  CheckCircle2,
  Layers3,
  MessageCircleMore,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  Wrench,
  type LucideIcon,
} from 'lucide-react'
import type { DebugTraceEvent } from '@/api/agent'
import { presentAgentError } from './agentErrorPresentation'
import { executionStepDuration, executionStepTitle } from './agentExecutionSteps'
import { groupExecutionSteps, type TraceGroup } from './agentExecutionTimeline'

const GROUP_LABELS: Record<TraceGroup, string> = {
  request: '请求与运行环境',
  execution: '模型决策与工具执行',
  final: '最终回复',
}

const GROUP_ORDER: TraceGroup[] = ['request', 'execution', 'final']

type StepVisual = { Icon: LucideIcon; tone: string; key: string }

export function executionStepVisual(step: DebugTraceEvent): StepVisual {
  const eventType = String(step.detail?.event_type || '')
  const operationKind = String(step.detail?.operation_kind || '')
  const title = executionStepTitle(step)
  if (step.kind === 'provider_call' || eventType.startsWith('provider_')) {
    return { Icon: BrainCircuit, tone: 'text-violet-600 dark:text-violet-300', key: 'model' }
  }
  if (step.kind === 'tool_validation' || eventType.startsWith('tool_argument_validation')) {
    return { Icon: ShieldAlert, tone: 'text-amber-600 dark:text-amber-300', key: 'tool-validation' }
  }
  if (step.kind === 'tool_call' || eventType.startsWith('tool_')) {
    return { Icon: Wrench, tone: 'text-teal-600 dark:text-teal-300', key: 'tool' }
  }
  if (operationKind === 'environment_load' || title === '运行环境加载') {
    return { Icon: Settings2, tone: 'text-sky-600 dark:text-sky-300', key: 'environment' }
  }
  if (step.kind === 'output_validation' || eventType.startsWith('output_validation')) {
    return { Icon: ShieldCheck, tone: 'text-orange-600 dark:text-orange-300', key: 'validation' }
  }
  if (eventType === 'final_answer_ready' || title === '最终回答就绪') {
    return { Icon: CheckCircle2, tone: 'text-emerald-600 dark:text-emerald-300', key: 'final' }
  }
  if (eventType === 'request_received' || title === '收到咨询请求') {
    return { Icon: MessageCircleMore, tone: 'text-rose-600 dark:text-rose-300', key: 'request' }
  }
  return { Icon: Layers3, tone: 'text-cyan-600 dark:text-cyan-300', key: 'context' }
}

function ExecutionStepItem({ step, onSelect }: { step: DebugTraceEvent; onSelect: (step: DebugTraceEvent) => void }) {
  const error = presentAgentError(step.error_code, step.detail?.error || step.error)
  const visual = executionStepVisual(step)
  const StepIcon = visual.Icon
  const stepTone = step.status === 'failed'
    ? 'border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-900 dark:bg-rose-950/30 dark:text-rose-300'
    : step.status === 'success'
      ? 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/30 dark:text-emerald-300'
      : step.status === 'partial'
        ? 'border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-300'
        : 'border-slate-300 bg-slate-100 text-slate-600 motion-safe:animate-pulse dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300'
  const errorCode = step.status === 'failed' ? error?.code : null
  return <li>
    <button
      type="button"
      className={`grid w-full grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-3 border-l-2 px-4 py-3 text-left transition-colors hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500 dark:hover:bg-slate-800/60 ${step.status === 'failed' ? 'border-l-rose-500 bg-rose-50/45 dark:bg-rose-950/15' : 'border-l-transparent'}`}
      onClick={() => onSelect(step)}
    >
      <span className={`mt-0.5 rounded-md border px-2 py-1 text-[10px] font-bold tabular-nums ${stepTone}`}>Step {step.display_order || step.sequence}</span>
      <span className="min-w-0">
        <span className="flex min-w-0 items-baseline gap-1.5 text-[13px] font-semibold text-slate-900 dark:text-slate-100">
          <StepIcon aria-hidden="true" size={13} strokeWidth={2.2} className={`shrink-0 ${visual.tone}`} />
          <span className="shrink-0">{executionStepTitle(step)}</span>
          {step.summary ? <span className={`min-w-0 truncate text-[11px] font-medium ${step.status === 'failed' ? 'text-rose-700 dark:text-rose-300' : 'text-slate-500 dark:text-slate-400'}`}>{step.summary}</span> : null}
        </span>
        {errorCode ? <span className="mt-1 block truncate font-mono text-[11px] font-medium text-rose-700 dark:text-rose-300">{errorCode}</span> : null}
        {Number(step.detail?.attempt || 1) > 1 ? <span className="mt-1 block text-[11px] font-medium text-amber-700 dark:text-amber-300">Attempt {step.detail?.attempt}</span> : null}
      </span>
      <span className="whitespace-nowrap pt-1 text-[11px] font-medium tabular-nums text-slate-500 dark:text-slate-400">{executionStepDuration(step)}</span>
    </button>
  </li>
}

const MemoExecutionStepItem = memo(ExecutionStepItem)

export function AgentExecutionStepTimeline({ steps, onSelect }: { steps: DebugTraceEvent[]; onSelect: (step: DebugTraceEvent) => void }) {
  const grouped = useMemo(() => groupExecutionSteps(steps), [steps])
  if (!steps.length) return <p className="px-4 py-10 text-center text-sm text-slate-500 dark:text-slate-400">暂无执行步骤。</p>
  return <div className="divide-y divide-slate-200/80 dark:divide-slate-800">
    {GROUP_ORDER.map(group => {
      const items = grouped.get(group) || []
      if (!items.length) return null
      return <section key={group} aria-labelledby={`trace-group-${group}`}>
        <h3 id={`trace-group-${group}`} className="sticky top-0 z-[1] border-b border-slate-200/70 bg-slate-50/95 px-4 py-2 text-[11px] font-semibold tracking-[.08em] text-slate-500 uppercase backdrop-blur dark:border-slate-800 dark:bg-slate-900/95 dark:text-slate-400">{GROUP_LABELS[group]} · {items.length}</h3>
        <ol>{items.map(step => <MemoExecutionStepItem key={step.id || step.sequence} step={step} onSelect={onSelect}/>)}</ol>
      </section>
    })}
  </div>
}

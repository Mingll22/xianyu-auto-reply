import type { DebugTraceEvent } from '@/api/agent'

export type TraceFilter = 'all' | 'provider' | 'tool' | 'validation' | 'failed'
export type TraceGroup = 'request' | 'decision' | 'tools' | 'final' | 'failure'

export const TRACE_FILTER_STORAGE_KEY = 'agent-debug:trace-filter:v1'

const groupOf = (step: DebugTraceEvent): TraceGroup => {
  if (step.status === 'failed' || step.kind === 'run_failed') return 'failure'
  if (step.kind === 'tool_call') return 'tools'
  if (step.kind === 'provider_call' && step.phase === 'decision') return 'decision'
  if (step.kind === 'provider_call' || step.kind === 'output_validation' || step.kind === 'run_result') return 'final'
  return 'request'
}

const terminalFor = (eventType: string | null | undefined) => eventType?.replace(/_(completed|failed)$/, '_started')

export function mergeExecutionSteps(steps: DebugTraceEvent[]) {
  const starts = new Map<string, DebugTraceEvent>()
  const output: DebugTraceEvent[] = []
  for (const step of steps) {
    const eventType = step.detail?.event_type
    if (eventType?.endsWith('_started')) {
      const key = `${eventType}:${step.phase || ''}:${step.detail?.attempt || ''}:${step.detail?.tool_name || ''}`
      starts.set(key, step)
      continue
    }
    const expectedStart = terminalFor(eventType)
    const key = `${expectedStart}:${step.phase || ''}:${step.detail?.attempt || ''}:${step.detail?.tool_name || ''}`
    const started = expectedStart ? starts.get(key) : undefined
    if (started) {
      starts.delete(key)
      output.push({
        ...step,
        sequence: started.sequence,
        duration_ms: step.duration_ms ?? started.duration_ms,
        detail: { ...step.detail, related_sequences: [started.sequence, step.sequence] } as DebugTraceEvent['detail'],
      })
    } else {
      output.push(step)
    }
  }
  output.push(...starts.values())
  return output.sort((left, right) => left.sequence - right.sequence)
}

export function filterExecutionSteps(steps: DebugTraceEvent[], filter: TraceFilter, query: string) {
  const normalized = query.trim().toLocaleLowerCase()
  return mergeExecutionSteps(steps).filter(step => {
    const matchesFilter = filter === 'all'
      || (filter === 'provider' && step.kind === 'provider_call')
      || (filter === 'tool' && step.kind === 'tool_call')
      || (filter === 'validation' && step.kind === 'output_validation')
      || (filter === 'failed' && step.status === 'failed')
    if (!matchesFilter) return false
    if (!normalized) return true
    const searchable = [step.title, step.summary, step.error_code, step.detail?.tool_name, step.detail?.correlation_id, step.detail?.event_type].filter(Boolean).join(' ').toLocaleLowerCase()
    return searchable.includes(normalized)
  })
}

export function groupExecutionSteps(steps: DebugTraceEvent[]) {
  const groups = new Map<TraceGroup, DebugTraceEvent[]>()
  for (const step of steps) {
    const group = groupOf(step)
    groups.set(group, [...(groups.get(group) || []), step])
  }
  return groups
}

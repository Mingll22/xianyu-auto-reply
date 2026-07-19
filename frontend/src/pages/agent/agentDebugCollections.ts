export function appendUniquePage<T, K>(current: T[], next: T[], keyOf: (item: T) => K): T[] {
  const existing = new Set(current.map(keyOf))
  return [...current, ...next.filter(item => !existing.has(keyOf(item)))]
}

export function mergeLatestPage<T, K>(current: T[], latest: T[], keyOf: (item: T) => K): T[] {
  const latestKeys = new Set(latest.map(keyOf))
  return [...latest, ...current.filter(item => !latestKeys.has(keyOf(item)))]
}

export function visibleSegment<T>(items: T[], count: number): T[] {
  return items.slice(0, Math.max(0, count))
}

export function collapseSupersededRunMessages<T extends { agent_run_id: number | null }>(
  messages: T[],
  runs: Array<{ run_id: number; source_run_id: number | null }>,
): T[] {
  const messageRunIds = new Set(
    messages.flatMap(message => message.agent_run_id == null ? [] : [message.agent_run_id]),
  )
  const supersededRunIds = new Set(
    runs.flatMap(run => (
      run.source_run_id != null && messageRunIds.has(run.run_id)
        ? [run.source_run_id]
        : []
    )),
  )

  return messages.filter(message => (
    message.agent_run_id == null || !supersededRunIds.has(message.agent_run_id)
  ))
}

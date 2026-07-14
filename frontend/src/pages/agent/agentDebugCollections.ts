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

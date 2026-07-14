export interface DebugPollState {
  hidden: boolean
  inProgress: boolean
  attempt: number
  failed?: boolean
}

export function getDebugPollDelay({ hidden, inProgress, attempt, failed = false }: DebugPollState): number | null {
  if (hidden) return 10_000
  if (failed) return Math.min(15_000, 2_000 * (2 ** Math.min(attempt, 3)))
  if (!inProgress) return null
  return Math.min(8_000, 1_500 * (2 ** Math.min(attempt, 3)))
}

export function isAgentDebugFixtureAvailable(mode: string): boolean {
  return mode === 'development' || mode === 'test'
}

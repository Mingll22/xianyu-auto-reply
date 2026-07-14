import { describe, expect, it } from 'vitest'
import { getDebugPollDelay, isAgentDebugFixtureAvailable } from './agentDebugPolling'

describe('Agent Debug polling policy', () => {
  it('backs off while hidden and resumes quickly in foreground', () => {
    expect(getDebugPollDelay({ hidden: true, inProgress: true, attempt: 0 })).toBe(10_000)
    expect(getDebugPollDelay({ hidden: false, inProgress: true, attempt: 0 })).toBe(1_500)
    expect(getDebugPollDelay({ hidden: false, inProgress: true, attempt: 6 })).toBe(8_000)
  })

  it('stops polling completed runs and bounds failure retries', () => {
    expect(getDebugPollDelay({ hidden: false, inProgress: false, attempt: 0 })).toBeNull()
    expect(getDebugPollDelay({ hidden: false, inProgress: false, attempt: 8, failed: true })).toBe(15_000)
  })

  it('keeps debug fixtures out of production', () => {
    expect(isAgentDebugFixtureAvailable('development')).toBe(true)
    expect(isAgentDebugFixtureAvailable('test')).toBe(true)
    expect(isAgentDebugFixtureAvailable('production')).toBe(false)
  })
})

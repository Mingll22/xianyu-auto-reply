import { describe, expect, it, vi } from 'vitest'
import { runAfterAuthHydration } from './agentDebugHydrationPolicy'

describe('Agent Debug auth hydration gate', () => {
  it('hydration 完成前不会刷新 scope、会话或加载历史', async () => {
    const refreshScope = vi.fn()
    const refreshSessions = vi.fn()
    const loadSession = vi.fn()

    await Promise.all([
      runAfterAuthHydration(false, refreshScope),
      runAfterAuthHydration(false, refreshSessions),
      runAfterAuthHydration(false, loadSession),
    ])

    expect(refreshScope).not.toHaveBeenCalled()
    expect(refreshSessions).not.toHaveBeenCalled()
    expect(loadSession).not.toHaveBeenCalled()
  })

  it('hydration 完成后才正常执行对应请求', async () => {
    const refreshScope = vi.fn().mockResolvedValue(undefined)
    const refreshSessions = vi.fn().mockResolvedValue(undefined)
    const loadSession = vi.fn().mockResolvedValue(undefined)

    await Promise.all([
      runAfterAuthHydration(true, refreshScope),
      runAfterAuthHydration(true, refreshSessions),
      runAfterAuthHydration(true, loadSession),
    ])

    expect(refreshScope).toHaveBeenCalledTimes(1)
    expect(refreshSessions).toHaveBeenCalledTimes(1)
    expect(loadSession).toHaveBeenCalledTimes(1)
  })
})

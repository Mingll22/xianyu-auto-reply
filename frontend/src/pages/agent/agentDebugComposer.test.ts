import { describe, expect, it } from 'vitest'
import { shouldSubmitDebugComposer } from './agentDebugComposer'

describe('Agent Debug composer keyboard contract', () => {
  it('submits Enter but keeps Shift+Enter and IME composition', () => {
    const base = { key: 'Enter', shiftKey: false, isComposing: false, composingRef: false, running: false, value: '你好' }
    expect(shouldSubmitDebugComposer(base)).toBe(true)
    expect(shouldSubmitDebugComposer({ ...base, shiftKey: true })).toBe(false)
    expect(shouldSubmitDebugComposer({ ...base, isComposing: true })).toBe(false)
    expect(shouldSubmitDebugComposer({ ...base, composingRef: true })).toBe(false)
    expect(shouldSubmitDebugComposer({ ...base, running: true })).toBe(false)
  })
})

import { describe, expect, it } from 'vitest'
import { DEFAULT_AGENT_DEBUG_LAYOUT, clampPanelWidth, parseAgentDebugLayout } from './agentDebugLayout'

describe('Agent Debug layout preferences', () => {
  it('restores valid panel preferences without business state', () => {
    const result = parseAgentDebugLayout(JSON.stringify({ leftWidth: 333, rightWidth: 488, leftCollapsed: true, rightCollapsed: false, session_id: 'must-ignore' }))
    expect(result).toEqual({ leftWidth: 333, rightWidth: 488, leftCollapsed: true, rightCollapsed: false })
    expect(result).not.toHaveProperty('session_id')
  })

  it('clamps unusable values and falls back on malformed storage', () => {
    expect(clampPanelWidth(20, 'left')).toBe(248)
    expect(clampPanelWidth(9999, 'right')).toBe(600)
    expect(parseAgentDebugLayout('{bad')).toEqual(DEFAULT_AGENT_DEBUG_LAYOUT)
  })
})

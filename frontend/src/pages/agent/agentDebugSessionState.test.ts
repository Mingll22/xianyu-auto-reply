import { describe, expect, it } from 'vitest'
import { getInitialDebugSession } from './agentDebugSessionState'

const sessionId = '3efbd8c4-4f2a-45aa-9091-58201706ca19'

describe('Agent Debug session recovery', () => {
  it('优先恢复 URL 中的合法 UUID 会话', () => {
    expect(getInitialDebugSession(`?session_id=${sessionId}`, null)).toEqual({
      sessionId,
      source: 'url',
    })
  })

  it('忽略旧数字链接并回退到合法的本地会话', () => {
    expect(getInitialDebugSession('?session_id=112&run_id=433', sessionId)).toEqual({
      sessionId,
      source: 'storage',
    })
  })

  it('URL 与本地值都无效时交给会话列表选择最新项', () => {
    expect(getInitialDebugSession('?session_id=not-a-uuid', 'legacy-session')).toEqual({
      sessionId: null,
      source: 'none',
    })
  })
})

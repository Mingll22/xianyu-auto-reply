export const AGENT_DEBUG_SESSION_STORAGE_KEY = 'agent-debug:last-session-id'

export type DebugSessionRecoverySource = 'url' | 'storage' | 'latest' | 'none'

export interface DebugSessionRecovery {
  sessionId: string | null
  source: DebugSessionRecoverySource
}

const UUID_SESSION_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

const normalizeSessionId = (value: string | null | undefined) => {
  const normalized = value?.trim() || ''
  return UUID_SESSION_ID_PATTERN.test(normalized) ? normalized : null
}

export function getInitialDebugSession(search: string, storedSessionId: string | null): DebugSessionRecovery {
  const fromUrl = normalizeSessionId(new URLSearchParams(search).get('session_id'))
  if (fromUrl) return { sessionId: fromUrl, source: 'url' }

  const fromStorage = normalizeSessionId(storedSessionId)
  if (fromStorage) return { sessionId: fromStorage, source: 'storage' }

  return { sessionId: null, source: 'none' }
}

/**
 * Keep recovery policy independent from request timing: URL wins, a saved ID stays
 * selected until its detail endpoint confirms it is gone, otherwise use the newest
 * list item. A temporarily empty page must never clear an existing selection.
 */
export function resolveDebugSessionRecovery({
  requestedSessionId,
  latestSessionId,
  requestedSessionMissing,
}: {
  requestedSessionId: string | null
  latestSessionId: string | null
  requestedSessionMissing: boolean
}): DebugSessionRecovery {
  if (requestedSessionId && !requestedSessionMissing) {
    return { sessionId: requestedSessionId, source: 'url' }
  }

  if (latestSessionId) return { sessionId: latestSessionId, source: 'latest' }
  return { sessionId: null, source: 'none' }
}

export function isDebugSessionNotFound(error: unknown) {
  return typeof error === 'object' && error !== null && 'response' in error
    && (error as { response?: { status?: number } }).response?.status === 404
}

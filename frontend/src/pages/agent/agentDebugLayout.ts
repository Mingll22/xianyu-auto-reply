export const AGENT_DEBUG_LAYOUT_STORAGE_KEY = 'agent-debug:workspace-layout:v1'

export interface AgentDebugLayoutPreference {
  leftWidth: number
  rightWidth: number
  leftCollapsed: boolean
  rightCollapsed: boolean
}

export const DEFAULT_AGENT_DEBUG_LAYOUT: AgentDebugLayoutPreference = {
  leftWidth: 304,
  rightWidth: 432,
  leftCollapsed: false,
  rightCollapsed: false,
}

export const clampPanelWidth = (value: number, side: 'left' | 'right') => {
  const [minimum, maximum] = side === 'left' ? [248, 420] : [340, 600]
  return Math.min(maximum, Math.max(minimum, Math.round(value)))
}

export function parseAgentDebugLayout(value: string | null): AgentDebugLayoutPreference {
  if (!value) return DEFAULT_AGENT_DEBUG_LAYOUT
  try {
    const input = JSON.parse(value) as Partial<AgentDebugLayoutPreference>
    return {
      leftWidth: clampPanelWidth(Number(input.leftWidth) || DEFAULT_AGENT_DEBUG_LAYOUT.leftWidth, 'left'),
      rightWidth: clampPanelWidth(Number(input.rightWidth) || DEFAULT_AGENT_DEBUG_LAYOUT.rightWidth, 'right'),
      leftCollapsed: input.leftCollapsed === true,
      rightCollapsed: input.rightCollapsed === true,
    }
  } catch {
    return DEFAULT_AGENT_DEBUG_LAYOUT
  }
}

export function saveAgentDebugLayout(value: AgentDebugLayoutPreference) {
  localStorage.setItem(AGENT_DEBUG_LAYOUT_STORAGE_KEY, JSON.stringify(value))
}

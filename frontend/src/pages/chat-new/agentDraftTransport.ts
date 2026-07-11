import {
  approveAgentDraft,
  dismissAgentDraft,
  generateCurrentDraft,
  getAgentRuntimeStatus,
  getCurrentDraft,
  getPendingAgentDrafts,
  updateAgentDraft,
  type AgentConversationInput,
  type AgentDraft,
  type AgentRuntimeStatus,
} from '@/api/agentDrafts'

export type DraftStatus = AgentDraft['status'] | 'generating'

export interface DraftView extends Omit<AgentDraft, 'id' | 'status'> {
  /** Real records are prefixed too, so a fixture ID can never accidentally be used by a real writer. */
  id: `draft:${number}` | `fixture-draft:${string}`
  status: DraftStatus
}

export interface DraftTransport {
  current(input: AgentConversationInput): Promise<DraftView | null>
  pending(): Promise<DraftView[]>
  runtime(): Promise<AgentRuntimeStatus>
  generate(input: AgentConversationInput): Promise<DraftView>
  update(id: DraftView['id'], content: string): Promise<DraftView>
  dismiss(id: DraftView['id']): Promise<DraftView>
  approve(id: DraftView['id']): Promise<DraftView>
}

const toView = (draft: AgentDraft): DraftView => ({ ...draft, id: `draft:${draft.id}` })

const realId = (id: DraftView['id']) => {
  if (!id.startsWith('draft:')) throw new Error('草稿来源不匹配')
  const value = Number(id.slice('draft:'.length))
  if (!Number.isSafeInteger(value) || value <= 0) throw new Error('草稿编号无效')
  return value
}

/** The only implementation allowed to access the real Draft API. */
export class RealDraftTransport implements DraftTransport {
  async current(input: AgentConversationInput) { const draft = await getCurrentDraft(input); return draft ? toView(draft) : null }
  async pending() { return (await getPendingAgentDrafts()).map(toView) }
  runtime() { return getAgentRuntimeStatus() }
  async generate(input: AgentConversationInput) { return toView(await generateCurrentDraft(input)) }
  async update(id: DraftView['id'], content: string) { return toView(await updateAgentDraft(realId(id), content)) }
  async dismiss(id: DraftView['id']) { return toView(await dismissAgentDraft(realId(id))) }
  async approve(id: DraftView['id']) { return toView(await approveAgentDraft(realId(id))) }
}

export const realDraftTransport = new RealDraftTransport()

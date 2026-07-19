import type { AgentConversationInput, AgentRuntimeStatus } from '@/api/agentDrafts'
import type { DraftStatus, DraftTransport, DraftView } from './agentDraftTransport'

export const FIXTURE_CONVERSATIONS = [
  { chatId: 'fixture-conversation-pending', title: '开发会话 A · 待确认', buyer: 'Fixture 买家 A' },
  { chatId: 'fixture-conversation-generating', title: '开发会话 B · 生成中', buyer: 'Fixture 买家 B' },
  { chatId: 'fixture-conversation-failed', title: '开发会话 C · 发送失败', buyer: 'Fixture 买家 C' },
  { chatId: 'fixture-conversation-none', title: '开发会话 D · 无草稿', buyer: 'Fixture 买家 D' },
] as const

export type FixtureState = 'none' | 'generating' | 'pending' | 'edited' | 'dismissed' | 'superseded' | 'send_failed' | 'send_unknown' | 'sent'
export type FixtureRetryOutcome = 'success' | 'failure'

const STORAGE_KEY = 'xianyu:agent-draft-fixture:v1'
const ACTIVE_STATES = new Set<DraftStatus>(['pending', 'edited'])
const fixtureRuntime: AgentRuntimeStatus = { enabled: true, auto_send_enabled: false, configured: true, available: true, health_status: 'fixture', default_model: 'fixture', trigger_mode: 'manual' }

type FixtureStore = { version: 1; retryOutcome: FixtureRetryOutcome; drafts: Record<string, DraftView | null> }

const timestamp = () => new Date().toISOString()
const content = '您好，现货可正常下单。\n价格和数量以页面展示为准，如需更多信息请告诉我。\n\n<html>这段标签会按普通文本显示</html>\n**不会渲染为 Markdown**'

const draftFor = (chatId: string, status: FixtureState): DraftView | null => {
  if (status === 'none') return null
  const now = timestamp()
  return {
    id: `fixture-draft:${chatId}`,
    conversation_id: 0,
    agent_run_id: 0,
    content,
    edited_content: status === 'edited' ? '您好，我已人工核对库存。\n价格和数量请以页面展示为准。' : null,
    effective_content: status === 'edited' ? '您好，我已人工核对库存。\n价格和数量请以页面展示为准。' : content,
    version: 1,
    status,
    chat_id: chatId,
    account_id: 'fixture-account',
    created_at: now,
    updated_at: now,
  }
}

const defaultStore = (): FixtureStore => ({
  version: 1,
  retryOutcome: 'success',
  drafts: {
    'fixture-conversation-pending': draftFor('fixture-conversation-pending', 'pending'),
    'fixture-conversation-generating': draftFor('fixture-conversation-generating', 'generating'),
    'fixture-conversation-failed': draftFor('fixture-conversation-failed', 'send_failed'),
    'fixture-conversation-none': null,
  },
})

const readStore = (): FixtureStore => {
  try {
    const stored = window.sessionStorage.getItem(STORAGE_KEY)
    if (!stored) return defaultStore()
    const parsed = JSON.parse(stored) as FixtureStore
    return parsed.version === 1 && parsed.drafts ? parsed : defaultStore()
  } catch { return defaultStore() }
}

const writeStore = (store: FixtureStore) => window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(store))

const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T

/**
 * Browser-only development transport. It deliberately imports no request client,
 * has fixture-prefixed IDs, and persists only to its isolated sessionStorage key.
 */
export class DevFixtureDraftTransport implements DraftTransport {
  current(input: AgentConversationInput) { return Promise.resolve(clone(readStore().drafts[input.chat_id] || null)) }
  pending() { return Promise.resolve(Object.values(readStore().drafts).filter((draft): draft is DraftView => !!draft && ACTIVE_STATES.has(draft.status)).map(clone)) }
  runtime() { return Promise.resolve(fixtureRuntime) }
  async generate(input: AgentConversationInput) { return this.setState(input.chat_id, 'pending') as DraftView }
  async update(id: DraftView['id'], nextContent: string, _version: number) {
    const draft = this.requireFixture(id)
    const next = { ...draft, edited_content: nextContent, effective_content: nextContent, status: 'edited' as const, version: draft.version + 1, updated_at: timestamp() }
    this.replace(next)
    return clone(next)
  }
  async dismiss(id: DraftView['id']) { return this.transition(id, 'dismissed') }
  async approve(id: DraftView['id']) {
    const draft = this.requireFixture(id)
    if (readStore().retryOutcome === 'failure') {
      const failed = { ...draft, status: 'send_failed' as const, updated_at: timestamp() }
      this.replace(failed)
      throw new Error('FIXTURE_SEND_FAILED')
    }
    return this.transition(id, 'sent')
  }
  async reconcile(id: DraftView['id'], sent: boolean, _reason: string) { return this.transition(id, sent ? 'sent' : 'send_failed') }
  setState(chatId: string, status: FixtureState): DraftView | null {
    const next = draftFor(chatId, status)
    const store = readStore(); store.drafts[chatId] = next; writeStore(store)
    return clone(next)
  }
  setRetryOutcome(outcome: FixtureRetryOutcome) { const store = readStore(); store.retryOutcome = outcome; writeStore(store) }
  retryOutcome() { return readStore().retryOutcome }
  /** Explicit dev-only transition for browser acceptance; it never opens a real send path. */
  async simulateRetry(chatId: string) {
    const draft = readStore().drafts[chatId]
    if (!draft || draft.status !== 'send_failed') throw new Error('Fixture 当前不是发送失败草稿')
    return this.approve(draft.id)
  }
  reset() { writeStore(defaultStore()) }
  private requireFixture(id: DraftView['id']) {
    if (!id.startsWith('fixture-draft:')) throw new Error('Fixture 草稿编号无效')
    const draft = readStore().drafts[id.slice('fixture-draft:'.length)]
    if (!draft) throw new Error('Fixture 草稿不存在')
    return draft
  }
  private transition(id: DraftView['id'], status: DraftStatus) {
    const draft = this.requireFixture(id)
    const next = { ...draft, status, updated_at: timestamp() }
    this.replace(next)
    return clone(next)
  }
  private replace(next: DraftView) { const store = readStore(); store.drafts[next.chat_id || ''] = next; writeStore(store) }
}

export const isAgentDraftFixtureEnabled = () =>
  import.meta.env.DEV === true && new URLSearchParams(window.location.search).get('agentDraftFixture') === '1'

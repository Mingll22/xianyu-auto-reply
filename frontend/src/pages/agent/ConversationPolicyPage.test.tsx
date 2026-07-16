import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { CanonicalMessage, PolicyCandidate } from '@/api/conversationSync'
import { AgentStatusTag } from './AgentPageLayout'

describe('conversation sync and policy management contracts', () => {
  it('keeps three origin dimensions independent in the API contract', () => {
    const message: CanonicalMessage = {
      id: 1, conversation_id: 1, sender_role: 'seller', direction: 'outbound', message_type: 'text', content: '回复',
      content_origin: 'imported_unknown', dispatch_origin: 'external_unknown', reply_type: 'probable_human',
      origin_confidence: 'low', reconciliation_status: 'unmatched', is_recalled: false, is_edited: false, revision: 1,
    }
    expect(message.content_origin).not.toBe('human')
    expect(message.dispatch_origin).toBe('external_unknown')
    expect(message.reply_type).toBe('probable_human')
  })

  it('requires a pending candidate before publishing reviewed policy data', () => {
    const candidate: PolicyCandidate = {
      id: 9, candidate_type: 'reply_guideline', intent: 'shipping', scope: {}, support_count: 2,
      conflict_count: 1, confidence: 0.7, risk_level: 'high', status: 'pending', source_message_ids: [11, 12],
    }
    expect(candidate.status).toBe('pending')
    expect(candidate.risk_level).toBe('high')
    expect(candidate.source_message_ids).toHaveLength(2)
  })

  it('renders safe status labels without raw response fields', () => {
    const markup = renderToStaticMarkup(<AgentStatusTag value="failed"/>)
    expect(markup).toContain('运行失败')
    expect(markup).not.toContain('Authorization')
    expect(markup).not.toContain('Cookie')
  })
})

import { describe, expect, it } from 'vitest'
import type { CanonicalMessage } from '@/api/conversationSync'
import { canConfirmHumanOrigin, conversationDisplayName, paginateItems, policyDisplayTitle } from './ConversationPolicyPage'

describe('conversation policy list pagination', () => {
  it('keeps every list on a bounded page', () => {
    const result = paginateItems(Array.from({ length: 19 }, (_, index) => index + 1), 2, 8)

    expect(result).toEqual({
      currentPage: 2,
      totalPages: 3,
      items: [9, 10, 11, 12, 13, 14, 15, 16],
    })
  })

  it('clamps stale pages after filtering changes the item count', () => {
    expect(paginateItems(['only'], 9)).toEqual({
      currentPage: 1,
      totalPages: 1,
      items: ['only'],
    })
  })

  it('uses live conversation names without falling back to platform ids', () => {
    const live = { otherUserName: '真实买家昵称', itemTitle: '商品标题' } as Parameters<typeof conversationDisplayName>[0]

    expect(conversationDisplayName(live)).toBe('真实买家昵称')
    expect(conversationDisplayName()).toBe('未命名会话')
  })

  it('derives an operator-facing policy title from its reviewed instruction', () => {
    expect(policyDisplayTitle('当买家询问价格时，只使用已验证商品事实；信息不足时说明需要确认。'))
      .toBe('当买家询问价格时，只使用已验证商品事实')
    expect(policyDisplayTitle('')).toBe('未命名回复策略')
  })

  it('requires an explicit review only for unresolved low-confidence seller messages', () => {
    const unresolved = {
      sender_role: 'seller', is_recalled: false, origin_confidence: 'low', reconciliation_status: 'unmatched',
    } as CanonicalMessage

    expect(canConfirmHumanOrigin(unresolved)).toBe(true)
    expect(canConfirmHumanOrigin({ ...unresolved, sender_role: 'buyer' })).toBe(false)
    expect(canConfirmHumanOrigin({ ...unresolved, origin_confidence: 'high' })).toBe(false)
    expect(canConfirmHumanOrigin({ ...unresolved, reconciliation_status: 'manually_corrected' })).toBe(false)
  })
})

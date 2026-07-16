import { describe, expect, it } from 'vitest'
import { conversationDisplayName, paginateItems } from './ConversationPolicyPage'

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
})

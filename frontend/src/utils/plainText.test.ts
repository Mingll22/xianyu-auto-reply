import { describe, expect, it } from 'vitest'
import { normalizeChatPlainText } from './plainText'

describe('normalizeChatPlainText', () => {
  it('renders historical Markdown and HTML-shaped content as inert plain text', () => {
    expect(normalizeChatPlainText('# **标题**\n`文本` [链接](https://example.test)\n<script>alert(1)</script><b>加粗</b>')).toBe('标题\n文本 链接\nalert(1)加粗')
  })

  it.each([
    ['**文本**', '文本'],
    ['# 标题', '标题'],
    ['`代码`', '代码'],
    ['[链接](https://example.com)', '链接'],
    ['<b>文本</b>', '文本'],
    ['<script>alert(1)</script>', 'alert(1)'],
  ])('keeps historical markup inert: %s', (source, expected) => {
    expect(normalizeChatPlainText(source)).toBe(expected)
  })
})

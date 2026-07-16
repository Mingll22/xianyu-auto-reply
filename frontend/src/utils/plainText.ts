const fence = /^\s*(`{3,}|~{3,}).*$/gm
const inlineCode = /`([^`]*)`/g
const link = /\[([^\]]+)\]\([^)]*\)/g
const heading = /^(\s{0,3})#{1,6}\s+/gm
const quote = /^\s*>\s?/gm
const emphasis = /(\*\*|__|~~)(.+?)\1/g
const singleEmphasis = /(^|[^\w])([*_])([^\n*_]+?)\2(?!\w)/g
const htmlTag = /<\/?[A-Za-z][^>]*>/g

/**
 * Historical Agent messages may predate the persisted plain-text contract.
 * This is display-only: React still renders the result as text, never HTML.
 */
export function normalizeChatPlainText(value: unknown): string {
  let text = String(value ?? '').replace(/\r\n?/g, '\n')
  text = text.replace(fence, '')
  text = text.replace(link, (_, label: string) => label.trim())
  text = text.replace(inlineCode, (_, content: string) => content)
  text = text.replace(heading, '$1').replace(quote, '')
  text = text.replace(htmlTag, '')
  let previous = ''
  while (previous !== text) {
    previous = text
    text = text.replace(emphasis, '$2').replace(singleEmphasis, '$1$3')
  }
  return text.replace(/[ \t]+$/gm, '').replace(/\n{3,}/g, '\n\n').trim()
}

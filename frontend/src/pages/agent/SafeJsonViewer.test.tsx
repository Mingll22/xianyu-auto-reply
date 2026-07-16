import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { SafeJsonViewer } from './SafeJsonViewer'

describe('SafeJsonViewer', () => {
  it('renders an accessible tree and drops protected keys', () => {
    const html = renderToStaticMarkup(<SafeJsonViewer value={{ query:'V3', items:[{id:1}], authorization:'secret' }}/>)
    expect(html).toContain('role="tree"')
    expect(html).toContain('query')
    expect(html).toContain('items')
    expect(html).not.toContain('authorization')
    expect(html).not.toContain('secret')
  })
})

import { describe, expect, it } from 'vitest'
import { appendToDocument, chartMarkdown, imageMarkdown, quoteMarkdown } from '../fromSelection'
import { parseMarkdown, plainText } from '../model'
import { numberFigures } from '../figures'

describe('quoteMarkdown', () => {
  it('quotes a passage with attribution to its source', () => {
    const blocks = parseMarkdown(quoteMarkdown('Revenue rose.\nMargins held.', 'Q3 planning chat'))
    expect(blocks[0].kind).toBe('quote')
    const text = JSON.stringify(blocks[0])
    expect(text).toContain('Revenue rose.')
    expect(text).toContain('Q3 planning chat')
  })

  it('keeps Markdown-looking selections as literal quoted text', () => {
    const blocks = parseMarkdown(quoteMarkdown('# not a heading *nor emphasis*', 'src'))
    expect(blocks[0].kind).toBe('quote')
    expect(JSON.stringify(blocks)).not.toContain('"kind":"heading"')
    expect(JSON.stringify(blocks)).not.toContain('"kind":"em"')
    expect(plainText(blocks).replace(/\s+/g, ' ').trim()).toBe('# not a heading *nor emphasis* — src')
  })
})

describe('figure markdown', () => {
  it('creates a numbered, referenceable image figure', () => {
    const md = imageMarkdown({ src: 'data:image/png;base64,AAAA', alt: 'Chart [v2]', caption: 'Pipeline by stage', id: 'pipe' })
    const blocks = parseMarkdown(md)
    const { entries, byId } = numberFigures(blocks)
    expect(entries[0]).toMatchObject({ kind: 'image', caption: 'Pipeline by stage', id: 'pipe' })
    expect(byId.get('pipe')?.label).toBe('Figure 1')
  })

  it('creates a chart block from a chart spec', () => {
    const [block] = parseMarkdown(chartMarkdown({ id: 'c', caption: 'Mix', spec: { data: [] } }))
    expect(block).toMatchObject({ kind: 'chart', id: 'c', caption: 'Mix' })
  })
})

describe('appendToDocument', () => {
  it('separates appended blocks with a blank line and handles empty documents', () => {
    expect(appendToDocument('# A\n\nText\n\n\n', '> quoted')).toBe('# A\n\nText\n\n> quoted\n')
    expect(appendToDocument('', '> quoted')).toBe('> quoted\n')
  })
})

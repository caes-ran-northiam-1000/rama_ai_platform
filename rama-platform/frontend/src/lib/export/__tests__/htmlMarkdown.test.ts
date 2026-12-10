import { describe, expect, it } from 'vitest'
import JSZip from 'jszip'
import { prepareDocument } from '../prepare'
import { renderStandaloneHtml, escapeHtml, slugify } from '../htmlRender'
import { buildMarkdownBundle, packMarkdownBundle, renderMarkdownDocument, escapeMarkdown } from '../markdownBundle'
import { parseMarkdown } from '../model'
import { getPreset } from '../presets'
import type { ChartRasterizer } from '../charts'

function pngDataUrl(width: number, height: number): string {
  const png = new Uint8Array(33)
  png.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
  const view = new DataView(png.buffer)
  view.setUint32(16, width)
  view.setUint32(20, height)
  return `data:image/png;base64,${Buffer.from(png).toString('base64')}`
}

const rasterizer: ChartRasterizer = {
  async render(_spec, options) {
    return { bytes: new Uint8Array([9, 9, 9]), width: options.width, height: options.height }
  },
}

const MARKDOWN = [
  '# Quarterly *review*',
  '',
  'Totals & margins, see [the report](https://example.com/r) and [bad](javascript:alert(1)).',
  '',
  '> Quoted note with `code`.',
  '',
  '1. Plan',
  '2. Ship',
  '',
  '| Region | Revenue |',
  '| :--- | ---: |',
  '| EMEA | 1.2M |',
  '',
  `![Revenue by region](${pngDataUrl(1800, 900)} "Revenue by region {#rev}")`,
  '',
  '```chart',
  '{"id":"mix","caption":"Channel mix","spec":{"data":[{"type":"pie"}]}}',
  '```',
  '',
  'See @fig:rev and @fig:mix.',
].join('\n')

describe('renderStandaloneHtml', () => {
  it('inlines figures and styles into one self-contained file', async () => {
    const doc = await prepareDocument({ title: 'Quarterly', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const html = renderStandaloneHtml(doc, getPreset('report'))
    expect(html.startsWith('<!DOCTYPE html>')).toBe(true)
    expect(html).toContain('<style>')
    expect(html.match(/<img src="data:image\/png;base64,/g)?.length).toBe(2)
    expect(html).not.toMatch(/<img[^>]+src="https?:/)
    expect(html).toContain('<table>')
    expect(html).toContain('href="#fig-rev"')
    expect(html).toContain('<figcaption><strong>Figure 2</strong>: Channel mix</figcaption>')
  })

  it('carries a Content-Security-Policy that blocks scripts and network requests', async () => {
    const doc = await prepareDocument({ title: 'CSP', markdown: '# CSP', updatedAt: '2026-03-01T10:00:00Z' })
    const html = renderStandaloneHtml(doc, getPreset('report'))
    expect(html).toContain("default-src 'none'")
    expect(html).toContain("img-src data:")
  })

  it('never emits scripts, unsafe links or raw HTML from the source', async () => {
    const doc = await prepareDocument({
      title: 'Hostile',
      markdown: 'Hi <script>alert(1)</script> [x](javascript:alert(1)) <img src=x onerror=alert(1)>',
      updatedAt: '2026-03-01T10:00:00Z',
    })
    const html = renderStandaloneHtml(doc, getPreset('report'))
    expect(html).not.toContain('<script')
    expect(html).not.toContain('<img src=x')
    expect(html).not.toContain('javascript:')
    expect(html).toContain('&lt;script&gt;')
  })

  it('escapes titles and attribute values', () => {
    expect(escapeHtml(`<a href="x">'&'</a>`)).toBe('&lt;a href=&quot;x&quot;&gt;&#39;&amp;&#39;&lt;/a&gt;')
    expect(slugify('Q3 Results & Outlook!')).toBe('q3-results-outlook')
  })
})

describe('markdown bundle', () => {
  it('writes document.md, a manifest, figure images and chart specs', async () => {
    const doc = await prepareDocument({ title: 'Quarterly', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const bundle = buildMarkdownBundle(doc)
    const paths = bundle.files.map(f => f.path).sort()
    expect(paths).toEqual(['charts/figure-2.json', 'document.md', 'images/figure-1.png', 'images/figure-2.png', 'manifest.json'])
    expect(bundle.markdown).toContain('![Revenue by region](images/figure-1.png)')
    expect(bundle.markdown).toContain('*Figure 2: Channel mix*')
    expect(bundle.markdown).toContain('See Figure 1 and Figure 2.')
    expect(bundle.markdown).not.toContain('javascript:')
    expect(bundle.manifest).toMatchObject({ title: 'Quarterly', generator: 'Rama Canvas' })
  })

  it('re-parses to the same structure, so it renders correctly elsewhere', async () => {
    const doc = await prepareDocument({ title: 'Quarterly', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const reparsed = parseMarkdown(buildMarkdownBundle(doc).markdown)
    const count = (kind: string) => reparsed.filter(b => b.kind === kind).length
    // The chart becomes an image figure in the bundle, so both figures reappear as images.
    expect(count('heading')).toBe(1)
    expect(count('table')).toBe(1)
    expect(count('list')).toBe(1)
    expect(count('quote')).toBe(1)
    expect(count('image')).toBe(2)
    expect(JSON.stringify(reparsed)).not.toContain('@fig:')
  })

  it('escapes text that would otherwise become Markdown syntax', () => {
    expect(escapeMarkdown('2*3 and snake_case [x]')).toBe('2\\*3 and snake\\_case \\[x\\]')
  })

  it('renders standalone Markdown with embedded images and editable chart fences', async () => {
    const doc = await prepareDocument({ title: 'Quarterly', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const markdown = renderMarkdownDocument(doc)
    expect(markdown).toContain('![Revenue by region](data:image/png;base64,')
    expect(markdown).toContain('```chart')
    expect(markdown).toContain('"id": "mix"')
    expect(markdown).not.toContain('images/figure-')
    expect(markdown).not.toContain('charts/figure-')
  })

  it('packs into a zip with fixed dates and no directory entries, identically across builds', async () => {
    const args = { title: 'Zip', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer }
    const a = await packMarkdownBundle(await prepareDocument(args))
    const b = await packMarkdownBundle(await prepareDocument(args))
    expect(Buffer.from(a).equals(Buffer.from(b))).toBe(true)
    const zip = await JSZip.loadAsync(a)
    expect(Object.keys(zip.files).every(name => !name.endsWith('/'))).toBe(true)
    expect(Object.keys(zip.files)).toContain('images/figure-1.png')
  })
})

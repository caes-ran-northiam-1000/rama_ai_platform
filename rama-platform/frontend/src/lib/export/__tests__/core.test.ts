import { describe, expect, it } from 'vitest'
import { parseMarkdown, plainText } from '../model'
import { encodeChartFence, decodeChartFence } from '../chartBlock'
import { sanitizeBlocks, sanitizeSpec, isSafeHref, isSafeImageSrc } from '../sanitize'
import { numberFigures, referencedKeys, refLabel } from '../figures'
import { sniffImage, decodeDataUrl, dataUrlFor, fitBox } from '../images'
import { resolveLayout, getPreset, hasWideFigure } from '../presets'
import { stableStringify, hash32, deterministicDate } from '../determinism'

describe('markdown model', () => {
  it('parses headings, emphasis, links and lists into typed blocks', () => {
    const blocks = parseMarkdown('# Title\n\nA **bold** and *em* [site](https://example.com).\n\n- one\n- two\n  - nested')
    expect(blocks[0]).toEqual({ kind: 'heading', level: 1, children: [{ kind: 'text', text: 'Title' }] })
    const paragraph = blocks[1]
    expect(paragraph.kind).toBe('paragraph')
    if (paragraph.kind !== 'paragraph') throw new Error('expected paragraph')
    expect(paragraph.children.some(i => i.kind === 'strong')).toBe(true)
    expect(paragraph.children.some(i => i.kind === 'em')).toBe(true)
    expect(paragraph.children.some(i => i.kind === 'link' && i.href === 'https://example.com')).toBe(true)
    const list = blocks[2]
    expect(list.kind === 'list' && list.items.length).toBe(2)
  })

  it('turns a lone image paragraph into a captioned figure with an id', () => {
    const [block] = parseMarkdown('![Revenue chart](data:image/png;base64,AAAA "Q3 revenue by region {#q3}")')
    expect(block).toEqual({ kind: 'image', src: 'data:image/png;base64,AAAA', alt: 'Revenue chart', caption: 'Q3 revenue by region', id: 'q3' })
  })

  it('parses ```chart fences as chart blocks and keeps invalid ones as code', () => {
    const good = parseMarkdown('```chart\n{"id":"c1","caption":"Mix","spec":{"data":[]}}\n```')[0]
    expect(good).toMatchObject({ kind: 'chart', id: 'c1', caption: 'Mix', spec: { data: [] } })
    const bad = parseMarkdown('```chart\nnot json\n```')[0]
    expect(bad).toMatchObject({ kind: 'code', lang: 'chart' })
  })

  it('decodes HTML entities and shows raw HTML as text', () => {
    const [p] = parseMarkdown('Tom &amp; Jerry &lt;3')
    expect(p.kind === 'paragraph' && p.children[0]).toEqual({ kind: 'text', text: 'Tom & Jerry <3' })
    const [h] = parseMarkdown('<script>alert(1)</script>')
    expect(h.kind).toBe('paragraph')
  })

  it('extracts plain text for word counts', () => {
    expect(plainText(parseMarkdown('# Hi\n\nThere are four words here')).split(/\s+/).filter(Boolean).length).toBe(6)
  })
})

describe('chart block encoding', () => {
  it('round-trips a chart through the fence format', () => {
    const fence = encodeChartFence({ id: 'q3', caption: 'Q3', spec: { data: [{ x: [1], y: [2] }] } })
    const body = fence.split('\n').slice(1, -1).join('\n')
    expect(decodeChartFence(body)).toEqual({ id: 'q3', caption: 'Q3', spec: { data: [{ x: [1], y: [2] }] } })
  })

  it('accepts a bare spec without the wrapper', () => {
    expect(decodeChartFence('{"data":[]}')).toEqual({ spec: { data: [] }, caption: undefined, id: undefined })
  })

  it('rejects ids that could break references', () => {
    expect(decodeChartFence('{"id":"a b","spec":{}}')?.id).toBeUndefined()
  })
})

describe('sanitizer', () => {
  it('blocks script-capable hrefs and keeps the link text', () => {
    const { blocks, warnings } = sanitizeBlocks(parseMarkdown('[click](javascript:alert(1))'), { allowRemoteImages: false })
    expect(blocks[0]).toEqual({ kind: 'paragraph', children: [{ kind: 'text', text: 'click' }] })
    expect(warnings.length).toBe(1)
  })

  it('recognises obfuscated javascript URLs', () => {
    expect(isSafeHref('java\tscript:alert(1)')).toBe(false)
    expect(isSafeHref('JaVaScRiPt:alert(1)')).toBe(false)
    expect(isSafeHref('https://example.com/a')).toBe(true)
    expect(isSafeHref('mailto:a@b.co')).toBe(true)
    expect(isSafeHref('#section')).toBe(true)
  })

  it('omits SVG and remote images unless allowed', () => {
    expect(isSafeImageSrc('data:image/svg+xml;base64,PHN2Zz4=', true)).toBe(false)
    expect(isSafeImageSrc('https://cdn.example.com/a.png', false)).toBe(false)
    expect(isSafeImageSrc('https://cdn.example.com/a.png', true)).toBe(true)
    const { blocks, warnings } = sanitizeBlocks(parseMarkdown('![x](https://cdn.example.com/a.png)'), { allowRemoteImages: false })
    expect(blocks[0].kind).toBe('paragraph')
    expect(warnings[0]).toMatch(/omitted/)
  })

  it('drops prototype-polluting keys from chart specs', () => {
    const spec = JSON.parse('{"data":[],"__proto__":{"polluted":true},"constructor":{"x":1}}')
    expect(sanitizeSpec(spec)).toEqual({ data: [] })
  })
})

describe('figures', () => {
  it('numbers figures in document order and resolves references', () => {
    const md = '![a](data:image/png;base64,AA "First {#one}")\n\n```chart\n{"id":"two","caption":"Second","spec":{}}\n```\n\nSee @fig:two and @fig:missing.'
    const blocks = parseMarkdown(md)
    const { entries, byId } = numberFigures(blocks)
    expect(entries.map(e => e.label)).toEqual(['Figure 1', 'Figure 2'])
    expect(refLabel('two', byId)).toBe('Figure 2')
    expect(refLabel('missing', byId)).toBe('[missing figure: missing]')
    expect(referencedKeys(blocks).sort()).toEqual(['missing', 'two'])
  })

  it('does not resolve inherited object keys as figures', () => {
    const { byId } = numberFigures([])
    expect(refLabel('constructor', byId)).toBe('[missing figure: constructor]')
  })
})

describe('images', () => {
  it('reads PNG dimensions from the IHDR chunk', () => {
    const png = new Uint8Array(33)
    png.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
    const view = new DataView(png.buffer)
    view.setUint32(16, 640)
    view.setUint32(20, 480)
    expect(sniffImage(png)).toEqual({ type: 'png', width: 640, height: 480 })
  })

  it('rejects unknown formats', () => {
    expect(sniffImage(new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25]))).toBeNull()
  })

  it('round-trips data URLs', () => {
    const bytes = new Uint8Array([1, 2, 3, 250])
    const url = dataUrlFor('png', bytes)
    expect(url.startsWith('data:image/png;base64,')).toBe(true)
    expect(Array.from(decodeDataUrl(url)!.bytes)).toEqual([1, 2, 3, 250])
  })

  it('fits boxes without enlarging past natural size', () => {
    expect(fitBox(1800, 900, 450, 500)).toEqual({ width: 450, height: 225 })
    expect(fitBox(100, 50, 450, 500)).toEqual({ width: 100, height: 50 })
  })
})

describe('presets and layout', () => {
  it('falls back to the report preset for unknown ids', () => {
    expect(getPreset('nope').id).toBe('report')
  })

  it('uses landscape automatically only for wide figures on auto presets', () => {
    const lab = getPreset('lab-report')
    expect(resolveLayout(lab, false).landscape).toBe(false)
    const wide = resolveLayout(lab, hasWideFigure([{ width: 900, height: 400 }]))
    expect(wide.landscape).toBe(true)
    expect(wide.width).toBeGreaterThan(wide.height)
  })

  it('computes content box from margins', () => {
    const layout = resolveLayout(getPreset('report'), false)
    expect(layout.contentWidth).toBeCloseTo(595.28 - 112)
  })
})

describe('determinism', () => {
  it('serializes keys in sorted order', () => {
    expect(stableStringify({ b: 1, a: { d: 2, c: 3 } })).toBe('{"a":{"c":3,"d":2},"b":1}')
  })

  it('hashes deterministically', () => {
    expect(hash32('abc')).toBe(hash32('abc'))
    expect(hash32('abc')).not.toBe(hash32('abd'))
  })

  it('derives a fixed date from the artifact timestamp', () => {
    expect(deterministicDate('2026-03-01T10:00:00.000Z').toISOString()).toBe('2026-03-01T10:00:00.000Z')
    expect(deterministicDate('garbage').getTime()).toBe(0)
  })
})

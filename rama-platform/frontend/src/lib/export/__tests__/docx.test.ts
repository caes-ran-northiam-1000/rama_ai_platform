import { describe, expect, it } from 'vitest'
import JSZip from 'jszip'
import { prepareDocument } from '../prepare'
import { buildDocx } from '../docxRender'
import { getPreset } from '../presets'
import type { ChartRasterizer } from '../charts'

function fakePngDataUrl(width: number, height: number): string {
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
  '# Q3 review',
  '',
  'Revenue grew **strongly** and *steadily*, see [the report](https://example.com/report).',
  '',
  '- first point',
  '  - nested point',
  '- second point',
  '',
  '1. step one',
  '2. step two',
  '',
  '| Region | Revenue |',
  '| --- | ---: |',
  '| EMEA | 1.2M |',
  '| APAC | 0.8M |',
  '',
  `![Revenue by region](${fakePngDataUrl(1800, 900)} "Revenue by region {#rev}")`,
  '',
  '```chart',
  '{"id":"mix","caption":"Channel mix","spec":{"data":[{"type":"pie"}]}}',
  '```',
  '',
  'As shown in @fig:rev and @fig:mix.',
].join('\n')

async function docxParts(bytes: Uint8Array) {
  const zip = await JSZip.loadAsync(bytes)
  return {
    document: await zip.file('word/document.xml')!.async('string'),
    rels: await zip.file('word/_rels/document.xml.rels')!.async('string'),
    core: await zip.file('docProps/core.xml')!.async('string'),
    names: Object.keys(zip.files),
  }
}

describe('buildDocx', () => {
  it('writes real Word structures instead of raw markup', async () => {
    const doc = await prepareDocument({ title: 'Q3 review', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const bytes = await buildDocx(doc, getPreset('report'))
    const { document: xml, rels } = await docxParts(bytes)
    expect(xml).toContain('<w:tbl>')
    expect(xml).toContain('<w:drawing>')
    expect(xml).toContain('<w:b/>')
    expect(xml).toContain('<w:i/>')
    expect(rels).toContain('https://example.com/report')
    expect(xml).toContain('Figure 1')
    expect(xml).toContain('Figure 2')
    expect(xml).toContain('Channel mix')
    expect(xml).not.toContain('**strongly**')
    expect(xml).not.toContain('@fig:rev')
  })

  it('embeds each figure as a separate media part', async () => {
    const doc = await prepareDocument({ title: 'Q3 review', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const { names } = await docxParts(await buildDocx(doc, getPreset('report')))
    expect(names.filter(n => n.startsWith('word/media/')).length).toBe(2)
  })

  it('switches to landscape for wide figures on the lab-report preset', async () => {
    const doc = await prepareDocument({ title: 'Wide', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const { document: xml } = await docxParts(await buildDocx(doc, getPreset('lab-report')))
    const size = /<w:pgSz ([^>]*)\/>/.exec(xml)![1]
    const width = Number(/w:w="(\d+)"/.exec(size)![1])
    const height = Number(/w:h="(\d+)"/.exec(size)![1])
    expect(size).toContain('w:orient="landscape"')
    expect(width).toBeGreaterThan(height)
  })

  it('keeps portrait for the report preset', async () => {
    const doc = await prepareDocument({ title: 'P', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const { document: xml } = await docxParts(await buildDocx(doc, getPreset('report')))
    expect(xml).not.toContain('w:orient="landscape"')
  })

  it('sets document dates from the artifact timestamp for reproducible output', async () => {
    const doc = await prepareDocument({ title: 'Dates', markdown: '# Dates', updatedAt: '2026-03-01T10:00:00Z' })
    const { core } = await docxParts(await buildDocx(doc, getPreset('report')))
    expect(core).toContain('2026-03-01T10:00:00Z')
  })

  it('is byte-identical across two builds of the same input', async () => {
    const args = { title: 'Same', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer }
    const a = await buildDocx(await prepareDocument(args), getPreset('report'))
    const b = await buildDocx(await prepareDocument(args), getPreset('report'))
    expect(Buffer.from(a).equals(Buffer.from(b))).toBe(true)
  })

  it('writes a placeholder for a figure whose asset is missing', async () => {
    const doc = await prepareDocument({ title: 'Missing', markdown: '```chart\n{"spec":{}}\n```', updatedAt: '2026-03-01T10:00:00Z', rasterizer: null })
    const { document: xml } = await docxParts(await buildDocx(doc, getPreset('report')))
    expect(xml).toContain('Figure unavailable')
  })
})

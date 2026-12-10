import { describe, expect, it } from 'vitest'
import JSZip from 'jszip'
import { prepareDocument } from '../prepare'
import { buildPptx, buildSlideSpecs } from '../slides'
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

const bullets = (n: number) => Array.from({ length: n }, (_, i) => `- Point number ${i + 1}`).join('\n')

const MARKDOWN = [
  '# Board update',
  '',
  '## Revenue',
  '',
  'Revenue grew across every region this quarter.',
  '',
  bullets(7),
  '',
  `![Revenue by region](${pngDataUrl(1600, 900)} "Revenue by region {#rev}")`,
  '',
  '## Risks',
  '',
  '- Currency exposure in EMEA',
  '',
  '| Risk | Owner |',
  '| --- | --- |',
  '| Churn | Ops |',
  '',
  'Summary of @fig:rev for the board.',
].join('\n')

describe('buildSlideSpecs', () => {
  it('starts a section at each H2 and begins with a title slide', async () => {
    const doc = await prepareDocument({ title: 'Board update', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const specs = buildSlideSpecs(doc, getPreset('slide-summary'))
    expect(specs[0]).toEqual({ kind: 'title', title: 'Board update', subtitle: 'Slide summary' })
    const titles = specs.filter(s => s.kind !== 'title').map(s => s.title)
    expect(titles).toContain('Revenue')
    expect(titles).toContain('Risks')
  })

  it('splits long sections across continuation slides using the preset limit', async () => {
    const doc = await prepareDocument({ title: 'T', markdown: `## Long\n\n${bullets(9)}`, updatedAt: '2026-03-01T10:00:00Z' })
    const specs = buildSlideSpecs(doc, getPreset('slide-summary')) // 4 bullets per slide
    const bulletSlides = specs.filter(s => s.kind === 'bullets' && s.title.startsWith('Long'))
    expect(bulletSlides.map(s => s.kind === 'bullets' ? s.bullets.length : 0)).toEqual([4, 4, 1])
    expect(bulletSlides[1].title).toBe('Long (cont.)')
  })

  it('gives each embedded figure its own slide with its label', async () => {
    const doc = await prepareDocument({ title: 'T', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const figures = buildSlideSpecs(doc, getPreset('report')).filter(s => s.kind === 'figure')
    expect(figures).toHaveLength(1)
    expect(figures[0]).toMatchObject({ kind: 'figure', figure: { label: 'Figure 1' } })
  })

  it('keeps nested list items one level deeper than their parents', async () => {
    const doc = await prepareDocument({ title: 'T', markdown: '## Plan\n\n- outer\n  - inner', updatedAt: '2026-03-01T10:00:00Z' })
    const bulletSlide = buildSlideSpecs(doc, getPreset('report')).find(s => s.kind === 'bullets' && s.title === 'Plan')
    expect(bulletSlide).toMatchObject({ bullets: [{ text: 'outer', level: 0 }, { text: 'inner', level: 1 }] })
  })

  it('turns table rows into labelled bullets', async () => {
    const doc = await prepareDocument({ title: 'T', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const specs = buildSlideSpecs(doc, getPreset('report'))
    const flat = JSON.stringify(specs)
    expect(flat).toContain('Risk: Churn, Owner: Ops')
    expect(flat).toContain('Summary of Figure 1 for the board.')
  })
})

describe('buildPptx', () => {
  it('writes one PowerPoint slide per spec and embeds the figure image', async () => {
    const doc = await prepareDocument({ title: 'Board update', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const expected = buildSlideSpecs(doc, getPreset('slide-summary')).length
    const zip = await JSZip.loadAsync(await buildPptx(doc, getPreset('slide-summary')))
    const slides = Object.keys(zip.files).filter(n => /^ppt\/slides\/slide\d+\.xml$/.test(n))
    expect(slides).toHaveLength(expected)
    expect(Object.keys(zip.files).some(n => n.startsWith('ppt/media/'))).toBe(true)
  })

  it('is byte-identical across two builds of the same input', async () => {
    const args = { title: 'Board update', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer }
    const a = await buildPptx(await prepareDocument(args), getPreset('report'))
    const b = await buildPptx(await prepareDocument(args), getPreset('report'))
    expect(Buffer.from(a).equals(Buffer.from(b))).toBe(true)
  })
})

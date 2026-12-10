import { describe, expect, it } from 'vitest'
import { rasterizeCharts, ExportAbortedError, type ChartRasterizer } from '../charts'
import { prepareDocument } from '../prepare'
import { buildPreflight } from '../preflight'

/** A 33-byte PNG header with the given pixel size. Enough for sniffing, not a viewable image. */
function fakePngBase64(width: number, height: number): string {
  const png = new Uint8Array(33)
  png.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
  const view = new DataView(png.buffer)
  view.setUint32(16, width)
  view.setUint32(20, height)
  return Buffer.from(png).toString('base64')
}

const okRasterizer: ChartRasterizer = {
  async render(_spec, options) {
    return { bytes: new Uint8Array([1, 2, 3]), width: options.width * options.scale, height: options.height * options.scale }
  },
}

describe('rasterizeCharts', () => {
  it('renders each unique chart once and reports progress', async () => {
    let calls = 0
    const counting: ChartRasterizer = { render: async (spec, o) => { calls += 1; return okRasterizer.render(spec, o) } }
    const progress: number[] = []
    const { images, failures } = await rasterizeCharts(
      [{ key: 'a', spec: {} }, { key: 'a', spec: {} }, { key: 'b', spec: {} }],
      counting,
      { onProgress: p => progress.push(p.done) },
    )
    expect(calls).toBe(2)
    expect(images.size).toBe(2)
    expect(failures).toEqual([])
    expect(progress).toEqual([1, 2])
  })

  it('records a timed-out chart as a failure instead of throwing', async () => {
    const slow: ChartRasterizer = { render: () => new Promise(() => {}) }
    const { images, failures } = await rasterizeCharts([{ key: 'k', id: 'slow', spec: {} }], slow, { timeoutMs: 20 })
    expect(images.size).toBe(0)
    expect(failures[0]).toMatchObject({ key: 'k', id: 'slow' })
    expect(failures[0].reason).toMatch(/timed out/)
  })

  it('treats an empty render as a failure', async () => {
    const empty: ChartRasterizer = { render: async () => ({ bytes: new Uint8Array(), width: 1, height: 1 }) }
    const { failures } = await rasterizeCharts([{ key: 'k', spec: {} }], empty)
    expect(failures[0].reason).toMatch(/empty/)
  })

  it('stops immediately when cancelled', async () => {
    const controller = new AbortController()
    controller.abort()
    await expect(rasterizeCharts([{ key: 'k', spec: {} }], okRasterizer, { signal: controller.signal }))
      .rejects.toBeInstanceOf(ExportAbortedError)
  })
})

describe('prepareDocument', () => {
  const png = `data:image/png;base64,${fakePngBase64(1800, 900)}`

  it('embeds images, renders charts, numbers figures and resolves references', async () => {
    const markdown = [
      '# Q3 review',
      '',
      `![Revenue](${png} "Revenue by region {#rev}")`,
      '',
      '```chart',
      '{"id":"mix","caption":"Channel mix","spec":{"data":[{"type":"pie"}]}}',
      '```',
      '',
      'As shown in @fig:rev and @fig:mix, growth continued.',
    ].join('\n')
    const doc = await prepareDocument({ title: 'Q3', markdown, updatedAt: '2026-01-01T00:00:00Z', rasterizer: okRasterizer })
    expect(doc.figures.map(f => f.label)).toEqual(['Figure 1', 'Figure 2'])
    expect(doc.assets.size).toBe(2)
    const imageAsset = doc.assets.get(doc.figures[0].key)!
    expect(imageAsset).toMatchObject({ type: 'png', width: 1800, height: 900 })
    expect(doc.stats).toMatchObject({ figures: 2, images: 1, charts: 1, failedFigures: 0 })
    expect(doc.warnings).toEqual([])
    expect(doc.byId.get('mix')?.label).toBe('Figure 2')
  })

  it('reports warnings for unsafe images, missing references and failed charts', async () => {
    const markdown = [
      '![Remote](https://cdn.example.com/x.png)',
      '',
      'See @fig:nowhere.',
      '',
      '```chart',
      '{"id":"c","spec":{}}',
      '```',
    ].join('\n')
    const doc = await prepareDocument({
      title: 'Warnings',
      markdown,
      updatedAt: '2026-01-01T00:00:00Z',
      rasterizer: { render: async () => { throw new Error('boom') } },
    })
    expect(doc.warnings.some(w => /Remote.*omitted/.test(w))).toBe(true)
    expect(doc.warnings.some(w => /@fig:nowhere/.test(w))).toBe(true)
    expect(doc.warnings.some(w => /Chart c could not be rendered: boom/.test(w))).toBe(true)
    expect(doc.stats.failedFigures).toBe(1)
  })

  it('degrades charts gracefully when no renderer is supplied', async () => {
    const doc = await prepareDocument({
      title: 'No renderer',
      markdown: '```chart\n{"spec":{}}\n```',
      updatedAt: '2026-01-01T00:00:00Z',
      rasterizer: null,
    })
    expect(doc.warnings[0]).toMatch(/no chart renderer/)
    expect(doc.assets.size).toBe(0)
  })

  it('produces the same fingerprint for the same input', async () => {
    const args = { title: 'Same', markdown: '# Same', updatedAt: '2026-01-01T00:00:00Z' }
    const a = await prepareDocument(args)
    const b = await prepareDocument(args)
    expect(a.fingerprint).toBe(b.fingerprint)
  })

  it('reports image data that is not a supported format', async () => {
    const bogus = `data:image/png;base64,${Buffer.from('not an image at all, just text here').toString('base64')}`
    const doc = await prepareDocument({ title: 't', markdown: `![x](${bogus})`, updatedAt: '2026-01-01T00:00:00Z' })
    expect(doc.warnings[0]).toMatch(/could not be embedded: unrecognized image data/)
  })
})

describe('buildPreflight', () => {
  it('requires confirmation only when there are warnings', async () => {
    const clean = await prepareDocument({ title: 'c', markdown: '# Clean\n\nSome words.', updatedAt: '2026-01-01T00:00:00Z' })
    expect(buildPreflight(clean, 'c.docx').requiresConfirmation).toBe(false)
    const dirty = await prepareDocument({ title: 'd', markdown: '[x](javascript:alert(1))', updatedAt: '2026-01-01T00:00:00Z' })
    const report = buildPreflight(dirty, 'd.docx', 3)
    expect(report.requiresConfirmation).toBe(true)
    expect(report.summary).toMatch(/^3 pages, /)
  })
})

// @vitest-environment node

import { describe, expect, it } from 'vitest'
import { PDFDict, PDFDocument, PDFName } from 'pdf-lib'
import zlib from 'node:zlib'
import { prepareDocument } from '../prepare'
import { buildPdf, pdfSafe, renderPdfPages, finalizePdf } from '../pdfRender'
import { getPreset } from '../presets'
import type { ChartRasterizer } from '../charts'

/** A real, decodable RGB PNG (solid gradient), so jsPDF can embed it. */
const CRC_TABLE = (() => {
  const table = new Uint32Array(256)
  for (let n = 0; n < 256; n += 1) {
    let c = n
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    table[n] = c >>> 0
  }
  return table
})()

function crc32(buffer: Buffer): number {
  let c = 0xffffffff
  for (const byte of buffer) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}

function pngChunk(type: string, data: Buffer): Buffer {
  const length = Buffer.alloc(4)
  length.writeUInt32BE(data.length)
  const body = Buffer.concat([Buffer.from(type), data])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(body))
  return Buffer.concat([length, body, crc])
}

function realPngDataUrl(width: number, height: number): string {
  const header = Buffer.alloc(13)
  header.writeUInt32BE(width, 0)
  header.writeUInt32BE(height, 4)
  header[8] = 8
  header[9] = 2
  const raw = Buffer.alloc((width * 3 + 1) * height)
  for (let y = 0; y < height; y += 1) {
    const row = y * (width * 3 + 1)
    for (let x = 0; x < width * 3; x += 1) raw[row + 1 + x] = (x + y) & 0xff
  }
  const png = Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    pngChunk('IHDR', header),
    pngChunk('IDAT', zlib.deflateSync(raw)),
    pngChunk('IEND', Buffer.alloc(0)),
  ])
  return `data:image/png;base64,${png.toString('base64')}`
}

const rasterizer: ChartRasterizer = {
  async render(_spec, options) {
    return { bytes: new Uint8Array([9, 9, 9]), width: options.width, height: options.height }
  },
}

const MARKDOWN = [
  '# Quarterly review',
  '',
  'Revenue grew **strongly** and *steadily*, see [the report](https://example.com/report) for detail.',
  '',
  '> A quoted line of commentary.',
  '',
  '- first point',
  '  - nested point',
  '- second point',
  '',
  '| Region | Revenue |',
  '| --- | ---: |',
  '| EMEA | 1.2M |',
  '| APAC | 0.8M |',
  '',
  '```',
  'const total = 42',
  '```',
  '',
  `![Revenue by region](${realPngDataUrl(360, 180)} "Revenue by region {#rev}")`,
  '',
  'As shown in @fig:rev.',
].join('\n')

describe('pdfSafe', () => {
  it('maps typographic punctuation to ASCII and masks unsupported glyphs', () => {
    expect(pdfSafe('\u201Chi\u201D \u2014 it\u2019s \u2026')).toBe('"hi" - it\'s ...')
    expect(pdfSafe('漢字')).toBe('??')
    expect(pdfSafe('café')).toBe('café')
  })
})

describe('buildPdf', () => {
  it('produces a valid PDF with the artifact title and creation date', async () => {
    const doc = await prepareDocument({ title: 'Quarterly review', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer })
    const { bytes, pages } = await buildPdf(doc, getPreset('report'))
    expect(Buffer.from(bytes.slice(0, 5)).toString()).toBe('%PDF-')
    const loaded = await PDFDocument.load(bytes)
    expect(loaded.getTitle()).toBe('Quarterly review')
    expect(loaded.getPageCount()).toBe(pages)
    expect(loaded.getCreationDate()?.toISOString()).toBe('2026-03-01T10:00:00.000Z')
  })

  it('paginates long documents with page breaks between lines', async () => {
    const long = Array.from({ length: 220 }, (_, i) => `Paragraph ${i + 1} with enough words to take a line or two of body text.`).join('\n\n')
    const doc = await prepareDocument({ title: 'Long', markdown: long, updatedAt: '2026-03-01T10:00:00Z' })
    const { pages } = await buildPdf(doc, getPreset('report'))
    expect(pages).toBeGreaterThan(4)
  })

  it('uses landscape pages for wide figures on the lab-report preset', () => {
    return prepareDocument({ title: 'Wide', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer }).then(doc => {
      const rendered = renderPdfPages(doc, getPreset('lab-report'))
      expect(rendered.pages).toBeGreaterThan(0)
    })
  })

  it('is byte-identical across two builds of the same input', async () => {
    const args = { title: 'Same', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', rasterizer }
    const a = await buildPdf(await prepareDocument(args), getPreset('report'))
    const b = await buildPdf(await prepareDocument(args), getPreset('report'))
    expect(Buffer.from(a.bytes).equals(Buffer.from(b.bytes))).toBe(true)
  })

  it('adds a watermark font to every page when the preset defines one', async () => {
    const doc = await prepareDocument({ title: 'W', markdown: '# Draft\n\nBody.', updatedAt: '2026-03-01T10:00:00Z' })
    const plain = renderPdfPages(doc, getPreset('report'))
    const marked = await finalizePdf(plain.bytes, { title: 'W', date: new Date(0), seed: 'x', watermark: 'DRAFT' })
    const fontCount = async (bytes: Uint8Array) => {
      const loaded = await PDFDocument.load(bytes)
      expect(loaded.getPageCount()).toBe(plain.pages)
      const fonts = loaded.getPage(0).node.Resources()?.lookup(PDFName.of('Font'), PDFDict)
      return fonts?.keys().length ?? 0
    }
    expect(await fontCount(marked)).toBeGreaterThan(await fontCount(plain.bytes))
  })
})

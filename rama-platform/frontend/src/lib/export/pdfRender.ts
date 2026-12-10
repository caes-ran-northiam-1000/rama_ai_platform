import { jsPDF } from 'jspdf'
import { PDFDocument, StandardFonts, degrees, rgb } from 'pdf-lib'
import type { Block, Inline } from './model'
import type { PreparedDocument, FigureAsset } from './prepare'
import { figureKey, refLabel, type FigureEntry } from './figures'
import { dataUrlFor, fitBox } from './images'
import { deterministicDate, hashHex } from './determinism'
import { hasWideFigure, resolveLayout, type ExportPreset, type PageLayout } from './presets'

type Family = 'times' | 'helvetica' | 'courier'
type FontStyle = 'normal' | 'bold' | 'italic' | 'bolditalic'
type RGB = [number, number, number]

interface Run {
  text: string
  family: Family
  style: FontStyle
  size: number
  color: RGB
  href?: string
}

interface Token {
  text: string
  run: Run
  space: boolean
  width: number
}

const INK: RGB = [34, 34, 34]
const MUTED: RGB = [120, 120, 120]
const CODE_FILL: RGB = [243, 244, 246]
const HEADER_FILL: RGB = [232, 238, 245]
const LINE_GREY: RGB = [187, 187, 187]
const WARNING: RGB = [154, 52, 18]
const LINK: RGB = [17, 85, 204]

export function hexToRgb(hex: string): RGB {
  const value = hex.replace('#', '')
  const n = parseInt(value.length === 3 ? value.split('').map(c => c + c).join('') : value, 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

/**
 * The built-in PDF fonts cover WinAnsi (Latin-1 plus a few punctuation marks).
 * Typographic punctuation is mapped to ASCII equivalents and anything else
 * outside that set is replaced with "?", so no glyph is silently corrupted.
 */
export function pdfSafe(text: string): string {
  return text
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201C\u201D]/g, '"')
    .replace(/[\u2013\u2014]/g, '-')
    .replace(/\u2026/g, '...')
    .replace(/[^\t\n\r\x20-\x7e\u00a0-\u00ff]/g, '?')
}

const FAMILY_FOR: Record<'serif' | 'sans', Family> = { serif: 'times', sans: 'helvetica' }
const HEADING_SIZE: Record<number, number> = { 1: 20, 2: 16, 3: 13, 4: 12, 5: 11, 6: 11 }

class PdfLayout {
  readonly pdf: jsPDF
  private y: number
  private readonly bodyFamily: Family
  private readonly bodySize: number
  private readonly accent: RGB
  /** Shared across the walk so each figure consumes the next numbered entry. */
  private readonly figureCursor = { figure: 0 }

  constructor(
    private readonly doc: PreparedDocument,
    private readonly preset: ExportPreset,
    private readonly layout: PageLayout,
  ) {
    this.pdf = new jsPDF({
      unit: 'pt',
      format: [layout.width, layout.height],
      orientation: layout.landscape ? 'landscape' : 'portrait',
      compress: true,
    })
    this.bodyFamily = FAMILY_FOR[preset.font]
    this.bodySize = preset.bodySize
    this.accent = hexToRgb(preset.accent)
    this.y = layout.margins.top
  }

  private get left(): number {
    return this.layout.margins.left
  }

  private get right(): number {
    return this.layout.width - this.layout.margins.right
  }

  private ensure(height: number): void {
    if (this.y + height > this.layout.height - this.layout.margins.bottom) {
      this.pdf.addPage()
      this.y = this.layout.margins.top
    }
  }

  private base(overrides: Partial<Run> = {}): Run {
    return { text: '', family: this.bodyFamily, style: 'normal', size: this.bodySize, color: INK, ...overrides }
  }

  runsFrom(inlines: Inline[], base: Partial<Run> = {}): Run[] {
    const out: Run[] = []
    for (const inline of inlines) {
      switch (inline.kind) {
        case 'text':
          out.push({ ...this.base(base), text: pdfSafe(inline.text) })
          break
        case 'code':
          out.push({ ...this.base(base), family: 'courier', text: pdfSafe(inline.text), size: this.bodySize - 1 })
          break
        case 'strong':
          out.push(...this.runsFrom(inline.children, { ...base, style: boldOf(base.style) }))
          break
        case 'em':
          out.push(...this.runsFrom(inline.children, { ...base, style: italicOf(base.style) }))
          break
        case 'link':
          out.push(...this.runsFrom(inline.children, { ...base, color: LINK, href: inline.href }))
          break
        case 'ref':
          out.push({ ...this.base(base), style: boldOf(base.style), text: refLabel(inline.key, this.doc.byId) })
          break
        case 'break':
          out.push({ ...this.base(base), text: ' ' })
          break
      }
    }
    return out
  }

  /** Splits runs into word and whitespace tokens with measured widths. */
  private tokenize(runs: Run[]): Token[] {
    const tokens: Token[] = []
    for (const run of runs) {
      for (const part of run.text.split(/(\s+)/)) {
        if (!part) continue
        const space = /^\s+$/.test(part)
        const text = space ? ' ' : part
        this.setRun(run)
        tokens.push({ text, run, space, width: this.pdf.getTextWidth(text) })
      }
    }
    return tokens
  }

  private setRun(run: Run): void {
    this.pdf.setFont(run.family, run.style)
    this.pdf.setFontSize(run.size)
    this.pdf.setTextColor(run.color[0], run.color[1], run.color[2])
  }

  /** Greedy word wrap. Whitespace between words on the same line is kept; breaks drop it. */
  private wrap(tokens: Token[], maxWidth: number): Token[][] {
    const lines: Token[][] = []
    let line: Token[] = []
    let width = 0
    let pending: Token | null = null
    for (const token of tokens) {
      if (token.space) {
        pending = token
        continue
      }
      const gap = line.length && pending ? pending.width : 0
      if (line.length && width + gap + token.width > maxWidth) {
        lines.push(line)
        line = []
        width = 0
      } else if (gap && pending) {
        line.push(pending)
        width += gap
      }
      pending = null
      line.push(token)
      width += token.width
    }
    if (line.length) lines.push(line)
    return lines
  }

  /** Draws wrapped runs starting at the cursor, breaking pages between lines. */
  paragraph(
    runs: Run[],
    options: {
      x: number
      width: number
      align?: 'left' | 'center' | 'right'
      marker?: { text?: string; circle?: boolean }
      quoteBar?: boolean
      spaceAfter?: number
    },
  ): void {
    const tokens = this.tokenize(runs)
    const lines = this.wrap(tokens, options.width)
    lines.forEach((line, index) => {
      const size = Math.max(...line.map(t => t.run.size), this.bodySize)
      const height = size * 1.45
      this.ensure(height)
      const top = this.y
      const baseline = top + size
      const lineWidth = line.reduce((sum, t) => sum + t.width, 0)
      let x = options.x
      if (options.align === 'center') x = options.x + (options.width - lineWidth) / 2
      if (options.align === 'right') x = options.x + options.width - lineWidth

      if (index === 0 && options.marker) {
        if (options.marker.circle) {
          this.pdf.setFillColor(INK[0], INK[1], INK[2])
          this.pdf.circle(options.x - 9, baseline - size * 0.32, 1.8, 'F')
        } else if (options.marker.text) {
          this.setRun(this.base({ size }))
          this.pdf.text(options.marker.text, options.x - 6 - this.pdf.getTextWidth(options.marker.text), baseline)
        }
      }
      if (options.quoteBar) {
        this.pdf.setDrawColor(LINE_GREY[0], LINE_GREY[1], LINE_GREY[2])
        this.pdf.setLineWidth(1.5)
        this.pdf.line(options.x - 8, top, options.x - 8, top + height)
      }

      for (const token of line) {
        this.setRun(token.run)
        if (!token.space) {
          if (token.run.href) {
            this.pdf.textWithLink(token.text, x, baseline, { url: token.run.href })
            this.pdf.setDrawColor(token.run.color[0], token.run.color[1], token.run.color[2])
            this.pdf.setLineWidth(0.5)
            this.pdf.line(x, baseline + 1.2, x + token.width, baseline + 1.2)
          } else {
            this.pdf.text(token.text, x, baseline)
          }
        }
        x += token.width
      }
      this.y = top + height
    })
    this.y += options.spaceAfter ?? 0
  }

  heading(block: Extract<Block, { kind: 'heading' }>): void {
    this.y += 8
    this.paragraph(this.runsFrom(block.children, { style: 'bold', size: HEADING_SIZE[block.level], color: this.accent }), {
      x: this.left,
      width: this.layout.contentWidth,
      spaceAfter: 6,
    })
  }

  list(block: Extract<Block, { kind: 'list' }>, depth: number, context: { indent: number; style: Partial<Run> }): void {
    const indent = context.indent + 18
    block.items.forEach((item, index) => {
      let markerUsed = false
      for (const inner of item) {
        if (inner.kind === 'list') {
          this.list(inner, depth + 1, { indent: indent + 14, style: context.style })
          continue
        }
        if (inner.kind === 'paragraph' && !markerUsed) {
          markerUsed = true
          const marker = block.ordered ? { text: `${index + 1}.` } : { circle: true }
          this.paragraph(this.runsFrom(inner.children, context.style), {
            x: this.left + indent,
            width: this.layout.contentWidth - indent,
            marker,
            spaceAfter: 3,
          })
          continue
        }
        this.block(inner, { indent: indent, style: context.style })
      }
    })
    this.y += 3
  }

  code(text: string, context: { indent: number }): void {
    const width = this.layout.contentWidth - context.indent
    for (const sourceLine of text.split('\n')) {
      this.pdf.setFont('courier', 'normal')
      this.pdf.setFontSize(this.bodySize - 1.5)
      const parts = this.pdf.splitTextToSize(pdfSafe(sourceLine) || ' ', width - 10) as string[]
      for (const part of parts) {
        const height = (this.bodySize - 1.5) * 1.5
        this.ensure(height)
        this.pdf.setFillColor(CODE_FILL[0], CODE_FILL[1], CODE_FILL[2])
        this.pdf.rect(this.left + context.indent, this.y, width, height, 'F')
        this.pdf.setTextColor(INK[0], INK[1], INK[2])
        this.pdf.text(part, this.left + context.indent + 5, this.y + height * 0.72)
        this.y += height
      }
    }
    this.y += 8
  }

  table(block: Extract<Block, { kind: 'table' }>): void {
    const columns = block.header.length || 1
    const weights = Array.from({ length: columns }, (_, col) => {
      const longest = [block.header[col], ...block.rows.map(row => row[col])]
        .map(cell => (cell ?? []).reduce((n, inline) => n + this.plainLength(inline), 0))
        .reduce((max, n) => Math.max(max, n), 0)
      return Math.max(6, Math.min(40, longest))
    })
    const totalWeight = weights.reduce((a, b) => a + b, 0)
    const colWidths = weights.map(w => (w / totalWeight) * this.layout.contentWidth)
    const pad = 4
    const cellSize = this.bodySize - 0.5

    const drawRow = (cells: Inline[][], header: boolean) => {
      const built = cells.map((cell, col) => {
        const runs = this.runsFrom(cell, header ? { style: 'bold', size: cellSize } : { size: cellSize })
        return this.wrap(this.tokenize(runs), colWidths[col] - pad * 2)
      })
      const lineCount = Math.max(1, ...built.map(lines => lines.length))
      const rowHeight = lineCount * cellSize * 1.4 + pad * 2
      this.ensure(rowHeight)
      let x = this.left
      built.forEach((lines, col) => {
        if (header) {
          this.pdf.setFillColor(HEADER_FILL[0], HEADER_FILL[1], HEADER_FILL[2])
          this.pdf.rect(x, this.y, colWidths[col], rowHeight, 'F')
        }
        this.pdf.setDrawColor(LINE_GREY[0], LINE_GREY[1], LINE_GREY[2])
        this.pdf.setLineWidth(0.5)
        this.pdf.rect(x, this.y, colWidths[col], rowHeight, 'S')
        lines.forEach((line, lineIndex) => {
          let tx = x + pad
          const align = block.align[col]
          const lineWidth = line.reduce((sum, t) => sum + t.width, 0)
          if (align === 'center') tx = x + (colWidths[col] - lineWidth) / 2
          if (align === 'right') tx = x + colWidths[col] - pad - lineWidth
          const baseline = this.y + pad + (lineIndex + 1) * cellSize * 1.4 - cellSize * 0.3
          for (const token of line) {
            this.setRun(token.run)
            if (!token.space) this.pdf.text(token.text, tx, baseline)
            tx += token.width
          }
        })
        x += colWidths[col]
      })
      this.y += rowHeight
    }

    drawRow(block.header, true)
    for (const row of block.rows) drawRow(row, false)
    this.y += 10
  }

  private plainLength(inline: Inline): number {
    switch (inline.kind) {
      case 'text':
      case 'code':
        return inline.text.length
      case 'ref':
        return 10
      case 'break':
        return 1
      default:
        return inline.children.reduce((n, child) => n + this.plainLength(child), 0)
    }
  }

  figure(block: Extract<Block, { kind: 'image' | 'chart' }>, cursor: { figure: number }, context: { indent: number }): void {
    const entry: FigureEntry | undefined = this.doc.figures[cursor.figure]
    cursor.figure += 1
    const asset: FigureAsset | undefined = this.doc.assets.get(figureKey(block))
    const width = this.layout.contentWidth - context.indent
    if (!asset) {
      const alt = block.kind === 'image' ? block.alt : block.caption ?? ''
      this.paragraph(this.runsFrom([{ kind: 'text', text: `[Figure unavailable: ${alt || 'untitled'}]` }], { style: 'italic', color: WARNING }), {
        x: this.left + context.indent,
        width,
        spaceAfter: 6,
      })
      return
    }
    const box = fitBox(asset.width, asset.height, width, this.layout.contentHeight * 0.7)
    this.ensure(box.height + 40)
    const x = this.left + context.indent + (width - box.width) / 2
    this.pdf.addImage(dataUrlFor(asset.type, asset.bytes), asset.type === 'jpg' ? 'JPEG' : asset.type.toUpperCase(), x, this.y, box.width, box.height)
    this.y += box.height + 6
    const label = entry?.label ?? 'Figure'
    const captionRuns: Run[] = [
      { ...this.base({ size: this.bodySize - 1 }), style: 'bold', text: label },
    ]
    if (entry?.caption) captionRuns.push({ ...this.base({ size: this.bodySize - 1 }), style: 'italic', text: `: ${pdfSafe(entry.caption)}` })
    this.paragraph(captionRuns, { x: this.left + context.indent, width, align: 'center', spaceAfter: 12 })
  }

  rule(): void {
    this.ensure(12)
    this.pdf.setDrawColor(LINE_GREY[0], LINE_GREY[1], LINE_GREY[2])
    this.pdf.setLineWidth(0.6)
    this.pdf.line(this.left, this.y + 2, this.right, this.y + 2)
    this.y += 12
  }

  block(block: Block, context: { indent: number; style: Partial<Run> }): void {
    switch (block.kind) {
      case 'heading':
        this.heading(block)
        break
      case 'paragraph':
        this.paragraph(this.runsFrom(block.children, context.style), {
          x: this.left + context.indent,
          width: this.layout.contentWidth - context.indent,
          spaceAfter: 6,
        })
        break
      case 'list':
        this.list(block, 0, context)
        break
      case 'quote':
        for (const inner of block.blocks) {
          if (inner.kind === 'paragraph') {
            this.paragraph(this.runsFrom(inner.children, { ...context.style, style: 'italic', color: MUTED }), {
              x: this.left + context.indent + 16,
              width: this.layout.contentWidth - context.indent - 16,
              quoteBar: true,
              spaceAfter: 6,
            })
          } else {
            this.block(inner, { indent: context.indent + 16, style: { ...context.style, style: 'italic', color: MUTED } })
          }
        }
        break
      case 'code':
        this.code(block.text, context)
        break
      case 'table':
        this.table(block)
        break
      case 'rule':
        this.rule()
        break
      case 'image':
      case 'chart':
        this.figure(block, this.figureCursor, context)
        break
    }
  }

  decorate(title: string): void {
    const total = this.pdf.getNumberOfPages()
    const header = this.preset.header ?? title
    for (let page = 1; page <= total; page += 1) {
      this.pdf.setPage(page)
      this.pdf.setFont(this.bodyFamily, 'normal')
      this.pdf.setFontSize(8)
      this.pdf.setTextColor(MUTED[0], MUTED[1], MUTED[2])
      if (this.preset.logoDataUrl) {
        const logoFormat = this.preset.logoDataUrl.startsWith('data:image/jpeg') ? 'JPEG' : 'PNG'
        this.pdf.addImage(this.preset.logoDataUrl, logoFormat, this.left, this.layout.margins.top * 0.35, 22, 22)
      }
      const headerText = this.preset.watermark ? `${header} · ${this.preset.watermark}` : header
      this.pdf.text(pdfSafe(headerText), this.layout.width - this.layout.margins.right, this.layout.margins.top * 0.55, { align: 'right' })
      const footer = this.preset.footer ? `${pdfSafe(this.preset.footer)}  ·  ` : ''
      this.pdf.text(`${footer}Page ${page} of ${total}`, this.layout.width / 2, this.layout.height - this.layout.margins.bottom * 0.5, { align: 'center' })
    }
  }

  get document(): jsPDF {
    return this.pdf
  }
}

function boldOf(style: FontStyle | undefined): FontStyle {
  return style === 'italic' || style === 'bolditalic' ? 'bolditalic' : 'bold'
}

function italicOf(style: FontStyle | undefined): FontStyle {
  return style === 'bold' || style === 'bolditalic' ? 'bolditalic' : 'italic'
}

/** Lays out the document as a paginated PDF with real fonts, margins, tables and figures. */
export function renderPdfPages(doc: PreparedDocument, preset: ExportPreset): { bytes: Uint8Array; pages: number } {
  const layout = resolveLayout(preset, hasWideFigure([...doc.assets.values()]))
  const writer = new PdfLayout(doc, preset, layout)
  for (const block of doc.blocks) writer.block(block, { indent: 0, style: {} })
  writer.decorate(doc.title)
  const pdf = writer.document
  pdf.setProperties({ title: doc.title, subject: preset.label, author: 'Rama', creator: 'Rama Canvas' })
  pdf.setCreationDate(deterministicDate(doc.updatedAt))
  const pages = pdf.getNumberOfPages()
  return { bytes: new Uint8Array(pdf.output('arraybuffer')), pages }
}

/**
 * Post-processing with pdf-lib: a fixed creation and modification date (so the
 * same artifact yields the same file) and an optional diagonal watermark.
 */
/**
 * Replaces the random hex document identifiers in the trailer with values
 * derived from a seed. Each replacement has the same length as the original,
 * so byte offsets (and the xref table) stay valid.
 */
export function stabilizePdfId(bytes: Uint8Array, seed: string): Uint8Array {
  const text = Buffer.from(bytes).toString('latin1')
  const hexFor = (length: number): string => {
    let out = ''
    for (let round = 0; out.length < length; round += 1) out += hashHex(`${seed}\u0000${round}`)
    return out.slice(0, length)
  }
  const stabilized = text.replace(/\/ID\s*\[[^\]]*\]/g, match =>
    match.replace(/<([0-9a-fA-F]+)>/g, (_, hex: string) => `<${hexFor(hex.length)}>`),
  )
  return Buffer.from(stabilized, 'latin1')
}

export async function finalizePdf(bytes: Uint8Array, options: { title: string; date: Date; seed: string; watermark?: string }): Promise<Uint8Array> {
  const pdf = await PDFDocument.load(bytes, { updateMetadata: false })
  pdf.setTitle(options.title)
  pdf.setCreator('Rama Canvas')
  pdf.setProducer('Rama Canvas export')
  pdf.setCreationDate(options.date)
  pdf.setModificationDate(options.date)
  if (options.watermark) {
    const font = await pdf.embedFont(StandardFonts.HelveticaBold)
    const text = pdfSafe(options.watermark)
    for (const page of pdf.getPages()) {
      const { width, height } = page.getSize()
      const size = Math.min(width, height) / 6
      page.drawText(text, {
        x: width * 0.2,
        y: height * 0.35,
        size,
        font,
        color: rgb(0.8, 0.8, 0.8),
        opacity: 0.45,
        rotate: degrees(-30),
      })
    }
  }
  const saved = await pdf.save({ useObjectStreams: true })
  return stabilizePdfId(saved, options.seed)
}

export async function buildPdf(doc: PreparedDocument, preset: ExportPreset): Promise<{ bytes: Uint8Array; pages: number }> {
  const rendered = renderPdfPages(doc, preset)
  const bytes = await finalizePdf(rendered.bytes, {
    title: doc.title,
    date: deterministicDate(doc.updatedAt),
    seed: doc.fingerprint,
    watermark: preset.watermark,
  })
  return { bytes, pages: rendered.pages }
}


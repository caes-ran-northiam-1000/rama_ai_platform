import {
  AlignmentType,
  BorderStyle,
  Document,
  ExternalHyperlink,
  Footer,
  Header,
  HeadingLevel,
  ImageRun,
  LevelFormat,
  Packer,
  PageNumber,
  PageOrientation,
  Paragraph,
  ShadingType,
  Table,
  TableCell,
  TableRow,
  TextRun,
  WidthType,
} from 'docx'
import JSZip from 'jszip'
import type { Align, Block, Inline } from './model'
import type { PreparedDocument } from './prepare'
import { figureCaption, figureKey, refLabel, type FigureEntry } from './figures'
import { base64ToBytes, fitBox } from './images'
import { deterministicDate } from './determinism'
import { hasWideFigure, ptToTwips, resolveLayout, PAGE_SIZES, type ExportPreset, type PageLayout } from './presets'

const MONO = 'Consolas'
const ACCENT_TINT = 'E8EEF5'
const HEADINGS = [
  HeadingLevel.HEADING_1,
  HeadingLevel.HEADING_2,
  HeadingLevel.HEADING_3,
  HeadingLevel.HEADING_4,
  HeadingLevel.HEADING_5,
  HeadingLevel.HEADING_6,
]

interface Style {
  bold?: boolean
  italics?: boolean
  code?: boolean
  color?: string
  size?: number
}

/** Points to pixels at 96 DPI, which docx uses for image transformations. */
const ptToPx = (points: number): number => Math.round((points * 96) / 72)

function alignOf(align: Align | undefined): (typeof AlignmentType)[keyof typeof AlignmentType] {
  if (align === 'center') return AlignmentType.CENTER
  if (align === 'right') return AlignmentType.RIGHT
  return AlignmentType.LEFT
}

interface BlockContext {
  indent: number
  style: Style
}

/**
 * Converts the document model to docx elements. Figures are matched to their
 * entries by walking blocks in the same order used when numbering them.
 */
class DocxBuilder {
  private figureCursor = 0
  private listInstance = 0

  constructor(
    private readonly doc: PreparedDocument,
    private readonly preset: ExportPreset,
    private readonly layout: PageLayout,
  ) {
  }

  runs(inlines: Inline[], style: Style = {}): (TextRun | ExternalHyperlink)[] {
    const out: (TextRun | ExternalHyperlink)[] = []
    for (const inline of inlines) {
      switch (inline.kind) {
        case 'text':
          out.push(this.text(inline.text, style))
          break
        case 'strong':
          out.push(...this.runs(inline.children, { ...style, bold: true }))
          break
        case 'em':
          out.push(...this.runs(inline.children, { ...style, italics: true }))
          break
        case 'code':
          out.push(this.text(inline.text, { ...style, code: true, size: 18 }))
          break
        case 'link':
          out.push(new ExternalHyperlink({
            link: inline.href,
            // Nested hyperlinks are not representable, so only text runs are kept inside the link.
            children: this.runs(inline.children, { ...style, color: '1155CC' }).filter(
              (run): run is TextRun => run instanceof TextRun,
            ),
          }))
          break
        case 'ref':
          out.push(this.text(refLabel(inline.key, this.doc.byId), style))
          break
        case 'break':
          out.push(new TextRun({ break: 1 }))
          break
      }
    }
    return out
  }

  private text(value: string, style: Style): TextRun {
    return new TextRun({
      text: value,
      bold: style.bold,
      italics: style.italics,
      color: style.color,
      font: style.code ? MONO : undefined,
      size: style.size,
    })
  }

  private paragraph(children: (TextRun | ExternalHyperlink)[], context: BlockContext, extra: object = {}): Paragraph {
    return new Paragraph({
      children,
      indent: context.indent ? { left: context.indent } : undefined,
      spacing: { after: 160 },
      ...extra,
    })
  }

  blocks(blocks: Block[], context: BlockContext): (Paragraph | Table)[] {
    return blocks.flatMap(block => this.block(block, context))
  }

  private block(block: Block, context: BlockContext): (Paragraph | Table)[] {
    switch (block.kind) {
      case 'heading':
        return [new Paragraph({
          heading: HEADINGS[block.level - 1],
          keepNext: true,
          spacing: { before: 280, after: 120 },
          children: this.runs(block.children, context.style),
        })]
      case 'paragraph':
        return [this.paragraph(this.runs(block.children, context.style), context)]
      case 'list':
        return this.list(block, 0, context)
      case 'quote':
        return this.blocks(block.blocks, { indent: context.indent + 567, style: { ...context.style, italics: true, color: '555555' } })
      case 'code':
        return this.code(block.text, context)
      case 'table':
        return [this.table(block)]
      case 'image':
      case 'chart':
        return this.figure(block, context)
      case 'rule':
        return [new Paragraph({
          spacing: { after: 200 },
          border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: 'BBBBBB', space: 1 } },
          children: [],
        })]
    }
  }

  private list(block: Extract<Block, { kind: 'list' }>, level: number, context: BlockContext): (Paragraph | Table)[] {
    const instance = block.ordered ? ++this.listInstance : 0
    const out: (Paragraph | Table)[] = []
    for (const item of block.items) {
      let leadWritten = false
      for (const inner of item) {
        if (inner.kind === 'list') {
          out.push(...this.list(inner, level + 1, context))
          continue
        }
        if (inner.kind === 'paragraph' && !leadWritten) {
          leadWritten = true
          out.push(new Paragraph({
            spacing: { after: 80 },
            children: this.runs(inner.children, context.style),
            ...(block.ordered
              ? { numbering: { reference: 'ordered', level: Math.min(level, 3), instance } }
              : { bullet: { level: Math.min(level, 3) } }),
          }))
          continue
        }
        out.push(...this.block(inner, context))
      }
    }
    return out
  }

  private code(text: string, context: BlockContext): Paragraph[] {
    const lines = text.split('\n')
    const out = lines.map(line => new Paragraph({
      spacing: { after: 0 },
      indent: context.indent ? { left: context.indent + 200 } : { left: 200 },
      shading: { type: ShadingType.CLEAR, color: 'auto', fill: 'F3F4F6' },
      children: [this.text(line || ' ', { code: true, size: 17 })],
    }))
    out.push(new Paragraph({ spacing: { after: 160 }, children: [] }))
    return out
  }

  private table(block: Extract<Block, { kind: 'table' }>): Table {
    const headerRow = new TableRow({
      tableHeader: true,
      children: block.header.map((cell, index) => new TableCell({
        shading: { type: ShadingType.CLEAR, color: 'auto', fill: ACCENT_TINT },
        children: [new Paragraph({
          alignment: alignOf(block.align[index]),
          children: this.runs(cell, { bold: true }),
        })],
      })),
    })
    const bodyRows = block.rows.map(row => new TableRow({
      children: row.map((cell, index) => new TableCell({
        children: [new Paragraph({
          alignment: alignOf(block.align[index]),
          children: this.runs(cell),
        })],
      })),
    }))
    return new Table({
      width: { size: 100, type: WidthType.PERCENTAGE },
      rows: [headerRow, ...bodyRows],
    })
  }

  private figure(block: Extract<Block, { kind: 'image' | 'chart' }>, context: BlockContext): Paragraph[] {
    // Figures are visited in the same order they were numbered.
    const entry: FigureEntry | undefined = this.doc.figures[this.figureCursor]
    this.figureCursor += 1
    const key = figureKey(block)
    const asset = this.doc.assets.get(key)
    const caption = entry ? figureCaption(entry) : ''

    if (!asset) {
      const alt = block.kind === 'image' ? block.alt : block.caption ?? ''
      return [this.paragraph([this.text(`[Figure unavailable: ${alt || caption || 'untitled'}]`, { italics: true, color: '9A3412' })], context)]
    }

    const maxWidth = this.layout.contentWidth - context.indent
    const maxHeight = this.layout.contentHeight * 0.7
    const box = fitBox(asset.width, asset.height, maxWidth, maxHeight)
    const image = new ImageRun({
      type: asset.type,
      data: asset.bytes,
      transformation: { width: ptToPx(box.width), height: ptToPx(box.height) },
      altText: {
        name: entry?.label ?? 'Figure',
        title: caption,
        description: block.kind === 'image' ? block.alt : block.caption ?? '',
      },
    })
    const captionRuns: TextRun[] = [new TextRun({ text: entry?.label ?? 'Figure', bold: true, size: 18 })]
    if (entry?.caption) captionRuns.push(new TextRun({ text: `: ${entry.caption}`, italics: true, size: 18 }))
    return [
      new Paragraph({
        alignment: AlignmentType.CENTER,
        keepNext: true,
        spacing: { before: 200, after: 60 },
        children: [image],
      }),
      new Paragraph({
        alignment: AlignmentType.CENTER,
        spacing: { after: 240 },
        children: captionRuns,
      }),
    ]
  }

  headerParagraphs(): Paragraph[] {
    const label = this.preset.header ?? this.doc.title
    const text = this.preset.watermark ? `${label} · ${this.preset.watermark}` : label
    return [new Paragraph({
      alignment: AlignmentType.RIGHT,
      children: [new TextRun({ text, size: 16, color: '888888' })],
    })]
  }

  footerParagraphs(): Paragraph[] {
    const lead = this.preset.footer ? `${this.preset.footer}  ·  ` : ''
    return [new Paragraph({
      alignment: AlignmentType.CENTER,
      children: [
        new TextRun({ text: lead, size: 16, color: '888888' }),
        new TextRun({ children: ['Page ', PageNumber.CURRENT, ' of ', PageNumber.TOTAL_PAGES], size: 16, color: '888888' }),
      ],
    })]
  }
}

/**
 * docx assigns random relationship ids (for example to hyperlinks). Renames any
 * non-sequential id to a numbered one in order of appearance, across every
 * XML part, so the same content always produces the same package.
 */
export function stabilizeRelationshipIds(parts: Map<string, string>): Map<string, string> {
  const rels = parts.get('word/_rels/document.xml.rels') ?? ''
  const renames = new Map<string, string>()
  for (const match of rels.matchAll(/Id="(rId[^"]+)"/g)) {
    const id = match[1]
    if (!/^rId\d+$/.test(id) && !renames.has(id)) renames.set(id, `rIdStable${renames.size + 1}`)
  }
  if (!renames.size) return parts
  const out = new Map<string, string>()
  for (const [name, text] of parts) {
    let next = text
    if (name.endsWith('.xml') || name.endsWith('.rels')) {
      for (const [from, to] of renames) next = next.split(`"${from}"`).join(`"${to}"`)
    }
    out.set(name, next)
  }
  return out
}

/**
 * Rewrites the package with fixed core timestamps, stable relationship ids,
 * and fixed entry dates, without directory entries, so identical inputs give
 * identical bytes.
 */
export async function normalizeDocxTimestamps(bytes: Uint8Array, date: Date): Promise<Uint8Array> {
  const source = await JSZip.loadAsync(bytes)
  const iso = date.toISOString().replace(/\.\d{3}Z$/, 'Z')
  const textParts = new Map<string, string>()
  const binaryParts = new Map<string, Uint8Array>()
  for (const name of Object.keys(source.files)) {
    const entry = source.files[name]
    if (entry.dir) continue
    if (name.endsWith('.xml') || name.endsWith('.rels')) {
      textParts.set(name, await entry.async('string'))
    } else {
      binaryParts.set(name, await entry.async('uint8array'))
    }
  }
  const core = textParts.get('docProps/core.xml')
  if (core) {
    textParts.set('docProps/core.xml', core.replace(
      /(<dcterms:(created|modified)[^>]*>)[^<]*(<\/dcterms:\2>)/g,
      `$1${iso}$3`,
    ))
  }
  const stable = stabilizeRelationshipIds(textParts)
  const out = new JSZip()
  const names = [...new Set([...stable.keys(), ...binaryParts.keys()])].sort()
  for (const name of names) {
    const text = stable.get(name)
    const content = text !== undefined ? new TextEncoder().encode(text) : binaryParts.get(name)!
    out.file(name, content, { binary: true, date, createFolders: false })
  }
  return out.generateAsync({ type: 'uint8array', compression: 'DEFLATE', compressionOptions: { level: 6 } })
}

export async function buildDocx(doc: PreparedDocument, preset: ExportPreset): Promise<Uint8Array> {
  const layout = resolveLayout(preset, hasWideFigure([...doc.assets.values()]))
  const builder = new DocxBuilder(doc, preset, layout)
  const short = Math.min(PAGE_SIZES[preset.pageSize].width, PAGE_SIZES[preset.pageSize].height)
  const long = Math.max(PAGE_SIZES[preset.pageSize].width, PAGE_SIZES[preset.pageSize].height)
  const bodyFont = preset.font === 'serif' ? 'Georgia' : 'Arial'

  const file = new Document({
    creator: 'Rama',
    lastModifiedBy: 'Rama',
    title: doc.title,
    description: `Exported from Rama (${doc.fingerprint})`,
    styles: {
      default: {
        document: { run: { font: bodyFont, size: Math.round(preset.bodySize * 2), color: '222222' } },
      },
    },
    numbering: {
      config: [{
        reference: 'ordered',
        levels: [0, 1, 2, 3].map(level => ({
          level,
          format: LevelFormat.DECIMAL,
          text: `%${level + 1}.`,
          alignment: AlignmentType.START,
          style: { paragraph: { indent: { left: 360 * (level + 1), hanging: 360 } } },
        })),
      }],
    },
    sections: [{
      properties: {
        page: {
          // Pass the portrait dimensions; docx swaps them when the orientation is landscape.
          size: {
            width: ptToTwips(short),
            height: ptToTwips(long),
            orientation: layout.landscape ? PageOrientation.LANDSCAPE : PageOrientation.PORTRAIT,
          },
          margin: {
            top: ptToTwips(preset.margins.top),
            right: ptToTwips(preset.margins.right),
            bottom: ptToTwips(preset.margins.bottom),
            left: ptToTwips(preset.margins.left),
          },
        },
      },
      headers: { default: new Header({ children: builder.headerParagraphs() }) },
      footers: { default: new Footer({ children: builder.footerParagraphs() }) },
      children: [
        new Paragraph({ heading: HeadingLevel.TITLE, children: [new TextRun(doc.title)] }),
        ...builder.blocks(doc.blocks, { indent: 0, style: {} }),
      ],
    }],
  })

  const base64 = await Packer.toBase64String(file)
  return normalizeDocxTimestamps(base64ToBytes(base64), deterministicDate(doc.updatedAt))
}


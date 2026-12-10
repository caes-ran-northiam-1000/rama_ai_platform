import JSZip from 'jszip'
import type { Align, Block, Inline } from './model'
import type { PreparedDocument } from './prepare'
import { figureKey, type FigureEntry } from './figures'
import { dataUrlFor } from './images'
import { encodeChartFence } from './chartBlock'
import { EXPORT_LIBRARY_VERSIONS, RENDER_SETTINGS, deterministicDate, stableStringify } from './determinism'

/**
 * Markdown bundle: document.md that renders anywhere, with figures as relative
 * image files in images/. Chart specs are kept in charts/ so the document can
 * be re-imported and the chart redrawn later.
 */
export interface BundleFile {
  path: string
  content: Uint8Array | string
}

export interface MarkdownBundle {
  markdown: string
  files: BundleFile[]
  manifest: Record<string, unknown>
}

/** Escapes characters that would otherwise start Markdown syntax. */
export function escapeMarkdown(text: string): string {
  return text.replace(/([\\`*_[\]<>|])/g, '\\$1')
}

function inlineMd(inlines: Inline[], doc: PreparedDocument): string {
  return inlines.map(inline => {
    switch (inline.kind) {
      case 'text':
        return escapeMarkdown(inline.text)
      case 'code':
        return `\`${inline.text.replace(/`/g, '')}\``
      case 'strong':
        return `**${inlineMd(inline.children, doc)}**`
      case 'em':
        return `*${inlineMd(inline.children, doc)}*`
      case 'link':
        return `[${inlineMd(inline.children, doc)}](${inline.href.replace(/[()\s]/g, encodeURIComponent)})`
      case 'ref':
        // Resolved to plain text so the Markdown reads correctly without the bundle's manifest.
        return doc.byId.get(inline.key)?.label ?? `Figure ?`
      case 'break':
        return '  \n'
    }
  }).join('')
}

function alignMarker(align: Align): string {
  if (align === 'center') return ':---:'
  if (align === 'right') return '---:'
  if (align === 'left') return ':---'
  return '---'
}

function quoteLines(text: string): string {
  return text.split('\n').map(line => (line ? `> ${line}` : '>')).join('\n')
}

class MarkdownWriter {
  private figureCursor = 0
  readonly files: BundleFile[] = []

  constructor(private readonly doc: PreparedDocument, private readonly standalone = false) {}

  blocks(blocks: Block[]): string {
    return blocks.map(block => this.block(block)).filter(Boolean).join('\n\n')
  }

  private block(block: Block): string {
    switch (block.kind) {
      case 'heading':
        return `${'#'.repeat(block.level)} ${inlineMd(block.children, this.doc)}`
      case 'paragraph':
        return inlineMd(block.children, this.doc)
      case 'list':
        return this.list(block, 0)
      case 'quote':
        return quoteLines(this.blocks(block.blocks))
      case 'code': {
        const fence = block.text.includes('```') ? '````' : '```'
        return `${fence}${block.lang}\n${block.text}\n${fence}`
      }
      case 'table': {
        const header = `| ${block.header.map(cell => inlineMd(cell, this.doc).replace(/\|/g, '\\|')).join(' | ')} |`
        const separator = `| ${block.align.map(alignMarker).join(' | ')} |`
        const rows = block.rows.map(row => `| ${row.map(cell => inlineMd(cell, this.doc).replace(/\|/g, '\\|')).join(' | ')} |`)
        return [header, separator, ...rows].join('\n')
      }
      case 'image':
      case 'chart':
        return this.figure(block)
      case 'rule':
        return '---'
    }
  }

  private list(block: Extract<Block, { kind: 'list' }>, depth: number): string {
    const lines: string[] = []
    block.items.forEach((item, index) => {
      const marker = block.ordered ? `${index + 1}. ` : '- '
      const pad = ' '.repeat(depth * 2 + marker.length)
      item.forEach((inner, innerIndex) => {
        if (inner.kind === 'list') {
          lines.push(this.list(inner, depth + 1))
          return
        }
        const text = this.block(inner)
        const body = text.split('\n')
        if (innerIndex === 0) {
          lines.push(`${' '.repeat(depth * 2)}${marker}${body[0]}`, ...body.slice(1).map(line => (line ? pad + line : '')))
        } else {
          lines.push(...body.map(line => (line ? pad + line : '')))
        }
      })
    })
    return lines.join('\n')
  }

  private figure(block: Extract<Block, { kind: 'image' | 'chart' }>): string {
    const entry: FigureEntry | undefined = this.doc.figures[this.figureCursor]
    this.figureCursor += 1
    if (this.standalone && block.kind === 'chart') {
      return encodeChartFence({ spec: block.spec, caption: block.caption, id: block.id })
    }
    const number = entry?.number ?? this.figureCursor
    const label = entry?.label ?? `Figure ${number}`
    const caption = entry ? `*${label}${entry.caption ? `: ${escapeMarkdown(entry.caption)}` : ''}*` : ''
    const asset = this.doc.assets.get(figureKey(block))
    const alt = escapeMarkdown(block.kind === 'image' ? block.alt : block.caption ?? label)
    if (!asset) return `*[Figure unavailable: ${alt}]*`

    if (this.standalone) {
      const image = `![${alt}](${dataUrlFor(asset.type, asset.bytes)})`
      return caption ? `${image}\n\n${caption}` : image
    }

    const file = `images/figure-${number}.${asset.type}`
    this.files.push({ path: file, content: asset.bytes })
    if (block.kind === 'chart') {
      this.files.push({
        path: `charts/figure-${number}.json`,
        content: stableStringify({ id: block.id, caption: block.caption, spec: block.spec }) + '\n',
      })
    }
    const image = `![${alt}](${file})`
    return caption ? `${image}\n\n${caption}` : image
  }
}

export function buildMarkdownBundle(doc: PreparedDocument): MarkdownBundle {
  const writer = new MarkdownWriter(doc)
  const body = writer.blocks(doc.blocks)
  const markdown = `${body}\n`
  const figures = doc.figures.map(entry => {
    const file = writer.files.find(f => f.path.startsWith(`images/figure-${entry.number}.`))
    return {
      number: entry.number,
      id: entry.id ?? null,
      kind: entry.kind,
      caption: entry.caption ?? null,
      file: file?.path ?? null,
    }
  })
  const manifest = {
    title: doc.title,
    updatedAt: doc.updatedAt,
    fingerprint: doc.fingerprint,
    generator: 'Rama Canvas',
    libraries: EXPORT_LIBRARY_VERSIONS,
    renderSettings: RENDER_SETTINGS,
    figures,
    warnings: doc.warnings,
  }
  return {
    markdown,
    files: [{ path: 'document.md', content: markdown }, { path: 'manifest.json', content: JSON.stringify(manifest, null, 2) + '\n' }, ...writer.files],
    manifest,
  }
}

/** Renders self-contained Markdown with embedded image data and editable chart fences. */
export function renderMarkdownDocument(doc: PreparedDocument): string {
  const writer = new MarkdownWriter(doc, true)
  return `${writer.blocks(doc.blocks)}\n`
}

const encoder = new TextEncoder()

/** Packs the bundle into a zip with fixed entry dates and sorted paths. */
export async function packMarkdownBundle(doc: PreparedDocument): Promise<Uint8Array> {
  const bundle = buildMarkdownBundle(doc)
  const zip = new JSZip()
  const date = deterministicDate(doc.updatedAt)
  const seen = new Set<string>()
  for (const file of [...bundle.files].sort((a, b) => a.path.localeCompare(b.path))) {
    if (seen.has(file.path)) continue
    seen.add(file.path)
    const content = typeof file.content === 'string' ? encoder.encode(file.content) : file.content
    zip.file(file.path, content, { binary: true, date, createFolders: false })
  }
  return zip.generateAsync({ type: 'uint8array', compression: 'DEFLATE', compressionOptions: { level: 6 } })
}

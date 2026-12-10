import PptxGenJS from 'pptxgenjs'
import JSZip from 'jszip'
import type { Block, Inline } from './model'
import { inlineToPlain } from './model'
import type { PreparedDocument } from './prepare'
import { figureKey, refLabel, type FigureEntry } from './figures'
import { dataUrlFor, fitBox } from './images'
import { deterministicDate } from './determinism'
import type { ExportPreset } from './presets'

export interface SlideBullet {
  text: string
  level: number
}

export interface SlideFigure {
  label: string
  caption: string
  key: string
}

export type SlideSpec =
  | { kind: 'title'; title: string; subtitle: string }
  | { kind: 'bullets'; title: string; bullets: SlideBullet[] }
  | { kind: 'figure'; title: string; figure: SlideFigure }

interface Section {
  title: string
  bullets: SlideBullet[]
  figures: SlideFigure[]
}

const MAX_BULLET_CHARS = 220

function clip(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > MAX_BULLET_CHARS ? `${flat.slice(0, MAX_BULLET_CHARS - 1)}…` : flat
}

/**
 * Turns the document into slides: each H1 or H2 starts a section; bullets and
 * table rows become slide text; each figure gets a slide of its own. Long
 * sections continue onto "(cont.)" slides rather than overflowing one slide.
 */
export function buildSlideSpecs(doc: PreparedDocument, preset: ExportPreset): SlideSpec[] {
  const resolve = (key: string) => refLabel(key, doc.byId)
  const sections: Section[] = [{ title: doc.title, bullets: [], figures: [] }]
  let figureCursor = 0
  const current = () => sections[sections.length - 1]
  const startSection = (title: string) => {
    if (current().bullets.length || current().figures.length) sections.push({ title, bullets: [], figures: [] })
    else current().title = title
  }

  const figureFor = (block: Extract<Block, { kind: 'image' | 'chart' }>): SlideFigure | null => {
    const entry: FigureEntry | undefined = doc.figures[figureCursor]
    figureCursor += 1
    if (!doc.assets.has(figureKey(block))) return null
    return { label: entry?.label ?? 'Figure', caption: entry?.caption ?? '', key: figureKey(block) }
  }

  // `depth` is 0 outside lists and grows by one per list nesting; bullets sit one level below it.
  const walk = (blocks: Block[], depth: number) => {
    const bulletLevel = Math.max(0, depth - 1)
    for (const block of blocks) {
      switch (block.kind) {
        case 'heading':
          if (block.level <= 2 && depth === 0) startSection(clip(inlineToPlain(block.children, resolve)))
          else current().bullets.push({ text: clip(inlineToPlain(block.children, resolve)), level: bulletLevel })
          break
        case 'paragraph':
          current().bullets.push({ text: clip(inlineToPlain(block.children, resolve)), level: bulletLevel })
          break
        case 'list':
          for (const item of block.items) walk(item, depth + 1)
          break
        case 'quote':
          walk(block.blocks, depth)
          break
        case 'code':
          current().bullets.push({ text: clip(block.text.split('\n').slice(0, 3).join(' ')), level: bulletLevel })
          break
        case 'table': {
          const header = block.header.map((cell: Inline[]) => inlineToPlain(cell, resolve))
          for (const row of block.rows) {
            const cells = row.map((cell: Inline[]) => inlineToPlain(cell, resolve))
            current().bullets.push({ text: clip(cells.map((c, i) => `${header[i] ?? ''}: ${c}`).join(', ')), level: bulletLevel })
          }
          break
        }
        case 'image':
        case 'chart': {
          const figure = figureFor(block)
          if (figure) current().figures.push(figure)
          break
        }
        case 'rule':
          break
      }
    }
  }

  walk(doc.blocks, 0)

  const specs: SlideSpec[] = [{ kind: 'title', title: doc.title, subtitle: preset.label }]
  for (const section of sections) {
    const perSlide = Math.max(1, preset.bulletsPerSlide)
    for (let offset = 0, part = 0; offset < section.bullets.length; offset += perSlide, part += 1) {
      const suffix = part === 0 ? '' : ' (cont.)'
      specs.push({ kind: 'bullets', title: `${section.title}${suffix}`, bullets: section.bullets.slice(offset, offset + perSlide) })
    }
    for (const figure of section.figures) {
      specs.push({ kind: 'figure', title: section.title, figure })
    }
  }
  return specs
}

const ACCENT_TEXT = 'FFFFFF'

export async function buildPptx(doc: PreparedDocument, preset: ExportPreset): Promise<Uint8Array> {
  const specs = buildSlideSpecs(doc, preset)
  const pptx = new PptxGenJS()
  pptx.layout = 'LAYOUT_WIDE'
  pptx.title = doc.title
  pptx.author = 'Rama'
  pptx.company = 'Rama Canvas'
  const fontFace = preset.font === 'serif' ? 'Georgia' : 'Arial'
  const accent = preset.accent.replace('#', '')

  for (const spec of specs) {
    const slide = pptx.addSlide()
    if (spec.kind === 'title') {
      slide.background = { color: accent }
      slide.addText(spec.title, { x: 0.8, y: 2.4, w: 11.7, h: 1.6, fontFace, fontSize: 40, bold: true, color: ACCENT_TEXT, align: 'left' })
      slide.addText(spec.subtitle, { x: 0.8, y: 4.1, w: 11.7, h: 0.6, fontFace, fontSize: 20, color: ACCENT_TEXT, align: 'left' })
      continue
    }
    slide.addText(spec.title, { x: 0.6, y: 0.35, w: 12.1, h: 0.9, fontFace, fontSize: 28, bold: true, color: accent })
    if (spec.kind === 'bullets') {
      slide.addText(
        spec.bullets.map(bullet => ({
          text: bullet.text,
          options: { bullet: true, indentLevel: Math.min(bullet.level, 3), breakLine: true },
        })),
        { x: 0.6, y: 1.5, w: 12.1, h: 5.4, fontFace, fontSize: 18, color: '222222', valign: 'top', paraSpaceAfter: 8 },
      )
      continue
    }
    const asset = doc.assets.get(spec.figure.key)
    if (!asset) continue
    const box = fitBox(asset.width, asset.height, 12.1 * 72, 5.0 * 72)
    const widthIn = box.width / 72
    const heightIn = box.height / 72
    slide.addImage({
      data: dataUrlFor(asset.type, asset.bytes),
      x: 0.6 + (12.1 - widthIn) / 2,
      y: 1.45,
      w: widthIn,
      h: heightIn,
    })
    const caption = spec.figure.caption ? `${spec.figure.label}: ${spec.figure.caption}` : spec.figure.label
    slide.addText(caption, { x: 0.6, y: 6.7, w: 12.1, h: 0.4, fontFace, fontSize: 14, italic: true, color: '555555', align: 'center' })
  }

  const raw = (await pptx.write({ outputType: 'uint8array' })) as Uint8Array
  return normalizePptxTimestamps(raw, deterministicDate(doc.updatedAt))
}

/** Fixes the package's core timestamps and entry dates so the same artifact yields the same file. */
export async function normalizePptxTimestamps(bytes: Uint8Array, date: Date): Promise<Uint8Array> {
  const source = await JSZip.loadAsync(bytes)
  const iso = date.toISOString().replace(/\.\d{3}Z$/, 'Z')
  const out = new JSZip()
  for (const name of Object.keys(source.files).sort()) {
    const entry = source.files[name]
    if (entry.dir) continue
    let content = await entry.async('uint8array')
    if (name === 'docProps/core.xml') {
      const xml = new TextDecoder().decode(content).replace(
        /(<dcterms:(created|modified)[^>]*>)[^<]*(<\/dcterms:\2>)/g,
        `$1${iso}$3`,
      )
      content = new TextEncoder().encode(xml)
    }
    out.file(name, content, { binary: true, date, createFolders: false })
  }
  return out.generateAsync({ type: 'uint8array', compression: 'DEFLATE', compressionOptions: { level: 6 } })
}

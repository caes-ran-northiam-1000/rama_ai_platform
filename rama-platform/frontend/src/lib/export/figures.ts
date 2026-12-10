import { forEachBlock, forEachInlineIn, type Block } from './model'
import { hash32, stableStringify } from './determinism'

/**
 * Figure numbering. Images and charts are numbered in document order and can
 * be cross-referenced in text with @fig:id, which resolves to "Figure N".
 */
export type FigureKind = 'image' | 'chart'

export interface FigureEntry {
  /** Stable key used to look up the rendered asset for this figure. */
  key: string
  kind: FigureKind
  number: number
  label: string
  id?: string
  caption?: string
  alt: string
}

export interface FigureBlock {
  key: string
  block: Extract<Block, { kind: 'image' | 'chart' }>
}

export function figureKey(block: Extract<Block, { kind: 'image' | 'chart' }>): string {
  if (block.kind === 'image') return `img-${hash32(block.src).toString(16)}-${block.src.length}`
  return `chart-${hash32(stableStringify(block.spec)).toString(16)}`
}

export function figureBlocks(blocks: Block[]): FigureBlock[] {
  const out: FigureBlock[] = []
  forEachBlock(blocks, block => {
    if (block.kind === 'image' || block.kind === 'chart') out.push({ key: figureKey(block), block })
  })
  return out
}

export function numberFigures(blocks: Block[]): {
  entries: FigureEntry[]
  byId: Map<string, FigureEntry>
  warnings: string[]
} {
  const entries: FigureEntry[] = []
  const byId = new Map<string, FigureEntry>()
  const warnings: string[] = []
  for (const { key, block } of figureBlocks(blocks)) {
    const number = entries.length + 1
    const entry: FigureEntry = {
      key,
      kind: block.kind,
      number,
      label: `Figure ${number}`,
      id: block.id,
      caption: block.caption,
      alt: block.kind === 'image' ? block.alt : block.caption ?? '',
    }
    entries.push(entry)
    if (block.id) {
      if (byId.has(block.id)) warnings.push(`Duplicate figure id "${block.id}": references use the first figure.`)
      else byId.set(block.id, entry)
    }
  }
  return { entries, byId, warnings }
}

/** Full caption as shown under a figure: "Figure 2: Q3 revenue by region". */
export function figureCaption(entry: FigureEntry): string {
  return entry.caption ? `${entry.label}: ${entry.caption}` : entry.label
}

export function refLabel(key: string, byId: Map<string, FigureEntry>): string {
  return byId.get(key)?.label ?? `[missing figure: ${key}]`
}

/** Every figure id referenced with @fig:id anywhere in the document, deduplicated. */
export function referencedKeys(blocks: Block[]): string[] {
  const keys = new Set<string>()
  forEachInlineIn(blocks, inline => {
    if (inline.kind === 'ref') keys.add(inline.key)
  })
  return [...keys]
}

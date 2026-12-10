import { parseMarkdown, plainText, forEachBlock, type Block } from './model'
import { sanitizeBlocks } from './sanitize'
import { figureBlocks, numberFigures, referencedKeys, type FigureEntry } from './figures'
import { decodeDataUrl, sniffImage, type RasterType } from './images'
import { rasterizeCharts, throwIfAborted, type ChartRasterizer } from './charts'
import { hashHex } from './determinism'

export interface FigureAsset {
  key: string
  bytes: Uint8Array
  type: RasterType
  width: number
  height: number
}

/** Everything an exporter needs, with no further parsing or network access. Structured-clone safe. */
export interface PreparedDocument {
  title: string
  updatedAt: string
  fingerprint: string
  blocks: Block[]
  figures: FigureEntry[]
  byId: Map<string, FigureEntry>
  assets: Map<string, FigureAsset>
  warnings: string[]
  stats: {
    words: number
    tables: number
    figures: number
    images: number
    charts: number
    failedFigures: number
  }
}

export interface PrepareProgress {
  stage: 'parse' | 'images' | 'charts' | 'done'
  done: number
  total: number
}

export interface PrepareOptions {
  title: string
  markdown: string
  updatedAt: string
  allowRemoteImages?: boolean
  rasterizer?: ChartRasterizer | null
  timeoutMs?: number
  signal?: AbortSignal
  onProgress?: (progress: PrepareProgress) => void
  /** Used for remote images when allowed. Defaults to fetch(). */
  fetchImage?: (url: string, signal?: AbortSignal) => Promise<Uint8Array>
}

const EMBEDDABLE_MIME = /^image\/(png|jpe?g|gif)$/

async function defaultFetchImage(url: string, signal?: AbortSignal): Promise<Uint8Array> {
  const response = await fetch(url, { signal })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return new Uint8Array(await response.arrayBuffer())
}

async function loadImageBytes(src: string, options: PrepareOptions): Promise<Uint8Array> {
  const decoded = decodeDataUrl(src)
  if (decoded) {
    if (!EMBEDDABLE_MIME.test(decoded.mime)) throw new Error(`unsupported type ${decoded.mime}`)
    return decoded.bytes
  }
  const fetcher = options.fetchImage ?? defaultFetchImage
  return fetcher(src, options.signal)
}

export async function prepareDocument(options: PrepareOptions): Promise<PreparedDocument> {
  const warnings: string[] = []
  options.onProgress?.({ stage: 'parse', done: 0, total: 1 })

  const parsed = parseMarkdown(options.markdown)
  const sanitized = sanitizeBlocks(parsed, { allowRemoteImages: options.allowRemoteImages ?? false })
  const blocks = sanitized.blocks
  warnings.push(...sanitized.warnings)

  const numbering = numberFigures(blocks)
  warnings.push(...numbering.warnings)
  for (const key of referencedKeys(blocks)) {
    if (!numbering.byId.has(key)) warnings.push(`Reference @fig:${key} has no matching figure and was left as a placeholder.`)
  }

  const assets = new Map<string, FigureAsset>()
  let failedFigures = 0
  const figures = figureBlocks(blocks)
  const images = figures.filter(item => item.block.kind === 'image')
  const charts = figures.filter(item => item.block.kind === 'chart')

  let imagesDone = 0
  for (const { key, block } of images) {
    throwIfAborted(options.signal)
    if (block.kind !== 'image') continue
    const label = block.alt || block.caption || block.src.slice(0, 40)
    if (!assets.has(key)) {
      try {
        const bytes = await loadImageBytes(block.src, options)
        const sniffed = sniffImage(bytes)
        if (!sniffed) throw new Error('unrecognized image data')
        assets.set(key, { key, bytes, type: sniffed.type, width: sniffed.width, height: sniffed.height })
      } catch (error) {
        failedFigures += 1
        const reason = error instanceof Error ? error.message : 'unknown error'
        warnings.push(`Image "${label}" could not be embedded: ${reason}.`)
      }
    }
    imagesDone += 1
    options.onProgress?.({ stage: 'images', done: imagesDone, total: images.length })
  }

  if (charts.length) {
    if (!options.rasterizer) {
      failedFigures += charts.length
      warnings.push(`${charts.length} chart(s) could not be rendered because no chart renderer is available.`)
    } else {
      const rendered = await rasterizeCharts(
        charts.map(item => ({
          key: item.key,
          id: item.block.kind === 'chart' ? item.block.id : undefined,
          spec: item.block.kind === 'chart' ? item.block.spec : {},
        })),
        options.rasterizer,
        {
          timeoutMs: options.timeoutMs,
          signal: options.signal,
          onProgress: progress => options.onProgress?.({ stage: 'charts', done: progress.done, total: progress.total }),
        },
      )
      for (const [key, image] of rendered.images) {
        assets.set(key, { key, bytes: image.bytes, type: 'png', width: image.width, height: image.height })
      }
      for (const failure of rendered.failures) {
        failedFigures += 1
        warnings.push(`Chart ${failure.id ?? failure.key} could not be rendered: ${failure.reason}.`)
      }
    }
  }

  let tables = 0
  forEachBlock(blocks, block => {
    if (block.kind === 'table') tables += 1
  })
  const words = plainText(blocks, key => numbering.byId.get(key)?.label ?? '').split(/\s+/).filter(Boolean).length

  options.onProgress?.({ stage: 'done', done: 1, total: 1 })
  return {
    title: options.title || 'Untitled',
    updatedAt: options.updatedAt,
    fingerprint: `fp-${hashHex(`${options.title}\u0000${options.markdown}`)}`,
    blocks,
    figures: numbering.entries,
    byId: numbering.byId,
    assets,
    warnings,
    stats: {
      words,
      tables,
      figures: numbering.entries.length,
      images: numbering.entries.filter(entry => entry.kind === 'image').length,
      charts: numbering.entries.filter(entry => entry.kind === 'chart').length,
      failedFigures,
    },
  }
}

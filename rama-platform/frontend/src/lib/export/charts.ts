import { RENDER_SETTINGS } from './determinism'

export interface RenderOptions {
  width: number
  height: number
  scale: number
  background: string
}

export interface RenderedImage {
  bytes: Uint8Array
  width: number
  height: number
}

/** Anything that can turn a chart spec into a PNG. Implementations live in chartRasterizers.ts. */
export interface ChartRasterizer {
  render(spec: Record<string, unknown>, options: RenderOptions): Promise<RenderedImage>
}

export interface ChartInput {
  key: string
  id?: string
  spec: Record<string, unknown>
}

export interface ChartFailure {
  key: string
  id?: string
  reason: string
}

export class ExportAbortedError extends Error {
  constructor() {
    super('Export cancelled')
    this.name = 'AbortError'
  }
}

export function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new ExportAbortedError()
}

/** Rejects if the task takes longer than ms. The underlying task is not cancelled. */
export function withTimeout<T>(task: Promise<T>, ms: number, label: string): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error(`${label} timed out after ${ms} ms`)), ms)
  })
  return Promise.race([task, timeout]).finally(() => clearTimeout(timer))
}

const yieldToEventLoop = (): Promise<void> => new Promise(resolve => setTimeout(resolve, 0))

/**
 * Renders each unique chart once, in sequence. A chart that fails or times
 * out is recorded as a failure instead of aborting the whole export, and the
 * loop yields between charts so the UI stays responsive.
 */
export async function rasterizeCharts(
  inputs: ChartInput[],
  rasterizer: ChartRasterizer,
  options: {
    timeoutMs?: number
    signal?: AbortSignal
    onProgress?: (progress: { done: number; total: number; id?: string }) => void
  } = {},
): Promise<{ images: Map<string, RenderedImage>; failures: ChartFailure[] }> {
  const unique = new Map<string, ChartInput>()
  for (const input of inputs) if (!unique.has(input.key)) unique.set(input.key, input)

  const images = new Map<string, RenderedImage>()
  const failures: ChartFailure[] = []
  const total = unique.size
  const timeoutMs = options.timeoutMs ?? RENDER_SETTINGS.timeoutMs
  let done = 0

  for (const input of unique.values()) {
    throwIfAborted(options.signal)
    try {
      const image = await withTimeout(
        rasterizer.render(input.spec, {
          width: RENDER_SETTINGS.chartWidth,
          height: RENDER_SETTINGS.chartHeight,
          scale: RENDER_SETTINGS.pixelRatio,
          background: RENDER_SETTINGS.background,
        }),
        timeoutMs,
        `Chart ${input.id ?? input.key}`,
      )
      if (image.bytes.length === 0) throw new Error('renderer returned an empty image')
      images.set(input.key, image)
    } catch (error) {
      if (error instanceof ExportAbortedError) throw error
      failures.push({
        key: input.key,
        id: input.id,
        reason: error instanceof Error ? error.message : 'unknown rendering error',
      })
    }
    done += 1
    options.onProgress?.({ done, total, id: input.id })
    await yieldToEventLoop()
  }
  return { images, failures }
}

/**
 * Picks a rasterizer per chart. Vega specs carry a $schema pointing at vega;
 * everything else is treated as Plotly.
 */
export function createDispatchingRasterizer(backends: {
  plotly: ChartRasterizer
  vega?: ChartRasterizer
}): ChartRasterizer {
  return {
    render(spec, options) {
      const schema = typeof spec.$schema === 'string' ? spec.$schema : ''
      if (backends.vega && schema.includes('vega')) return backends.vega.render(spec, options)
      return backends.plotly.render(spec, options)
    },
  }
}

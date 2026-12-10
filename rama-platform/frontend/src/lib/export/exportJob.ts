import { buildFormat, FORMAT_META, type BuildOutput, type LocalExportFormat } from './build'
import type { ChartRasterizer } from './charts'
import { ExportAbortedError, throwIfAborted } from './charts'
import { prepareDocument, type PreparedDocument, type PrepareProgress } from './prepare'
import { buildPreflight, type PreflightReport } from './preflight'
import { getPreset } from './presets'
import type { WorkerJob, WorkerReply } from './exportWorker'

export const WORKER_TIMEOUT_MS = 120_000

export interface ExportProgress {
  stage: 'prepare' | 'build' | 'done'
  ratio: number
  detail: string
}

export interface ExportRequest {
  format: LocalExportFormat
  title: string
  markdown: string
  updatedAt: string
  presetId?: string
  allowRemoteImages?: boolean
  rasterizer?: ChartRasterizer | null
  signal?: AbortSignal
  onProgress?: (progress: ExportProgress) => void
  /** Set false to build on the main thread (tests, or when workers are unavailable). */
  useWorker?: boolean
}

export interface ExportOutcome {
  bytes: Uint8Array
  mime: string
  filename: string
  preset: string
  fingerprint: string
  pages?: number
  preflight: PreflightReport
  doc: PreparedDocument
}

export type WorkerFactory = () => Worker

/** The production worker. Constructed lazily so importing this module has no side effects. */
export const defaultWorkerFactory: WorkerFactory = () =>
  new Worker(new URL('./exportWorker.ts', import.meta.url), { type: 'module' })

export function slugifyFilename(title: string): string {
  const slug = title.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 72)
  return slug || 'document'
}

// Map prepare stages onto one 0-0.8 progress track; the build step takes the rest.
function prepareRatio(progress: PrepareProgress): number {
  const fraction = progress.total ? progress.done / progress.total : 1
  if (progress.stage === 'parse') return 0.05
  if (progress.stage === 'images') return 0.05 + fraction * 0.3
  if (progress.stage === 'charts') return 0.35 + fraction * 0.45
  return 0.8
}

let nextJobId = 1

/**
 * Runs the build in a worker and resolves with its output. Rejects with
 * ExportAbortedError on cancel, and with WorkerUnavailableError when the worker
 * itself fails (so the caller can fall back to the main thread).
 */
export class WorkerUnavailableError extends Error {}

export function buildInWorker(job: WorkerJob, factory: WorkerFactory, signal?: AbortSignal): Promise<BuildOutput> {
  return new Promise((resolve, reject) => {
    let worker: Worker
    try {
      worker = factory()
    } catch {
      reject(new WorkerUnavailableError('Export worker could not start.'))
      return
    }
    let settled = false
    const finish = (action: () => void) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
      worker.terminate()
      action()
    }
    const onAbort = () => finish(() => reject(new ExportAbortedError()))
    const timer = setTimeout(() => finish(() => reject(new Error('The export took too long and was stopped.'))), WORKER_TIMEOUT_MS)
    signal?.addEventListener('abort', onAbort, { once: true })
    worker.onmessage = (event: MessageEvent<WorkerReply>) => {
      const reply = event.data
      if (reply.id !== job.id) return
      if (reply.ok) finish(() => resolve({ bytes: reply.bytes, mime: reply.mime, extension: reply.extension, pages: reply.pages }))
      else finish(() => reject(new Error(reply.message)))
    }
    worker.onerror = event => finish(() => reject(new WorkerUnavailableError(event.message || 'Export worker failed.')))
    worker.postMessage(job)
  })
}

async function buildOutput(
  format: LocalExportFormat,
  doc: PreparedDocument,
  presetId: string | undefined,
  request: ExportRequest,
  factory: WorkerFactory | null,
): Promise<BuildOutput> {
  const preset = getPreset(presetId)
  if (factory && request.useWorker !== false) {
    try {
      return await buildInWorker({ id: nextJobId++, format, doc, preset }, factory, request.signal)
    } catch (error) {
      if (!(error instanceof WorkerUnavailableError)) throw error
      // Worker failed to run: build on the main thread instead.
    }
  }
  throwIfAborted(request.signal)
  return buildFormat(format, doc, preset)
}

/**
 * The full export pipeline: parse and sanitize, embed images, render charts,
 * build the file (in a worker where possible), then summarize it for preflight.
 * Nothing is downloaded here; the caller decides after reviewing the preflight.
 */
export async function runExport(request: ExportRequest, factory: WorkerFactory | null = defaultWorkerFactory): Promise<ExportOutcome> {
  const preset = getPreset(request.presetId)
  const report = (progress: ExportProgress) => request.onProgress?.(progress)
  report({ stage: 'prepare', ratio: 0, detail: 'Reading the document' })

  const doc = await prepareDocument({
    title: request.title,
    markdown: request.markdown,
    updatedAt: request.updatedAt,
    allowRemoteImages: request.allowRemoteImages,
    rasterizer: request.rasterizer ?? null,
    signal: request.signal,
    onProgress: progress => report({ stage: 'prepare', ratio: prepareRatio(progress), detail: 'Preparing figures' }),
  })
  throwIfAborted(request.signal)

  const label = FORMAT_META[request.format].label
  report({ stage: 'build', ratio: 0.85, detail: `Building ${label}` })
  const output = await buildOutput(request.format, doc, preset.id, request, factory)
  throwIfAborted(request.signal)

  const filename = `${slugifyFilename(request.title)}-${preset.id}.${output.extension}`
  report({ stage: 'done', ratio: 1, detail: 'Ready' })
  return {
    bytes: output.bytes,
    mime: output.mime,
    filename,
    preset: preset.id,
    fingerprint: doc.fingerprint,
    pages: output.pages,
    preflight: buildPreflight(doc, filename, output.pages),
    doc,
  }
}

import { buildFormat, type LocalExportFormat } from './build'
import type { PreparedDocument } from './prepare'
import type { ExportPreset } from './presets'

/**
 * Module worker that does the heavy build step (zip, layout, serialization)
 * off the main thread, so a long document does not freeze the UI. Charts are
 * rendered on the main thread beforehand because they need the DOM.
 */
export interface WorkerJob {
  id: number
  format: LocalExportFormat
  doc: PreparedDocument
  preset: ExportPreset
}

export type WorkerReply =
  | { id: number; ok: true; bytes: Uint8Array; mime: string; extension: string; pages?: number }
  | { id: number; ok: false; message: string }

interface WorkerScope {
  onmessage: ((event: MessageEvent<WorkerJob>) => void) | null
  postMessage(message: WorkerReply, transfer?: Transferable[]): void
}

const scope = self as unknown as WorkerScope

scope.onmessage = async (event: MessageEvent<WorkerJob>) => {
  const job = event.data
  try {
    const output = await buildFormat(job.format, job.doc, job.preset)
    const reply: WorkerReply = { id: job.id, ok: true, ...output }
    scope.postMessage(reply, [output.bytes.buffer as ArrayBuffer])
  } catch (error) {
    scope.postMessage({ id: job.id, ok: false, message: error instanceof Error ? error.message : 'Export failed' })
  }
}

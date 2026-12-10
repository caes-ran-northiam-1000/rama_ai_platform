import { describe, expect, it } from 'vitest'
import { runExport, buildInWorker, WorkerUnavailableError, slugifyFilename } from '../exportJob'
import { ExportAbortedError } from '../charts'
import { buildFormat } from '../build'
import { getPreset } from '../presets'
import { prepareDocument } from '../prepare'
import type { WorkerJob, WorkerReply } from '../exportWorker'
import JSZip from 'jszip'

const MARKDOWN = '# Plan\n\nSome **content** with a table.\n\n| A | B |\n| - | - |\n| 1 | 2 |'
const args = { title: 'Quarterly Plan!', markdown: MARKDOWN, updatedAt: '2026-03-01T10:00:00Z', useWorker: false }

/** A stand-in Worker that runs the real build function and replies asynchronously, as a browser worker would. */
function fakeWorkerFactory(mode: 'ok' | 'crash' = 'ok') {
  const created: { terminated: boolean }[] = []
  const factory = () => {
    const state = { terminated: false }
    created.push(state)
    let onmessage: ((event: { data: WorkerReply }) => void) | null = null
    let onerror: ((event: { message: string }) => void) | null = null
    const worker = {
      set onmessage(fn: typeof onmessage) { onmessage = fn },
      set onerror(fn: typeof onerror) { onerror = fn },
      postMessage(job: WorkerJob) {
        setTimeout(async () => {
          if (mode === 'crash') {
            onerror?.({ message: 'worker crashed' })
            return
          }
          const out = await buildFormat(job.format, job.doc, job.preset)
          onmessage?.({ data: { id: job.id, ok: true, ...out } })
        }, 0)
      },
      terminate() { state.terminated = true },
    }
    return worker as unknown as Worker
  }
  return { factory, created }
}

describe('runExport', () => {
  it('builds a standalone Markdown file', async () => {
    const outcome = await runExport({ ...args, format: 'markdown', presetId: 'report' }, null)
    expect(outcome.filename).toBe('quarterly-plan-report.md')
    expect(outcome.mime).toBe('text/markdown')
    expect(new TextDecoder().decode(outcome.bytes)).toContain('# Plan')
  })

  it('builds the file and returns a preflight without downloading anything', async () => {
    const outcome = await runExport({ ...args, format: 'docx', presetId: 'board-memo' }, null)
    expect(outcome.filename).toBe('quarterly-plan-board-memo.docx')
    expect(outcome.bytes.length).toBeGreaterThan(0)
    expect(outcome.preflight.requiresConfirmation).toBe(false)
    const zip = await JSZip.loadAsync(outcome.bytes)
    expect(zip.file('word/document.xml')).not.toBeNull()
  })

  it('reports progress from preparation through to done', async () => {
    const stages: string[] = []
    await runExport({ ...args, format: 'html', onProgress: p => stages.push(p.stage) }, null)
    expect(stages[0]).toBe('prepare')
    expect(stages[stages.length - 1]).toBe('done')
    expect(stages).toContain('build')
  })

  it('stops when cancelled and produces no output', async () => {
    const controller = new AbortController()
    controller.abort()
    await expect(runExport({ ...args, format: 'pdf', signal: controller.signal }, null)).rejects.toBeInstanceOf(ExportAbortedError)
  })

  it('uses the worker when available and returns the same bytes as the main thread', async () => {
    const { factory, created } = fakeWorkerFactory('ok')
    const viaWorker = await runExport({ ...args, format: 'pdf', useWorker: true }, factory)
    const inline = await runExport({ ...args, format: 'pdf', useWorker: false }, null)
    expect(created).toHaveLength(1)
    expect(created[0].terminated).toBe(true)
    expect(Buffer.from(viaWorker.bytes).equals(Buffer.from(inline.bytes))).toBe(true)
  })

  it('falls back to the main thread when the worker crashes', async () => {
    const { factory } = fakeWorkerFactory('crash')
    const outcome = await runExport({ ...args, format: 'html', useWorker: true }, factory)
    expect(outcome.bytes.length).toBeGreaterThan(0)
  })

  it('cancels a running worker build and terminates the worker', async () => {
    const controller = new AbortController()
    const created: { terminated: boolean }[] = []
    const factory = () => {
      const state = { terminated: false }
      created.push(state)
      const worker = { onmessage: null, onerror: null, postMessage() { setTimeout(() => controller.abort(), 0) }, terminate() { state.terminated = true } }
      return worker as unknown as Worker
    }
    const doc = await prepareDocument({ title: 't', markdown: '# t', updatedAt: '2026-03-01T10:00:00Z' })
    const job: WorkerJob = { id: 1, format: 'html', doc, preset: getPreset('report') }
    await expect(buildInWorker(job, factory, controller.signal)).rejects.toBeInstanceOf(ExportAbortedError)
    expect(created[0].terminated).toBe(true)
  })

  it('reports worker startup failure as unavailable', async () => {
    const doc = await prepareDocument({ title: 't', markdown: '# t', updatedAt: '2026-03-01T10:00:00Z' })
    const job: WorkerJob = { id: 1, format: 'html', doc, preset: getPreset('report') }
    await expect(buildInWorker(job, () => { throw new Error('no workers') })).rejects.toBeInstanceOf(WorkerUnavailableError)
  })
})

describe('slugifyFilename', () => {
  it('produces safe, lowercase, ASCII filenames', () => {
    expect(slugifyFilename('Café Q3 / Results!')).toBe('cafe-q3-results')
    expect(slugifyFilename('!!!')).toBe('document')
  })
})

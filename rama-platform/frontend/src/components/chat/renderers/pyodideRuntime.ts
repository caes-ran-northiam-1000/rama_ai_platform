/**
 * Shared Pyodide worker runtime. Cold-starting Pyodide costs seconds, so a
 * single worker is kept alive for IDLE_MS after the last run finishes —
 * reopening a Python artifact reuses the warm runtime instead of paying
 * the startup cost again. Concurrent mounts share the worker; message ids
 * keep runs isolated.
 */

export type PyodideWorkerMessage =
  | { type: 'out'; id: number; text: string }
  | { type: 'err'; id: number; text: string }
  | { type: 'done'; id: number }
  | { type: 'error'; id: number; message: string }

const IDLE_MS = 3 * 60 * 1000

let worker: Worker | null = null
let idleTimer: number | undefined
const listeners = new Set<(msg: PyodideWorkerMessage) => void>()

function spawn(): Worker {
  const w = new Worker(new URL('./pyodide.worker.ts', import.meta.url), { type: 'module' })
  w.onmessage = (event: MessageEvent<PyodideWorkerMessage>) => {
    touch()
    for (const fn of listeners) fn(event.data)
  }
  w.onerror = () => { /* surfaced per-run via the run's own error path */ }
  return w
}

function touch() {
  if (idleTimer !== undefined) window.clearTimeout(idleTimer)
  idleTimer = window.setTimeout(() => {
    worker?.terminate()
    worker = null
    idleTimer = undefined
  }, IDLE_MS)
}

/** Returns the shared worker and a detach function for the caller's listener. */
export function acquirePyodideWorker(
  onMessage: (msg: PyodideWorkerMessage) => void,
): { worker: Worker; release: () => void } {
  if (!worker) worker = spawn()
  if (idleTimer !== undefined) {
    window.clearTimeout(idleTimer)
    idleTimer = undefined
  }
  listeners.add(onMessage)
  return {
    worker,
    release: () => {
      listeners.delete(onMessage)
      touch()
    },
  }
}

/** Immediate teardown — used when the worker lease is evicted. */
export function terminatePyodideWorker() {
  if (idleTimer !== undefined) window.clearTimeout(idleTimer)
  idleTimer = undefined
  worker?.terminate()
  worker = null
  listeners.clear()
}

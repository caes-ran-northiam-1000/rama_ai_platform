import { useEffect, useMemo, useRef, useState } from 'react'
import { diffLines, type DiffLine } from './canvas'

const WORKER_THRESHOLD = 20_000 // combined chars — below this the sync diff is instant

interface WorkerResult { type: 'result' | 'error'; id: number; lines?: DiffLine[]; message?: string }

let worker: Worker | null = null
let nextId = 0
const pending = new Map<number, (lines: DiffLine[]) => void>()

function getWorker(): Worker {
  if (!worker) {
    worker = new Worker(new URL('./diff.worker.ts', import.meta.url), { type: 'module' })
    worker.onmessage = (event: MessageEvent<WorkerResult>) => {
      const { id, lines, type, message } = event.data
      const resolve = pending.get(id)
      pending.delete(id)
      if (type === 'result' && lines && resolve) resolve(lines)
      else if (type === 'error') console.warn(`[diff] worker failed: ${message}`)
      // Fall back to a sync diff when the worker errors.
      else if (resolve) {
        const req = lastRequests.get(id)
        if (req) resolve(diffLines(req.before, req.after))
      }
    }
  }
  return worker
}

// Kept for the error fallback path only.
const lastRequests = new Map<number, { before: string; after: string }>()

/** Line diff for Compare view: synchronous for small inputs, Web Worker for
 *  long documents so the UI never blocks on the O(n·m) table. */
export function useDiffLines(before: string, after: string): DiffLine[] {
  const small = before.length + after.length <= WORKER_THRESHOLD
  const syncLines = useMemo(
    () => (small ? diffLines(before, after) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [before, after, small],
  )
  const [asyncLines, setAsyncLines] = useState<DiffLine[] | null>(null)
  const requestRef = useRef(0)

  useEffect(() => {
    if (small) { setAsyncLines(null); return }
    const id = ++requestRef.current
    const token = ++nextId
    lastRequests.set(token, { before, after })
    pending.set(token, lines => {
      if (requestRef.current === id) setAsyncLines(lines)
    })
    getWorker().postMessage({ type: 'diff', id: token, before, after })
    return () => { pending.delete(token); lastRequests.delete(token) }
  }, [before, after, small])

  return small ? syncLines : (asyncLines ?? [])
}

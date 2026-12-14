import { useEffect, useRef, useState } from 'react'
import { useWorkerLease } from '../../../artifacts/runtime/useWorkerLease'
import {
  acquirePyodideWorker, terminatePyodideWorker,
  type PyodideWorkerMessage,
} from './pyodideRuntime'

const TIME_LIMIT_MS = 20_000

/** Runs Python in a shared worker with a time limit and a Stop button.
 *  The worker stays warm for a few minutes after a run (see pyodideRuntime). */
export default function PyodideRunner({ code }: { code: string }) {
  const lease = useWorkerLease('pyodide')
  const [out, setOut] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const attachRef = useRef<(() => void) | null>(null)
  const runRef = useRef(0)
  const timerRef = useRef<number | undefined>(undefined)
  const outCount = useRef(0)

  const finish = (id: number) => {
    if (id !== runRef.current) return
    window.clearTimeout(timerRef.current)
    setBusy(false)
  }

  const stop = (reason: string) => {
    window.clearTimeout(timerRef.current)
    runRef.current += 1
    setBusy(false)
    setErr(reason)
    // Terminating the shared worker cancels the runaway loop; the next run respawns it.
    terminatePyodideWorker()
    attachRef.current?.()
    attachRef.current = null
  }

  const run = () => {
    if (lease.evicted) { lease.rejoin(); return }
    if (busy) return
    const id = ++runRef.current
    setBusy(true)
    setErr('')
    setOut('')
    outCount.current = 0

    attachRef.current?.()
    const { worker, release } = acquirePyodideWorker((msg: PyodideWorkerMessage) => {
      if (msg.id !== runRef.current) return
      if (msg.type === 'out' || msg.type === 'err') {
        outCount.current += 1
        setOut(prev => prev + msg.text)
      } else if (msg.type === 'done') {
        if (!outCount.current) setOut('(no output)')
        finish(id)
      } else {
        setErr(msg.message)
        finish(id)
      }
    })
    attachRef.current = release
    worker.onerror = event => {
      setErr(event.message || 'The Python worker failed.')
      terminatePyodideWorker()
      attachRef.current?.()
      attachRef.current = null
      finish(id)
    }
    timerRef.current = window.setTimeout(
      () => stop(`Stopped: the code ran longer than ${TIME_LIMIT_MS / 1000} seconds.`),
      TIME_LIMIT_MS,
    )
    worker.postMessage({ type: 'run', id, code })
  }

  useEffect(() => {
    const unregister = lease.registerTeardown(() => {
      window.clearTimeout(timerRef.current)
      terminatePyodideWorker()
      attachRef.current?.()
      attachRef.current = null
    })
    return () => {
      unregister()
      window.clearTimeout(timerRef.current)
      attachRef.current?.()
      attachRef.current = null
    }
  }, [lease.registerTeardown])

  return (
    <div className="cv-pyodide">
      <div className="cv-pyodide-actions">
        <button
          type="button"
          className="cv-primary"
          onClick={run}
          disabled={busy && !lease.evicted}
        >
          {lease.evicted ? 'Resume Python runtime' : busy ? 'Running…' : 'Run Python'}
        </button>
        {busy && (
          <button type="button" className="cv-secondary" onClick={() => stop('Stopped by you.')}>
            Stop
          </button>
        )}
      </div>
      {(out || err) && (
        <pre className="cv-term" aria-live="polite">{out}{err ? `\n${err}` : ''}</pre>
      )}
    </div>
  )
}

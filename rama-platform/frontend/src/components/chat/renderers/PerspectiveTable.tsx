import { useEffect, useMemo, useRef, useState } from 'react'
import { useWorkerLease } from '../../../artifacts/runtime/useWorkerLease'

interface Spec { columns?: string[]; rows?: Record<string, unknown>[]; data?: Record<string, unknown>[] }

/** Data grid with pivot tools. Worker, table and viewer are released on unmount. */
export default function PerspectiveTable({ spec, dark }: { spec: Spec; dark?: boolean }) {
  const host = useRef<HTMLDivElement>(null)
  const [err, setErr] = useState('')
  const lease = useWorkerLease('perspective')
  const data = useMemo(() => spec.rows ?? spec.data ?? [], [spec.rows, spec.data])

  useEffect(() => {
    const el = host.current
    if (lease.evicted || !el || !data.length) return

    let cancelled = false
    let worker: any = null
    let table: any = null
    let viewer: any = null

    void (async () => {
      try {
        const mod: any = await import('@finos/perspective')
        const perspective = mod.default ?? mod
        await import('@finos/perspective-viewer')
        if (dark) {
          await import('@finos/perspective-viewer/dist/css/pro-dark.css').catch(() => undefined)
        } else {
          await import('@finos/perspective-viewer/dist/css/pro.css').catch(() => undefined)
        }
        if (cancelled) return

        worker = perspective.worker()
        table = await worker.table(data)
        if (cancelled) {
          table.delete?.()
          worker.terminate?.()
          return
        }

        viewer = document.createElement('perspective-viewer')
        viewer.setAttribute('theme', dark ? 'Pro Dark' : 'Pro Light')
        viewer.style.width = '100%'
        viewer.style.height = '420px'
        el.replaceChildren(viewer)
        await viewer.load(table)
      } catch (e) {
        if (!cancelled) setErr(e instanceof Error ? e.message : String(e))
      }
    })()

    return () => {
      cancelled = true
      viewer?.remove?.()
      table?.delete?.()
      worker?.terminate?.()
    }
  }, [lease.evicted, dark, data])

  if (err) return <p className="cv-empty">Perspective failed to load: {err}</p>
  if (lease.evicted) {
    return <button type="button" className="cv-secondary" onClick={lease.rejoin} style={{ padding: 12 }}>Data grid paused — click to resume</button>
  }
  return <div ref={host} style={{ width: '100%', height: 420 }} />
}

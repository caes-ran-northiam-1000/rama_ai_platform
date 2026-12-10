import { useEffect, useRef, useState } from 'react'
import { useWebglLease } from '../../../artifacts/runtime/useWebglLease'
import { loadLocalRenderer } from '../../../lib/localRendererScript'

interface MolSpec { pdb?: string; pdbData?: string; style?: string }

const STYLES = new Set(['cartoon', 'stick', 'sphere', 'line'])
const PDB_ID = /^[0-9][a-z0-9]{3}$/i

// Bundled from the 3dmol package; no runtime <script> from a third-party host.
let molPromise: Promise<any> | null = null
function loadMol(): Promise<any> {
  if (!molPromise) {
    molPromise = loadLocalRenderer<any>('/vendor/3dmol.js', '3Dmol')
      .catch(error => { molPromise = null; throw error })
  }
  return molPromise
}

/** 3Dmol viewer for PDB structures. spec: { pdb: '4HHB' | pdbData, style?: 'cartoon'|'stick'|'sphere'|'line' } */
export default function MolViewer({ spec, dark }: { spec: MolSpec; dark?: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  const lease = useWebglLease('molviewer')
  const [error, setError] = useState('')
  const style = STYLES.has(spec.style ?? '') ? (spec.style as string) : 'cartoon'

  useEffect(() => {
    if (lease.evicted) return
    const el = ref.current
    if (!el) return
    let cancelled = false
    let viewer: any = null
    setError('')

    void (async () => {
      try {
        if (!spec.pdbData && !(spec.pdb && PDB_ID.test(spec.pdb))) {
          setError('No structure to show. Provide a 4-character PDB id or pdbData.')
          return
        }
        const $3Dmol = await loadMol()
        if (cancelled) return
        viewer = $3Dmol.createViewer(el, { backgroundColor: dark ? '#0f172a' : '#ffffff' })
        if (spec.pdbData) viewer.addModel(spec.pdbData, 'pdb')
        else viewer.addModel(`pdb:${spec.pdb}`, 'pdb')
        viewer.setStyle({}, { [style]: { color: 'spectrum' } })
        viewer.zoomTo()
        viewer.render()
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : 'The structure could not be loaded.')
      }
    })()

    return () => {
      cancelled = true
      try { viewer?.clear?.() } catch { /* viewer already gone */ }
      el.replaceChildren()
    }
  }, [lease.evicted, spec.pdb, spec.pdbData, style, dark])

  if (lease.evicted) {
    return <div data-webgl="molviewer" style={{ width: '100%', height: 460, display: 'grid', placeItems: 'center', color: '#94a3b8', fontSize: 12 }}>Structure paused — scroll into view to resume</div>
  }
  return (
    <div>
      <div ref={ref} data-webgl="molviewer" style={{ width: '100%', height: 460, position: 'relative' }} />
      {error && <div role="alert" className="cv-notice is-error"><strong>Structure unavailable.</strong><div className="cv-notice-body">{error}</div></div>}
    </div>
  )
}

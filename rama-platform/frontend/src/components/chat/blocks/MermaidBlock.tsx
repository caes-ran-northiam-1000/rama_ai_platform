import { useEffect, useState } from 'react'
import type { FenceProps } from '../RichBlock'
import { RichBlock } from '../RichBlock'
import { SafeSvg } from '../SafeSvg'
import { loadLocalRenderer } from '../../../lib/localRendererScript'

const MAX_CODE = 6000

type MermaidApi = {
  initialize: (cfg: Record<string, unknown>) => void
  render: (id: string, code: string) => Promise<{ svg: string }>
  parse?: (code: string, opts?: { suppressErrors?: boolean }) => Promise<unknown> | unknown
}
let mermaidPromise: Promise<MermaidApi> | null = null

function loadMermaid(): Promise<MermaidApi> {
  if (!mermaidPromise) {
    mermaidPromise = loadLocalRenderer<MermaidApi>('/vendor/mermaid.min.js', 'mermaid')
      .catch(err => { mermaidPromise = null; throw err })
  }
  return mermaidPromise
}

// theme is re-read on every render so light/dark switches take effect
function currentTheme(): 'dark' | 'default' {
  const dark = window.matchMedia?.('(prefers-color-scheme: dark)').matches
    || document.documentElement.dataset.theme === 'dark'
  return dark ? 'dark' : 'default'
}

// serialize renders — mermaid's DOM ids are global, concurrent renders collide
let renderQueue: Promise<unknown> = Promise.resolve()
function enqueue<T>(fn: () => Promise<T>): Promise<T> {
  const p = renderQueue.then(fn, fn)
  renderQueue = p.then(() => undefined, () => undefined)
  return p
}

export function MermaidBlock({ code, complete, lang }: FenceProps) {
  const [svg, setSvg] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const [zoom, setZoom] = useState(false)

  useEffect(() => {
    if (!complete || failed) return
    if (code.length > MAX_CODE) { setFailed(true); return }
    let alive = true
    const renderId = 'm' + crypto.randomUUID().replace(/-/g, '')
    enqueue(async () => {
      const m = await loadMermaid()
      m.initialize({ startOnLoad: false, securityLevel: 'strict', theme: currentTheme() })
      if (m.parse) await m.parse(code, { suppressErrors: true })
      return m.render(renderId, code)
    })
      .then(({ svg: out }) => { if (alive) setSvg(out) })
      .catch(() => {
        // mermaid appends a stray error diagram to <body> with id 'd'+renderId
        document.getElementById('d' + renderId)?.remove()
        if (alive) setFailed(true)
      })
    return () => { alive = false }
  }, [code, complete, failed])

  useEffect(() => {
    if (!zoom) return
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setZoom(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [zoom])

  if (failed) {
    return <pre className="code-block"><code>{code}</code></pre>
  }

  return <RichBlock title="diagram" minHeight={260} complete={complete && !!svg} source={code} lang={lang}>
    <div className="mermaid-preview">
      <button type="button" className="rb-diagram-zoom" onClick={() => setZoom(true)} aria-label="Inspect diagram">Expand diagram</button>
      <SafeSvg svg={svg ?? ''} className="mermaid-out" />
    </div>
    {zoom && <div className="rb-lightbox rb-diagram-lightbox" role="dialog" aria-modal="true" aria-label="Diagram preview" onClick={() => setZoom(false)}>
      <button type="button" className="rb-lightbox-close" onClick={() => setZoom(false)} aria-label="Close diagram preview">×</button>
      <div onClick={event => event.stopPropagation()}><SafeSvg svg={svg ?? ''} className="mermaid-out" /></div>
    </div>}
  </RichBlock>
}

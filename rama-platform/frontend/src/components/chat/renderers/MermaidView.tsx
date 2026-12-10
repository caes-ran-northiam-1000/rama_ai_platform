import { useEffect, useId, useState } from 'react'
import { loadLocalRenderer } from '../../../lib/localRendererScript'

type MermaidApi = {
  initialize: (cfg: Record<string, unknown>) => void
  render: (id: string, code: string) => Promise<{ svg: string }>
}
let mermaidPromise: Promise<MermaidApi> | null = null
function loadMermaid(): Promise<MermaidApi> {
  if (!mermaidPromise) {
    mermaidPromise = loadLocalRenderer<MermaidApi>('/vendor/mermaid.min.js', 'mermaid')
      .catch(error => { mermaidPromise = null; throw error })
  }
  return mermaidPromise
}

// Render cache: mermaid.render is expensive and the same source re-renders
// every time a panel is reopened. Keyed by theme + source hash, capped.
const CACHE_MAX = 50
const cache = new Map<string, string>()

function hashSource(source: string): string {
  let h = 2166136261
  for (let i = 0; i < source.length; i += 1) {
    h ^= source.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return (h >>> 0).toString(36)
}

function cachedRender(mermaid: MermaidApi, key: string, source: string, id: string): Promise<string> {
  const hit = cache.get(key)
  if (hit) return Promise.resolve(hit)
  return mermaid.render(id, source).then(({ svg }) => {
    if (cache.size >= CACHE_MAX) cache.delete(cache.keys().next().value!)
    cache.set(key, svg)
    return svg
  })
}

/** Mermaid diagram rendered to SVG with strict security (DOMPurify-sanitised output). */
export default function MermaidView({ source, dark }: { source: string; dark?: boolean }) {
  const reactId = useId().replace(/[^a-zA-Z0-9]/g, '')
  const [svg, setSvg] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    setError('')
    const theme = dark ? 'dark' : 'default'
    const key = `${theme}:${hashSource(source)}`
    const hit = cache.get(key)
    if (hit) { setSvg(hit); return }
    void loadMermaid().then(mermaid => {
      mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme })
      return cachedRender(mermaid, key, source, `mmd${reactId}`)
    })
      .then(rendered => { if (!cancelled) setSvg(rendered) })
      .catch((err: unknown) => {
        if (cancelled) return
        setSvg('')
        setError(err instanceof Error ? err.message : 'Invalid diagram')
      })
    return () => { cancelled = true }
  }, [source, dark, reactId])

  if (error) {
    return (
      <div role="alert" className="cv-notice is-error">
        <strong>Diagram could not be rendered.</strong>
        <div className="cv-notice-body">{error}</div>
        <pre className="cv-term">{source}</pre>
      </div>
    )
  }
  return <div className="cv-mermaid" dangerouslySetInnerHTML={{ __html: svg }} />
}

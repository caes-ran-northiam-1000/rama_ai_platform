import { Component, memo, Suspense, useEffect, type ReactNode } from 'react'
import { getDefinition } from '../registry'
import { earlyType } from '../runtime/earlyType'
import { preloadRenderer, rendererFor } from '../runtime/loader'
import { useArtifact } from './useArtifact'
import ViewportGate from './ViewportGate'
import { trackArtifact } from '../runtime/telemetry'
import { useEffect as useFx, useRef as useRf } from 'react'

class Boundary extends Component<{ children: ReactNode; resetKey?: string }, { err?: Error }> {
  state = { err: undefined as Error | undefined }
  static getDerivedStateFromError(err: Error) { return { err } }
  componentDidUpdate(p: { resetKey?: string }) { if (p.resetKey !== this.props.resetKey && this.state.err) this.setState({ err: undefined }) }
  render() { return this.state.err ? <pre className="cv-empty">Renderer failed: {this.state.err.message}</pre> : this.props.children }
}

export const ArtifactHost = memo(function ArtifactHost({ raw, closed, onFix }: { raw: string; closed: boolean; onFix?: (prompt: string) => void }) {
  const early = earlyType(raw)
  useEffect(() => { if (early) preloadRenderer(early) }, [early])
  const state = useArtifact(raw, closed)
  const lastTracked = useRf<string>('')
  useFx(() => {
    const key = `${state.phase}:${state.phase === 'ready' ? state.type : state.phase === 'failed' ? state.reason : ''}`
    if (lastTracked.current === key) return
    lastTracked.current = key
    if (state.phase === 'ready') trackArtifact({ type: state.type, outcome: 'ready' })
    else if (state.phase === 'failed') trackArtifact({ type: earlyType(raw) ?? 'unknown', outcome: 'failed', reason: state.reason })
  }, [state, raw, early])
  if (state.phase === 'streaming') {
    const label = (early && getDefinition(early)?.label) || 'Artifact'
    return <div className="cv-render-loading">Building {label}… {Math.round(state.bytes / 1024)} KB</div>
  }
  if (state.phase === 'failed') {
    return (
      <details className="cv-empty" open={state.reason !== 'unknown-type'}>
        <summary>Artifact unavailable ({state.reason})</summary>
        <pre style={{ whiteSpace: 'pre-wrap', fontSize: 11 }}>{state.detail ?? raw.slice(0, 2000)}</pre>
        {onFix && (
          <button type="button" className="cv-secondary" style={{ marginTop: 8 }}
            onClick={() => onFix(`This artifact spec failed validation (${state.reason}${state.detail ? `: ${state.detail}` : ''}). Return ONLY the corrected artifact JSON.\n\nFailed JSON:\n${raw.slice(0, 8000)}`)}>
            Fix this artifact
          </button>
        )}
      </details>
    )
  }
  const Renderer = rendererFor(state.type)
  const env = state.envelope
  return (
    <figure aria-label={env.summary || env.title} style={{ margin: 0 }}>
      <Boundary resetKey={env.id}>
        <Suspense fallback={<div className="cv-render-loading">Loading {env.title}…</div>}>
          <ViewportGate viewKey={env.id}>
            <Renderer spec={state.spec as never} content={state.type === 'mindmap' ? String((state.spec as Record<string, unknown>)?.markdown ?? '') : raw} />
          </ViewportGate>
        </Suspense>
      </Boundary>
    </figure>
  )
})

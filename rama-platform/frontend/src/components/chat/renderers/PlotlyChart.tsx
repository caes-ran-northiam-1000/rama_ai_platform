import { useEffect, useState, type ComponentType } from 'react'
import { useWebglLease } from '../../../artifacts/runtime/useWebglLease'
import { loadLocalRenderer } from '../../../lib/localRendererScript'

type PlotlyApi = Record<string, unknown>
type PlotProps = { data: never[]; layout: Record<string, unknown>; config: Record<string, unknown>; style: Record<string, string> }

export default function PlotlyChart({ spec }: { spec: Record<string, unknown> }) {
  const lease = useWebglLease('plotly')
  const [Plot, setPlot] = useState<ComponentType<PlotProps> | null>(null)
  const [rendererError, setRendererError] = useState('')
  const data = Array.isArray(spec.data) ? spec.data : []
  const layout = (spec.layout ?? {}) as Record<string, unknown>

  useEffect(() => {
    if (lease.evicted || Plot || rendererError) return
    let active = true
    void Promise.all([
      loadLocalRenderer<PlotlyApi>('/vendor/plotly.min.js', 'Plotly'),
      import('react-plotly.js/factory'),
    ]).then(([plotly, factory]) => {
      if (active) setPlot(() => factory.default(plotly as never) as ComponentType<PlotProps>)
    }).catch(error => {
      if (active) setRendererError(error instanceof Error ? error.message : 'Chart rendering is unavailable.')
    })
    return () => { active = false }
  }, [lease.evicted, Plot, rendererError])

  if (lease.evicted) {
    return <div data-webgl="plotly" style={{ width: '100%', height: 420, display: 'grid', placeItems: 'center', color: '#94a3b8', fontSize: 12 }}>Chart paused — scroll into view to resume</div>
  }
  if (rendererError) return <div className="cv-notice is-error" role="alert">
    <strong>Chart renderer unavailable.</strong><div className="cv-notice-body">{rendererError}</div>
  </div>
  if (!Plot) return <div className="cv-render-loading" role="status">Loading chart renderer…</div>
  return (
    <div data-webgl="plotly" className="cv-plotly" style={{ width: '100%', height: 420 }}>
      <Plot
        data={data as never}
        layout={{ autosize: true, margin: { t: 30, r: 20, b: 40, l: 50 }, ...layout } as never}
        config={{ responsive: true, displaylogo: false }}
        style={{ width: '100%', height: '100%' }}
      />
    </div>
  )
}

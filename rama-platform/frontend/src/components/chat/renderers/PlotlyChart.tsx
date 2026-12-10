import createPlotlyComponent from 'react-plotly.js/factory'
import Plotly from 'plotly.js-dist-min'
import { useWebglLease } from '../../../artifacts/runtime/useWebglLease'

// One Plotly build (plotly.js-dist-min) shared through the factory, so the
// bundle does not carry a second copy via react-plotly.js.
const Plot = createPlotlyComponent(Plotly as never)

export default function PlotlyChart({ spec }: { spec: Record<string, unknown> }) {
  const lease = useWebglLease('plotly')
  const data = Array.isArray(spec.data) ? spec.data : []
  const layout = (spec.layout ?? {}) as Record<string, unknown>

  if (lease.evicted) {
    return <div data-webgl="plotly" style={{ width: '100%', height: 420, display: 'grid', placeItems: 'center', color: '#94a3b8', fontSize: 12 }}>Chart paused — scroll into view to resume</div>
  }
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

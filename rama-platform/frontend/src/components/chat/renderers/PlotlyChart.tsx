import { useEffect, useRef, useState, type ComponentType } from 'react'
import { useWebglLease } from '../../../artifacts/runtime/useWebglLease'
import { loadLocalRenderer } from '../../../lib/localRendererScript'
import { plotlyCsv } from './plotlyExport'

type PlotlyApi = Record<string, unknown> & {
  toImage?: (node: HTMLElement, options: { format: 'png'; width: number; height: number; scale: number }) => Promise<string>
}
type PlotProps = { data: never[]; layout: Record<string, unknown>; config: Record<string, unknown>; style: Record<string, string> }

export default function PlotlyChart({ spec }: { spec: Record<string, unknown> }) {
  const lease = useWebglLease('plotly')
  const [Plot, setPlot] = useState<ComponentType<PlotProps> | null>(null)
  const [plotly, setPlotly] = useState<PlotlyApi | null>(null)
  const [rendererError, setRendererError] = useState('')
  const [exportBusy, setExportBusy] = useState(false)
  const [exportError, setExportError] = useState('')
  const rootRef = useRef<HTMLDivElement>(null)
  const data = Array.isArray(spec.data) ? spec.data : []
  const layout = (spec.layout ?? {}) as Record<string, unknown>
  const csv = plotlyCsv(spec)

  useEffect(() => {
    if (lease.evicted || Plot || rendererError) return
    let active = true
    void Promise.all([
      loadLocalRenderer<PlotlyApi>('/vendor/plotly.min.js', 'Plotly'),
      import('react-plotly.js/factory'),
    ]).then(([api, factory]) => {
      if (!active) return
      setPlotly(api)
      setPlot(() => factory.default(api as never) as ComponentType<PlotProps>)
    }).catch(error => {
      if (active) setRendererError(error instanceof Error ? error.message : 'Chart rendering is unavailable.')
    })
    return () => { active = false }
  }, [lease.evicted, Plot, rendererError])

  const download = (filename: string, blob: Blob) => {
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url; anchor.download = filename; anchor.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const exportCsv = () => {
    if (csv) download('rama-chart.csv', new Blob([`\uFEFF${csv}`], { type: 'text/csv;charset=utf-8' }))
  }
  const exportPng = async () => {
    const graph = rootRef.current?.querySelector('.js-plotly-plot')
    if (!graph || !plotly?.toImage) return
    setExportBusy(true); setExportError('')
    try {
      const image = await plotly.toImage(graph as HTMLElement, { format: 'png', width: 1200, height: 700, scale: 2 })
      const [header, encoded] = image.split(',', 2)
      if (!header?.startsWith('data:image/png;base64') || !encoded) throw new Error('Chart image could not be prepared.')
      const binary = atob(encoded)
      const bytes = Uint8Array.from(binary, char => char.charCodeAt(0))
      download('rama-chart.png', new Blob([bytes], { type: 'image/png' }))
    } catch (error) {
      setExportError(error instanceof Error ? error.message : 'Chart image export failed.')
    } finally { setExportBusy(false) }
  }

  if (lease.evicted) {
    return <div data-webgl="plotly" style={{ width: '100%', height: 420, display: 'grid', placeItems: 'center', color: '#94a3b8', fontSize: 12 }}>Chart paused — scroll into view to resume</div>
  }
  if (rendererError) return <div className="cv-notice is-error" role="alert">
    <strong>Chart renderer unavailable.</strong><div className="cv-notice-body">{rendererError}</div>
  </div>
  if (!Plot) return <div className="cv-render-loading" role="status">Loading chart renderer…</div>
  return (
    <div ref={rootRef} data-webgl="plotly" className="cv-plotly" style={{ width: '100%', height: 460 }}>
      <div className="cv-plotly-toolbar" aria-label="Chart exports">
        <button type="button" onClick={exportCsv} disabled={!csv}>Download CSV</button>
        <button type="button" onClick={() => void exportPng()} disabled={exportBusy || !plotly?.toImage}>{exportBusy ? 'Preparing PNG…' : 'Download PNG'}</button>
      </div>
      {exportError && <div className="cv-notice is-error" role="alert">{exportError}</div>}
      <Plot
        data={data as never}
        layout={{ autosize: true, margin: { t: 30, r: 20, b: 40, l: 50 }, ...layout } as never}
        config={{ responsive: true, displaylogo: false }}
        style={{ width: '100%', height: 'calc(100% - 32px)' }}
      />
    </div>
  )
}

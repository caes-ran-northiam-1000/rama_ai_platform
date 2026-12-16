import { useEffect, useRef, useState, type ComponentType } from 'react'
import { useWebglLease } from '../../../artifacts/runtime/useWebglLease'
import { loadLocalRenderer } from '../../../lib/localRendererScript'
import { plotlyCsv } from './plotlyExport'
import { api } from '../../../lib/api/client'

type PlotlyApi = Record<string, unknown> & {
  toImage?: (node: HTMLElement, options: { format: 'png' | 'svg'; width: number; height: number; scale: number }) => Promise<string>
}
type PlotProps = { data: never[]; layout: Record<string, unknown>; config: Record<string, unknown>; style: Record<string, string> }

export default function PlotlyChart({ spec }: { spec: Record<string, unknown> }) {
  const lease = useWebglLease('plotly')
  const [Plot, setPlot] = useState<ComponentType<PlotProps> | null>(null)
  const [plotly, setPlotly] = useState<PlotlyApi | null>(null)
  const [rendererError, setRendererError] = useState('')
  const [exportBusy, setExportBusy] = useState(false)
  const [exportError, setExportError] = useState('')
  const [workingSpec, setWorkingSpec] = useState(spec)
  const [editorOpen, setEditorOpen] = useState(false)
  const [editorText, setEditorText] = useState(() => JSON.stringify(spec, null, 2))
  const [editError, setEditError] = useState('')
  const [saveBusy, setSaveBusy] = useState(false)
  const [saveStatus, setSaveStatus] = useState('')
  const rootRef = useRef<HTMLDivElement>(null)
  const data = Array.isArray(workingSpec.data) ? workingSpec.data : []
  const layout = (workingSpec.layout ?? {}) as Record<string, unknown>
  const csv = plotlyCsv(workingSpec)

  useEffect(() => {
    setWorkingSpec(spec)
    setEditorText(JSON.stringify(spec, null, 2))
    setEditError('')
  }, [spec])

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
  const exportSvg = async () => {
    const graph = rootRef.current?.querySelector('.js-plotly-plot')
    if (!graph || !plotly?.toImage) return
    setExportBusy(true); setExportError('')
    try {
      const image = await plotly.toImage(graph as HTMLElement, { format: 'svg', width: 1200, height: 700, scale: 1 })
      const comma = image.indexOf(',')
      if (comma < 0 || !image.startsWith('data:image/svg+xml')) throw new Error('Chart SVG could not be prepared.')
      const encoded = image.slice(comma + 1)
      const svg = image.startsWith('data:image/svg+xml;base64')
        ? atob(encoded)
        : decodeURIComponent(encoded)
      download('rama-chart.svg', new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }))
    } catch (error) {
      setExportError(error instanceof Error ? error.message : 'Chart SVG export failed.')
    } finally { setExportBusy(false) }
  }
  const exportPdf = async () => {
    const graph = rootRef.current?.querySelector('.js-plotly-plot')
    if (!graph || !plotly?.toImage) return
    setExportBusy(true); setExportError('')
    try {
      const image = await plotly.toImage(graph as HTMLElement, { format: 'png', width: 1200, height: 700, scale: 2 })
      const { jsPDF } = await import('jspdf')
      const pdf = new jsPDF({ orientation: 'landscape', unit: 'pt', format: [840, 490] })
      pdf.addImage(image, 'PNG', 0, 0, 840, 490)
      download('rama-chart.pdf', pdf.output('blob'))
    } catch (error) {
      setExportError(error instanceof Error ? error.message : 'Chart PDF export failed.')
    } finally { setExportBusy(false) }
  }
  const applyChartSpec = () => {
    try {
      const parsed: unknown = JSON.parse(editorText)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)
        || !Array.isArray((parsed as Record<string, unknown>).data)) {
        throw new Error('A chart spec must be an object with a data array.')
      }
      const next = parsed as Record<string, unknown>
      setWorkingSpec(next)
      setEditorText(JSON.stringify(next, null, 2))
      setEditError('')
      setEditorOpen(false)
    } catch (error) {
      setEditError(error instanceof Error ? error.message : 'Chart spec is invalid JSON.')
    }
  }
  const exportSpec = () => download(
    'rama-chart.json',
    new Blob([JSON.stringify(workingSpec, null, 2)], { type: 'application/json' }),
  )
  const saveEditedChart = async () => {
    setSaveBusy(true)
    setSaveStatus('')
    try {
      const artifact = await api.artifacts.create(
        'Edited chart',
        'chart',
        JSON.stringify(workingSpec, null, 2),
        { viz: 'plotly', saved_from: 'chart-editor', saved_at: new Date().toISOString() },
      )
      setSaveStatus(`Saved to Files · ${artifact.id}`)
    } catch (error) {
      setExportError(error instanceof Error ? error.message : 'The edited chart could not be saved.')
    } finally { setSaveBusy(false) }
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
      <div className="cv-plotly-toolbar" aria-label="Chart actions">
        <button type="button" onClick={exportCsv} disabled={!csv}>Download CSV</button>
        <button type="button" onClick={() => void exportPng()} disabled={exportBusy || !plotly?.toImage}>{exportBusy ? 'Preparing PNG…' : 'Download PNG'}</button>
        <button type="button" onClick={() => void exportSvg()} disabled={exportBusy || !plotly?.toImage}>{exportBusy ? 'Preparing export…' : 'Download SVG'}</button>
        <button type="button" onClick={() => void exportPdf()} disabled={exportBusy || !plotly?.toImage}>{exportBusy ? 'Preparing export…' : 'Download PDF'}</button>
        <button type="button" onClick={exportSpec}>Download chart spec</button>
        <button type="button" onClick={() => void saveEditedChart()} disabled={saveBusy}>{saveBusy ? 'Saving chart…' : 'Save chart to Files'}</button>
        <button type="button" onClick={() => {
          setEditorText(JSON.stringify(workingSpec, null, 2))
          setEditError('')
          setEditorOpen(open => !open)
        }}>{editorOpen ? 'Close editor' : 'Edit chart data and labels'}</button>
      </div>
      {exportError && <div className="cv-notice is-error" role="alert">{exportError}</div>}
      {saveStatus && <div className="cv-notice" role="status">{saveStatus}</div>}
      {editorOpen && <section className="cv-plotly-editor" aria-label="Edit chart specification">
        <label>Chart JSON
          <textarea value={editorText} rows={10} spellCheck={false}
            onChange={event => setEditorText(event.target.value)} />
        </label>
        {editError && <p role="alert">{editError}</p>}
        <button type="button" onClick={applyChartSpec}>Apply chart edits</button>
        <p>Edits apply to this view. Download the chart spec to keep a copy.</p>
      </section>}
      <Plot
        data={data as never}
        layout={{ autosize: true, margin: { t: 30, r: 20, b: 40, l: 50 }, ...layout } as never}
        config={{ responsive: true, displaylogo: false }}
        style={{ width: '100%', height: 'calc(100% - 32px)' }}
      />
    </div>
  )
}

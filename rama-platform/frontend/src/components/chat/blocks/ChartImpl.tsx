import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ResponsiveContainer, BarChart, Bar, LineChart, Line, AreaChart, Area, PieChart, Pie, Cell,
  XAxis, YAxis, Tooltip, Legend, ScatterChart, Scatter, CartesianGrid,
} from 'recharts'
import type { ChartSpecT } from './ChartBlock'
import InteractiveTable from '../InteractiveTable'

function cssVar(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

function palette() {
  return [
    cssVar('--accent', '#4a5d52'),
    cssVar('--accent-line', '#7a8f80'),
    cssVar('--muted', '#6d6862'),
    cssVar('--surface-3', '#ebe8e3'),
    '#b0714f', '#5b7a8c', '#8c5b7a', '#7a8c5b',
  ]
}

// bump on OS dark-mode flips AND app theme/mode attribute changes (AppStore writes
// data-theme / data-mode on documentElement)
function useThemeVersion() {
  const [v, setV] = useState(0)
  useEffect(() => {
    const bump = () => setV(x => x + 1)
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    mq.addEventListener?.('change', bump)
    const mo = new MutationObserver(bump)
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-mode'] })
    return () => { mq.removeEventListener?.('change', bump); mo.disconnect() }
  }, [])
  return v
}

// animate only the first time a given spec renders — remounts (e.g. tab switch,
// re-stream of identical spec) render statically
const seenCharts = new Set<string>()
function specHash(spec: ChartSpecT): string {
  const s = JSON.stringify(spec)
  let h = 0x811c9dc5
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) }
  return (h >>> 0).toString(36)
}

// ---- CSV / PNG export helpers ----

const NUMERIC_CELL = /^[+\-]?\s*[$€£¥]?\s*\d[\d,]*(?:\.\d+)?\s*(?:%|[kKmMbB])?$/
function looksNumeric(t: string): boolean {
  return NUMERIC_CELL.test(t.trim()) && Number.isFinite(parseFloat(t.replace(/[^0-9.+-]/g, '')))
}
function csvCell(v: unknown): string {
  let t = v == null ? '' : String(v).trim()
  if (!looksNumeric(t) && /^[=+\-@\t\r]/.test(t)) t = `'${t}`
  return /[",\n\r]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t
}

function specToCsv(spec: ChartSpecT): string {
  const header = [spec.x, ...spec.series.map(s => s.name)]
  const keys = [spec.x, ...spec.series.map(s => s.key)]
  const lines = [header.map(csvCell).join(',')]
  for (const row of spec.data) lines.push(keys.map(k => csvCell(row[k])).join(','))
  return lines.join('\r\n')
}

async function svgToPngBlob(svg: SVGSVGElement): Promise<Blob | null> {
  const { width, height } = svg.getBoundingClientRect()
  if (!width || !height) return null
  let src = new XMLSerializer().serializeToString(svg)
  if (!src.includes('xmlns=')) src = src.replace('<svg', '<svg xmlns="http://www.w3.org/2000/svg"')
  const url = URL.createObjectURL(new Blob([src], { type: 'image/svg+xml;charset=utf-8' }))
  try {
    const img = new Image()
    await new Promise<void>((res, rej) => { img.onload = () => res(); img.onerror = rej; img.src = url })
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(width * 2)
    canvas.height = Math.round(height * 2)
    const ctx = canvas.getContext('2d')
    if (!ctx) return null
    ctx.fillStyle = cssVar('--surface', '#ffffff')
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
    return await new Promise<Blob | null>(res => canvas.toBlob(res, 'image/png'))
  } finally {
    URL.revokeObjectURL(url)
  }
}

function DataTable({ spec }: { spec: ChartSpecT }) {
  const cols = useMemo(() => {
    const keys = new Set<string>([spec.x])
    spec.series.forEach(s => keys.add(s.key))
    return [...keys]
  }, [spec])
  return <details className="chart-data"><summary>Data table</summary>
    <InteractiveTable label="Chart data" columns={cols.map(c => spec.series.find(s => s.key === c)?.name ?? c)}
      rows={spec.data.map(row => cols.map(c => row[c] as string | number | null))} />
  </details>
}

export default function ChartImpl({ spec }: { spec: ChartSpecT }) {
  const theme = useThemeVersion()
  const wrapRef = useRef<HTMLDivElement>(null)
  const [done, setDone] = useState<'' | 'csv' | 'png'>('')
  const flash = (k: 'csv' | 'png') => { setDone(k); setTimeout(() => setDone(d => (d === k ? '' : d)), 1400) }

  // resolved on mount and re-resolved whenever the theme/mode changes
  const colors = useMemo(palette, [theme])
  const text = cssVar('--text', '#1d1c1a')
  const muted = cssVar('--muted', '#6d6862')
  const border = cssVar('--border', '#e4e0da')
  const tick = { fill: muted, fontSize: 11 }
  const tooltipStyle = { background: cssVar('--surface', '#fff'), border: `1px solid ${border}`, borderRadius: 8, fontSize: 12, color: text }
  const legendStyle = { fontSize: 12, color: muted }
  const grid = <CartesianGrid stroke={border} strokeDasharray="3 3" vertical={false} />
  const axes = <><XAxis dataKey={spec.x} tick={tick} /><YAxis tick={tick} width={44} /></>

  const animate = useMemo(() => {
    const h = specHash(spec)
    if (seenCharts.has(h)) return false
    seenCharts.add(h)
    return true
  }, [spec])

  const copyCsv = () => {
    void navigator.clipboard.writeText(specToCsv(spec))
      .then(() => flash('csv'))
      .catch(() => {})
  }

  const copyPng = async () => {
    const svg = wrapRef.current?.querySelector('.recharts-wrapper svg') as SVGSVGElement | null
    if (!svg) return
    try {
      const blob = await svgToPngBlob(svg)
      if (!blob) return
      if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
        try {
          await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
          flash('png')
          return
        } catch { /* fall through to download */ }
      }
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = 'chart.png'
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 4000)
    } catch { /* export is best-effort */ }
  }

  let chart
  if (spec.type === 'pie') {
    const key = spec.series[0].key
    // recharts renders nulls as gaps for cartesian charts; pie slices need real values
    const pieData = spec.data.filter(row => row[key] != null && row[key] !== '')
    chart = <PieChart>
      <Pie isAnimationActive={animate} data={pieData} dataKey={key} nameKey={spec.x} innerRadius="45%" outerRadius="75%" paddingAngle={2} label={false}>
        {pieData.map((_, i) => <Cell key={i} fill={colors[i % colors.length]} />)}
      </Pie>
      <Tooltip contentStyle={tooltipStyle} /><Legend wrapperStyle={legendStyle} />
    </PieChart>
  } else if (spec.type === 'scatter') {
    chart = <ScatterChart>
      {grid}{axes}
      {spec.series.map((s, i) => <Scatter key={s.key} isAnimationActive={animate} name={s.name} data={spec.data} dataKey={s.key} fill={colors[i % colors.length]} />)}
      <Tooltip contentStyle={tooltipStyle} cursor={{ strokeDasharray: '3 3' }} /><Legend wrapperStyle={legendStyle} />
    </ScatterChart>
  } else {
    const common = { data: spec.data, margin: { top: 8, right: 12, bottom: 0, left: -8 } }
    chart = spec.type === 'bar'
      ? <BarChart {...common}>{grid}{axes}
          {spec.series.map((s, i) => <Bar key={s.key} isAnimationActive={animate} dataKey={s.key} name={s.name} fill={colors[i % colors.length]} radius={[3, 3, 0, 0]} />)}
          <Tooltip contentStyle={tooltipStyle} /><Legend wrapperStyle={legendStyle} /></BarChart>
      : spec.type === 'area'
        ? <AreaChart {...common}>{grid}{axes}
            {spec.series.map((s, i) => <Area key={s.key} isAnimationActive={animate} type="monotone" dataKey={s.key} name={s.name} stroke={colors[i % colors.length]} fill={colors[i % colors.length]} fillOpacity={0.2} />)}
            <Tooltip contentStyle={tooltipStyle} /><Legend wrapperStyle={legendStyle} /></AreaChart>
      : <LineChart {...common}>{grid}{axes}
          {spec.series.map((s, i) => <Line key={s.key} isAnimationActive={animate} type="monotone" dataKey={s.key} name={s.name} stroke={colors[i % colors.length]} strokeWidth={2} dot={false} />)}
          <Tooltip contentStyle={tooltipStyle} /><Legend wrapperStyle={legendStyle} /></LineChart>
  }

  return <div className="chart-wrap" ref={wrapRef}>
    <div className="chart-toolbar">
      <button type="button" onClick={copyCsv}>{done === 'csv' ? 'Copied' : 'Copy CSV'}</button>
      <button type="button" onClick={() => void copyPng()}>{done === 'png' ? 'Copied' : 'Copy PNG'}</button>
    </div>
    <div className="chart-impl">
      {spec.title && <div className="chart-title">{spec.title}</div>}
      <div className="chart-canvas">
        <ResponsiveContainer width="100%" height="100%">{chart}</ResponsiveContainer>
      </div>
    </div>
    <DataTable spec={spec} />
  </div>
}

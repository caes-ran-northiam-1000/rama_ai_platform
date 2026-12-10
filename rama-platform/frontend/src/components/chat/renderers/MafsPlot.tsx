import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { compile } from '../../../artifacts/runtime/expr'
import { mathPlotCsv } from './mathPlotExport'

interface Spec { fn?: string; xrange?: [number, number]; yrange?: [number, number]; points?: [number, number][] }
type View = [number, number, number, number]

const W = 720
const H = 380
const PL = 44
const PR = 12
const PT = 12
const PB = 30
const PW = W - PL - PR
const PH = H - PT - PB
const SAMPLES = 240

function validRange(range: [number, number] | undefined, fallback: [number, number]): [number, number] {
  return range && Number.isFinite(range[0]) && Number.isFinite(range[1]) && range[1] > range[0]
    ? range
    : fallback
}

function zoomView(view: View, cx: number, cy: number, factor: number): View {
  const [x0, x1, y0, y1] = view
  return [cx - (cx - x0) * factor, cx + (x1 - cx) * factor, cy - (cy - y0) * factor, cy + (y1 - cy) * factor]
}

/**
 * Interactive function plot (SVG, zoom and pan). The expression is parsed by
 * the restricted expression compiler in artifacts/runtime/expr; it is never
 * evaluated as JavaScript.
 */
export default function MafsPlot({ spec }: { spec: Spec }) {
  const initial = useMemo<View>(() => {
    const [x0, x1] = validRange(spec.xrange, [-10, 10])
    const [y0, y1] = validRange(spec.yrange, [-5, 5])
    return [x0, x1, y0, y1]
  }, [spec.xrange, spec.yrange])

  const [view, setView] = useState<View>(initial)
  const drag = useRef<{ x: number; y: number; scale: number; v: View } | null>(null)
  const svgRef = useRef<SVGSVGElement | null>(null)
  const [x0, x1, y0, y1] = view

  useEffect(() => { setView(initial) }, [initial])

  const px = (x: number) => PL + ((x - x0) / (x1 - x0)) * PW
  const py = (y: number) => PT + (1 - (y - y0) / (y1 - y0)) * PH

  const compiled = useMemo(() => {
    if (!spec.fn) return { f: null as ((x: number) => number) | null, error: '' }
    try {
      return { f: compile(spec.fn, ['x']), error: '' }
    } catch (error) {
      return { f: null, error: error instanceof Error ? error.message : 'Invalid expression' }
    }
  }, [spec.fn])

  const path = useMemo(() => {
    const f = compiled.f
    if (!f) return ''
    let d = ''
    let pen = false
    for (let i = 0; i <= SAMPLES; i++) {
      const x = x0 + (i / SAMPLES) * (x1 - x0)
      const y = f(x)
      if (Number.isFinite(y)) {
        d += `${pen ? 'L' : 'M'}${px(x).toFixed(1)},${py(y).toFixed(1)} `
        pen = true
      } else {
        pen = false
      }
    }
    return d
    // px/py close over the view bounds, which are the real dependencies.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [compiled, x0, x1, y0, y1])

  // Native listener so preventDefault works (React attaches wheel as passive).
  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      const factor = event.deltaY > 0 ? 1.15 : 1 / 1.15
      const rect = svg.getBoundingClientRect()
      const sx = ((event.clientX - rect.left) / rect.width) * W
      const sy = ((event.clientY - rect.top) / rect.height) * H
      setView(v => {
        const [a, b, c, d] = v
        const cx = a + ((sx - PL) / PW) * (b - a)
        const cy = c + (1 - (sy - PT) / PH) * (d - c)
        return zoomView(v, cx, cy, factor)
      })
    }
    svg.addEventListener('wheel', onWheel, { passive: false })
    return () => svg.removeEventListener('wheel', onWheel)
  }, [])

  const onDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { x: event.clientX, y: event.clientY, scale: W / rect.width, v: view }
  }
  const onMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    const d = drag.current
    if (!d) return
    const [vx0, vx1, vy0, vy1] = d.v
    const dx = ((event.clientX - d.x) * d.scale) / PW * (vx1 - vx0)
    const dy = ((event.clientY - d.y) * d.scale) / PH * (vy1 - vy0)
    setView([vx0 - dx, vx1 - dx, vy0 + dy, vy1 + dy])
  }
  const onUp = (event: ReactPointerEvent<SVGSVGElement>) => {
    drag.current = null
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  const gridX = 5
  const gridY = 5
  const dark = document.documentElement.dataset.mode === 'dark'
  const fg = dark ? '#cbd5e1' : '#334155'
  const grid = dark ? '#1e293b' : '#e2e8f0'

  const download = (filename: string, blob: Blob) => {
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    anchor.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const exportCsv = () => {
    try { download('rama-math-plot.csv', new Blob([`\uFEFF${mathPlotCsv(spec)}`], { type: 'text/csv;charset=utf-8' })) }
    catch { /* invalid expressions are shown below; do not download bad data */ }
  }
  const exportSvg = () => {
    const svg = svgRef.current
    if (!svg) return
    const source = new XMLSerializer().serializeToString(svg)
    const withNamespace = source.includes('xmlns=') ? source : source.replace('<svg', '<svg xmlns="http://www.w3.org/2000/svg"')
    download('rama-math-plot.svg', new Blob([withNamespace], { type: 'image/svg+xml;charset=utf-8' }))
  }

  return (
    <div>
      <div className="mathplot-toolbar" aria-label="Math plot exports">
        <button type="button" onClick={exportCsv} disabled={Boolean(compiled.error)}>Download CSV</button>
        <button type="button" onClick={exportSvg}>Download SVG</button>
      </div>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`Plot of ${spec.fn ?? 'points'}`}
        style={{ width: '100%', height: 'auto', aspectRatio: `${W} / ${H}`, cursor: 'grab', touchAction: 'none', background: dark ? '#0f172a' : '#fff', borderRadius: 8 }}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={onUp}
        onPointerCancel={onUp}
      >
        {Array.from({ length: gridX + 1 }, (_, i) => {
          const x = x0 + (i / gridX) * (x1 - x0)
          return <line key={`gx${i}`} x1={px(x)} y1={PT} x2={px(x)} y2={H - PB} stroke={grid} strokeWidth={1} />
        })}
        {Array.from({ length: gridY + 1 }, (_, i) => {
          const y = y0 + (i / gridY) * (y1 - y0)
          return <line key={`gy${i}`} x1={PL} y1={py(y)} x2={W - PR} y2={py(y)} stroke={grid} strokeWidth={1} />
        })}
        <line x1={PL} y1={py(0)} x2={W - PR} y2={py(0)} stroke={fg} strokeWidth={1.2} />
        <line x1={px(0)} y1={PT} x2={px(0)} y2={H - PB} stroke={fg} strokeWidth={1.2} />
        {path && <path d={path} fill="none" stroke="#6366f1" strokeWidth={2.2} />}
        {(spec.points ?? []).map(([x, y], i) => (
          <circle key={i} cx={px(x)} cy={py(y)} r={4} fill="#0ea5e9" />
        ))}
        <text x={W / 2} y={H - 8} textAnchor="middle" fontSize={12} fill={fg}>{spec.fn ?? 'plot'}</text>
      </svg>
      {compiled.error && (
        <div role="alert" className="cv-notice is-error">
          <strong>Expression not supported.</strong>
          <div className="cv-notice-body">{compiled.error}</div>
        </div>
      )}
      <div style={{ fontSize: 12, color: fg, padding: '4px 8px' }}>
        x [{x0.toFixed(2)}, {x1.toFixed(2)}] · y [{y0.toFixed(2)}, {y1.toFixed(2)}] · scroll to zoom, drag to pan
      </div>
    </div>
  )
}

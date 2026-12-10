import { compile } from '../../../artifacts/runtime/expr'
import { serializeTable } from '../tableExport'

export type MathPlotData = { fn?: string; xrange?: [number, number]; points?: [number, number][] }

export function sampleMathPlot(spec: MathPlotData, samples = 241): [number, number][] {
  if (!spec.fn) return (spec.points ?? []).filter(([x, y]) => Number.isFinite(x) && Number.isFinite(y))
  const [start, end] = spec.xrange && spec.xrange[1] > spec.xrange[0]
    ? spec.xrange : [-10, 10]
  const fn = compile(spec.fn, ['x'])
  const points: [number, number][] = []
  const count = Math.max(2, Math.min(4001, Math.floor(samples)))
  for (let i = 0; i < count; i += 1) {
    const x = start + (i / (count - 1)) * (end - start)
    const y = fn(x)
    if (Number.isFinite(y)) points.push([x, y])
  }
  return points
}

export function mathPlotCsv(spec: MathPlotData): string {
  return serializeTable(['x', 'y'], sampleMathPlot(spec), ',')
}


import { serializeTable } from '../tableExport'

export function plotlyCsv(spec: Record<string, unknown>): string | null {
  const traces = Array.isArray(spec.data) ? spec.data : []
  const rows: (string | number | null)[][] = []
  traces.slice(0, 8).forEach((item, index) => {
    if (!item || typeof item !== 'object') return
    const trace = item as Record<string, unknown>
    const xs = Array.isArray(trace.x) ? trace.x : []
    const ys = Array.isArray(trace.y) ? trace.y : []
    if (!ys.length) return
    const label = String(trace.name || `Series ${index + 1}`).slice(0, 120)
    for (let i = 0; i < Math.min(500, ys.length); i += 1) {
      const x = xs[i] == null ? i : xs[i]
      const y = ys[i]
      if ((typeof x === 'string' || typeof x === 'number') &&
          (typeof y === 'string' || typeof y === 'number' || y == null)) {
        rows.push([label, x, y])
      }
    }
  })
  return rows.length ? serializeTable(['series', 'x', 'y'], rows, ',') : null
}


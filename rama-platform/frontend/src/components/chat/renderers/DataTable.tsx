import { useMemo } from 'react'
import { parseDelimited } from '../../../lib/chat/canvas'
import InteractiveTable from '../InteractiveTable'

type Cell = string | number | boolean | null
type TableArtifact = { columns?: string[]; rows?: Cell[][] }

export default function DataTable({ spec, content }: { spec?: TableArtifact; content?: string }) {
  const table = useMemo(() => {
    if (spec && Array.isArray(spec.rows)) {
      const rows = spec.rows
      if (Array.isArray(spec.columns) && spec.columns.length) {
        return { columns: spec.columns, rows }
      }
      const header = rows[0] ?? []
      return { columns: header.map((cell, i) => String(cell ?? `Column ${i + 1}`)), rows: rows.slice(1) }
    }
    const parsed = parseDelimited(content ?? '')
    return { columns: parsed[0] ?? [], rows: parsed.slice(1) }
  }, [spec, content])

  if (!table.columns.length && !table.rows.length) return <p className="cv-empty">No tabular data to display.</p>
  return <InteractiveTable label="Data table" columns={table.columns} rows={table.rows} />
}

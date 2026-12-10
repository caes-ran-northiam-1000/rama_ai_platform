import { useMemo, useState } from 'react'
import {
  useReactTable, getCoreRowModel, getSortedRowModel,
  flexRender, createColumnHelper, type SortingState,
} from '@tanstack/react-table'
import { parseDelimited } from '../../../lib/chat/canvas'

const col = createColumnHelper<string[]>()

export default function DataTable({ content }: { content: string }) {
  const [sorting, setSorting] = useState<SortingState>([])
  const rows = useMemo(() => parseDelimited(content), [content])
  const data = useMemo(() => rows.slice(1), [rows])
  const headers = rows[0] ?? []

  const columns = useMemo(() => headers.map((h, i) =>
    col.accessor(row => row[i] ?? '', {
      id: `c${i}`, header: h || `Column ${i + 1}`,
      cell: info => info.getValue(),
      sortingFn: 'alphanumeric',
    })), [headers])

  const table = useReactTable({
    data, columns, state: { sorting }, onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(), getSortedRowModel: getSortedRowModel(),
  })

  if (!rows.length) return <p className="cv-empty">No tabular data to display.</p>

  return (
    <div className="cv-table-wrap">
      <table className="cv-table">
        <thead>
          {table.getHeaderGroups().map(hg => (
            <tr key={hg.id}>
              {hg.headers.map(h => (
                <th key={h.id} onClick={h.column.getToggleSortingHandler()} style={{ cursor: 'pointer', userSelect: 'none' }}>
                  {flexRender(h.column.columnDef.header, h.getContext())}
                  {{ asc: ' ↑', desc: ' ↓' }[h.column.getIsSorted() as string] ?? ''}
                </th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.map(row => (
            <tr key={row.id}>
              {row.getVisibleCells().map(cell => (
                <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="cv-table-meta">
        {data.length} row{data.length === 1 ? '' : 's'} · {headers.length} column{headers.length === 1 ? '' : 's'} · click headers to sort
      </div>
    </div>
  )
}

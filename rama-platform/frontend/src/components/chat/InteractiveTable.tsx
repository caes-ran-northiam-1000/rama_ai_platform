import { useMemo, useState } from 'react'

type Cell = string | number | boolean | null | undefined

function safeCell(value: Cell, delimiter: ',' | '\t'): string {
  let text = value == null ? '' : String(value)
  if (typeof value !== 'number' && /^[=+@\t\r-]/.test(text)) text = `'${text}`
  if (delimiter === ',' && /[",\n\r]/.test(text)) return `"${text.replace(/"/g, '""')}"`
  if (delimiter === '\t' && /["\t\n\r]/.test(text)) return `"${text.replace(/"/g, '""')}"`
  return text
}

export default function InteractiveTable({ columns, rows, label = 'Table' }: {
  columns: string[]; rows: Cell[][]; label?: string
}) {
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<{ column: number; direction: 1 | -1 } | null>(null)
  const visible = useMemo(() => {
    const q = query.trim().toLocaleLowerCase()
    const filtered = rows.map((row, index) => ({ row, index })).filter(({ row }) =>
      !q || row.some(cell => String(cell ?? '').toLocaleLowerCase().includes(q)))
    if (sort) filtered.sort((a, b) => {
      const av = a.row[sort.column], bv = b.row[sort.column]
      const an = typeof av === 'number' ? av : Number(String(av ?? '').replace(/,/g, ''))
      const bn = typeof bv === 'number' ? bv : Number(String(bv ?? '').replace(/,/g, ''))
      const order = Number.isFinite(an) && Number.isFinite(bn)
        ? an - bn : String(av ?? '').localeCompare(String(bv ?? ''), undefined, { numeric: true, sensitivity: 'base' })
      return order * sort.direction || a.index - b.index
    })
    return filtered
  }, [columns, rows, query, sort])

  const exportRows = (delimiter: ',' | '\t', extension: 'csv' | 'tsv') => {
    const content = [columns, ...visible.map(item => item.row)]
      .map(row => row.map(cell => safeCell(cell, delimiter)).join(delimiter)).join('\r\n')
    const url = URL.createObjectURL(new Blob([`\uFEFF${content}`], { type: 'text/plain;charset=utf-8' }))
    const anchor = document.createElement('a')
    anchor.href = url; anchor.download = `rama-table.${extension}`; anchor.click()
    URL.revokeObjectURL(url)
  }

  if (!columns.length && !rows.length) return null
  return <section className="rb-table-panel" aria-label={label}>
    <div className="rb-table-tools">
      <label>Filter rows<input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search table" /></label>
      <span className="muted">{visible.length} of {rows.length} rows</span>
      <button type="button" onClick={() => exportRows(',', 'csv')}>Export CSV</button>
      <button type="button" onClick={() => exportRows('\t', 'tsv')}>Export TSV</button>
    </div>
    <div className="rb-table-wrap"><table className="rb-table">
      {columns.length > 0 && <thead><tr>{columns.map((column, i) => <th key={`${column}-${i}`} scope="col">
        <button type="button" className="rb-sort" aria-label={`Sort by ${column}`} onClick={() => setSort(current =>
          current?.column === i ? { column: i, direction: current.direction === 1 ? -1 : 1 } : { column: i, direction: 1 })}>
          {column}{sort?.column === i ? (sort.direction === 1 ? ' ↑' : ' ↓') : ''}
        </button>
      </th>)}</tr></thead>}
      <tbody>{visible.map(({ row, index }) => <tr key={index}>{columns.map((_, col) =>
        <td key={col}>{String(row[col] ?? '')}</td>)}</tr>)}</tbody>
    </table></div>
  </section>
}

export type ExportCell = string | number | boolean | null | undefined
export type TableDelimiter = ',' | '\t'

const NUMERIC_TEXT = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/

export function serializeTable(columns: string[], rows: ExportCell[][],
                               delimiter: TableDelimiter): string {
  const cell = (value: ExportCell): string => {
    let text = value == null ? '' : String(value)
    const isNumericText = typeof value === 'string' && NUMERIC_TEXT.test(value.trim())
    if (typeof value !== 'number' && !isNumericText && /^[=+\-@\t\r]/.test(text)) text = `'${text}`
    if (delimiter === ',' ? /[",\n\r]/.test(text) : /["\t\n\r]/.test(text)) {
      return `"${text.replace(/"/g, '""')}"`
    }
    return text
  }
  return [columns, ...rows].map(row => row.map(cell).join(delimiter)).join('\r\n')
}


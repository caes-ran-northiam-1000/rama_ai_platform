import { describe, expect, it } from 'vitest'
import { plotlyCsv } from './plotlyExport'

describe('Plotly chart CSV export', () => {
  it('exports named traces as bounded long-form rows', () => {
    expect(plotlyCsv({ data: [
      { name: 'Revenue', x: ['Jan', 'Feb'], y: [2, 3] },
      { x: ['Jan'], y: [4] },
    ] })).toBe('series,x,y\r\nRevenue,Jan,2\r\nRevenue,Feb,3\r\nSeries 2,Jan,4')
  })

  it('returns no CSV for an unstructured or empty plot', () => {
    expect(plotlyCsv({ data: [{ type: 'bar' }] })).toBeNull()
    expect(plotlyCsv({})).toBeNull()
  })
})

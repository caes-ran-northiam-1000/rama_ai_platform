import { describe, expect, it } from 'vitest'
import { mathPlotCsv, sampleMathPlot } from './mathPlotExport'
import { serializeTable } from '../tableExport'

describe('math plot exports', () => {
  it('samples the same bounded safe expression contract as the renderer', () => {
    const points = sampleMathPlot({ fn: 'x^2', xrange: [-2, 2] }, 5)
    expect(points).toEqual([[-2, 4], [-1, 1], [0, 0], [1, 1], [2, 4]])
  })

  it('exports supplied points and preserves safe numeric text', () => {
    expect(sampleMathPlot({ points: [[1, 2], [3, 4]] })).toEqual([[1, 2], [3, 4]])
    expect(mathPlotCsv({ fn: 'x', xrange: [0, 1] })).toContain('0,0')
    expect(serializeTable(['value'], [['-4']], ',')).toBe('value\r\n-4')
    expect(serializeTable(['value'], [['-SUM(A1:A2)']], ',')).toBe("value\r\n'-SUM(A1:A2)")
  })

  it('rejects invalid expressions instead of exporting guessed values', () => {
    expect(() => sampleMathPlot({ fn: 'window.alert(1)' })).toThrow()
  })
})

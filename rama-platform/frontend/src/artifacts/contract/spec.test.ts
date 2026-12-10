import { describe, expect, it } from 'vitest'
import { MathPlotSpec, TableSpec } from './spec'

describe('artifact table contract', () => {
  it('accepts a bounded table and optional explicit columns', () => {
    expect(TableSpec.safeParse({ columns: ['Name', 'Score'], rows: [['Ada', 9]] }).success).toBe(true)
  })
  it('rejects a row wider than declared columns and excessive cell totals', () => {
    expect(TableSpec.safeParse({ columns: ['Name'], rows: [['Ada', 9]] }).success).toBe(false)
    expect(TableSpec.safeParse({ rows: Array.from({ length: 200 }, () => Array(101).fill('x')) }).success).toBe(false)
  })
})

describe('math plot contract', () => {
  it('requires executable plot data and increasing ranges', () => {
    expect(MathPlotSpec.safeParse({}).success).toBe(false)
    expect(MathPlotSpec.safeParse({ fn: 'x^2', xrange: [-2, 2], yrange: [0, 4] }).success).toBe(true)
    expect(MathPlotSpec.safeParse({ fn: 'x', xrange: [2, -2] }).success).toBe(false)
    expect(MathPlotSpec.safeParse({ points: [[0, 1]] }).success).toBe(true)
  })
})

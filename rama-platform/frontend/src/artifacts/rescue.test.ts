import { describe, it, expect } from 'vitest'
import { rescueAll } from './rescue'

describe('rescueAll kinds', () => {
  it('sankey envelope passes through', () => {
    const src = '```artifact\n{"type":"sankey","id":"a1","version":"1.0","title":"T","summary":"S","spec":{"nodes":[{"name":"A"},{"name":"B"}],"links":[{"source":"A","target":"B","value":5}]}}\n```'
    expect(rescueAll(src)).toContain('sankey')
  })
  it('bare chart json -> plotly', () => {
    const src = 'Here is data:\n\n{"title":"T","data":[{"x":1,"y":2},{"x":2,"y":4}]}'
    const out = rescueAll(src)
    expect(out).toContain('```artifact')
    expect(out).toContain('plotly')
  })
  it('json fence chart -> plotly', () => {
    const src = '```json\n{"title":"T","data":[{"year":2020,"v":1},{"year":2021,"v":2}]}\n```'
    expect(rescueAll(src)).toContain('plotly')
  })
})

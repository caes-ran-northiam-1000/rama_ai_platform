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
  it('bare native Plotly figure -> plotly artifact', () => {
    const src = '```json\n{"data":[{"type":"scatter","mode":"lines","x":[0,1],"y":[1,2]}],"layout":{"title":{" text ":"Trend"}}}\n```'
    const out = rescueAll(src)
    expect(out).toContain('```artifact')
    expect(out).toContain('"text":"Trend"')
  })
  it('unwraps a valid artifact nested in a failed JSON fence', () => {
    const payload = {
      artifact: 't',
      fence: {
        type: 'plotly', id: 'a1', title: 'Quadratic', summary: 'y = x squared',
        spec: { data: [{ type: 'scatter', mode: 'lines+markers', x: [-2, 0, 2], y: [4, 0, 4] }] },
      },
    }
    const src = '```failed json\n' + JSON.stringify(payload) + '\n```'
    const out = rescueAll(src)
    expect(out).toContain('```artifact')
    expect(out).toContain('"type":"plotly"')
    expect(out).not.toContain('failed json')
  })
  it('rescues a function plot JSON fence as a mathplot artifact', () => {
    const src = '```failed json\n{"type":"mathplot","title":"Quadratic","fn":"x^2","xrange":[-2,2],"yrange":[0,4]}\n```'
    const out = rescueAll(src)
    expect(out).toContain('```artifact')
    expect(out).toContain('"type":"mathplot"')
    expect(out).toContain('"fn":"x^2"')
  })
  it('recovers prose wrapped around a nested mathplot spec and normalizes equation and ranges', () => {
    const src = '```failed json\nHere is the plot: {"artifact":"mathplot","fence":{"type":"mathplot","spec":{"equation":"y = x^2","xRange":{"min":-2,"max":2},"yRange":{"min":0,"max":4}}}}\n```'
    const out = rescueAll(src)
    expect(out).toContain('```artifact')
    expect(out).toContain('"type":"mathplot"')
    expect(out).toContain('"fn":"x^2"')
    expect(out).toContain('"xrange":[-2,2]')
    expect(out).toContain('"yrange":[0,4]')
    expect(out).not.toContain('failed json')
  })
  it('does not rewrite malformed unrelated json as an artifact', () => {
    const src = '```failed json\n{"artifact":"other","spec":{"bad":true},}\n```'
    expect(rescueAll(src)).toBe(src)
  })
  it('object-row table -> normalized table artifact', () => {
    const src = '[artifact:table {"columns":["City","Score"],"rows":[{"City":"A","Score":8}]}]'
    const out = rescueAll(src)
    expect(out).toContain('["City","Score"]')
    expect(out).toContain('["A",8]')
  })
})

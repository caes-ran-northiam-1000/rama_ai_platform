// Per-kind golden set — canonical valid specs must pass each artifact
// type's zod schema; hostile/oversized variants must fail. This is the
// frontend half of model-output evaluation: contract conformance, not
// live-model quality (that's the deferred backend harness).
import { describe, it, expect } from 'vitest'
import { getDefinition } from '../../artifacts/registry'
import { ArtifactEnvelope } from '../../artifacts/contract/envelope'
import { routedCapabilities } from './intentRoute'
import { uiCapabilities } from './capabilities'

interface GoldenCase {
  type: string
  /** Minimal spec a correct model should produce for this kind. */
  valid: Record<string, unknown>
  /** Specs that must be rejected (forbidden keys, wrong shapes). */
  invalid?: Record<string, unknown>[]
}

const CASES: GoldenCase[] = [
  { type: 'table', valid: { rows: [['a', 'b'], [1, 2], [3, 4]] },
    invalid: [{ rows: 'not-array' }, { rows: [[{ nested: {} }]] }] },
  { type: 'timeline', valid: { items: [{ content: 'Founded', start: '1900' }, { content: 'IPO', start: '2001', end: '2002' }] },
    invalid: [{ items: [] }, { items: [{ content: 'x' }] }] }, // missing start
  { type: 'sankey', valid: { nodes: [{ name: 'A' }, { name: 'B' }], links: [{ source: 'A', target: 'B', value: 5 }] },
    invalid: [{ nodes: [], links: [] }, { nodes: [{ name: 'A' }], links: [{ source: 'A', target: 'B', value: -1 }] }] },
  { type: 'mindmap', valid: { markdown: '# Root\n- child' } },
  { type: 'mathplot', valid: { fn: 'sin(x)', xrange: [-3.14, 3.14] },
    invalid: [{ fn: '' }, { xrange: [1] }] },
  { type: 'pivot', valid: { rows: [{ region: 'EU', sales: 10 }, { region: 'US', sales: 20 }] } },
  { type: 'map', valid: { center: [51.5, -0.12], zoom: 10, marker: [51.5, -0.12] } },
  // coordinate ranges are the renderer's concern, not the schema's
  { type: 'mol3d', valid: { pdb: '1CRN', style: 'cartoon' },
    invalid: [{ pdb: 'x'.repeat(40) }] },
  { type: 'pdf', valid: { media: 'pdf', src: 'https://cdn.jsdelivr.net/doc.pdf' },
    invalid: [{ media: 'pdf', src: 'javascript:alert(1)' }, { media: 'pdf', src: 'http://insecure.example.com/x.pdf' }] },
  { type: 'audio', valid: { media: 'audio', src: 'https://cdn.jsdelivr.net/a.mp3' },
    invalid: [{ media: 'audio' }] }, // missing src
  { type: 'graph', valid: { nodes: [{ id: 'n1', label: 'Start' }, { id: 'n2', label: 'End' }], edges: [{ source: 'n1', target: 'n2' }] },
    invalid: [{ nodes: [], edges: [] }, { nodes: [{ id: 'n1' }], edges: [{ source: 'n1', target: 'ghost' }] }] },
  { type: 'cytoscape', valid: { nodes: [{ id: 'p1', label: 'Protein' }], edges: [] } },
  { type: 'vega', valid: { mark: 'bar', data: { values: [{ x: 'a', y: 1 }] }, encoding: { x: { field: 'x' }, y: { field: 'y' } } },
    invalid: [{ data: { values_url: 'https://evil.example.com/x.json' } }] }, // forbidden net key
]

describe('golden: per-kind spec conformance', () => {
  it.each(CASES)('$type accepts its canonical spec', ({ type, valid }) => {
    const def = getDefinition(type)
    expect(def, `no registry definition for ${type}`).toBeTruthy()
    const res = def!.schema.safeParse(valid)
    expect(res.success, `${type} rejected canonical spec: ${res.success ? '' : JSON.stringify(res.error.issues.slice(0, 3))}`).toBe(true)
  })

  it.each(CASES.filter(c => c.invalid?.length))('$type rejects hostile specs', ({ type, invalid }) => {
    const def = getDefinition(type)!
    for (const bad of invalid!) {
      expect(def.schema.safeParse(bad).success, `${type} accepted hostile spec ${JSON.stringify(bad).slice(0, 80)}`).toBe(false)
    }
  })
})

describe('golden: envelope contract', () => {
  it('accepts a well-formed artifact envelope', () => {
    const env = { type: 'table', id: 'art-1', version: '1', title: 'T', summary: '', spec: { rows: [['a']] } }
    expect(ArtifactEnvelope.safeParse(env).success).toBe(true)
  })
  it('rejects malformed envelopes', () => {
    expect(ArtifactEnvelope.safeParse({ type: '', id: 'x', version: '1', title: 'T', summary: '', spec: {} }).success).toBe(false)
    expect(ArtifactEnvelope.safeParse({ type: 't', id: 'x', version: '1', title: 'T', summary: '', spec: 'nope' }).success).toBe(false)
  })
})

describe('golden: intent routing', () => {
  const cases: [string, string[]][] = [
    ['Draw a flowchart of the login process', ['mermaid']],
    ['Plot sales by month as a bar chart', ['chart@2']],
    ['Solve this equation: x^2 = 4', ['math']],
    ['Make a table of these results', ['table']],
    ['Show this protein structure', []], // mol3d has no fence id — artifact escape hatch only
  ]
  it.each(cases)('"%s" routes to expected capabilities', (prompt, expected) => {
    const caps = routedCapabilities(prompt)
    for (const e of expected) expect(caps, `expected ${e} for "${prompt}"`).toContain(e)
    // every routed result keeps the artifact escape hatch or is the full set
    expect(caps.includes('artifact') || caps.length === uiCapabilities().length).toBe(true)
  })
  it('ambiguous prompts get the full manifest', () => {
    expect(routedCapabilities('hello there, how are you?')).toEqual(uiCapabilities())
  })
})

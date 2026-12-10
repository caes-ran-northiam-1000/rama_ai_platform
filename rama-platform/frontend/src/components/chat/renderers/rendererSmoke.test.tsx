// @vitest-environment jsdom
import { describe, it, expect, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import DataTable from './DataTable'
import TimelineView from './TimelineView'
import MermaidView from './MermaidView'
import { getDefinition } from '../../../artifacts/registry'

vi.mock('../../../lib/localRendererScript', () => ({
  loadLocalRenderer: vi.fn(() => Promise.reject(new Error('test renderer unavailable'))),
}))

// Per-renderer smoke checks for jsdom-mountable renderers. canvas2d/webgl/
// worker renderers and DOM-API-dependent ones (MindMap, MathView/KaTeX
// layout) are covered by schema validation + registry contract tests —
// they cannot mount meaningfully in jsdom.

describe('renderer smoke', () => {
  it('DataTable renders headers and rows', () => {
    render(<DataTable content={'name,score\nalpha,10\nbeta,20'} />)
    expect(screen.getByText('name')).toBeInTheDocument()
    expect(screen.getByText('alpha')).toBeInTheDocument()
  })

  it('DataTable renders the validated artifact spec and exposes exports', () => {
    render(<DataTable spec={{ rows: [['Name', 'Score'], ['Ada', 9]] }} />)
    expect(screen.getByText('Ada')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export CSV' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export TSV' })).toBeInTheDocument()
  })

  it('TimelineView mounts its container for items', () => {
    // vis-timeline paints via its own DOM layer jsdom can't fully populate —
    // mounting without throwing is the meaningful check here.
    const { container } = render(<TimelineView items={[{ content: 'Founded', start: '1900' }]} />)
    expect(container.firstChild).toBeTruthy()
  })

  it('MermaidView mounts and resolves or shows a recoverable error', async () => {
    const { container } = render(<MermaidView source={'graph TD\nA-->B'} />)
    // mermaid may fail under jsdom (no layout) — either svg or error UI is fine
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument())
    expect(container.textContent).toContain('test renderer unavailable')
  })
})

describe('artifact registry contract', () => {
  const REQUIRED = ['plotly', 'vega', 'table', 'timeline', 'sankey', 'mindmap', 'mathplot', 'pivot', 'map', 'mol3d', 'pdf', 'audio', 'graph', 'cytoscape']
  it.each(REQUIRED)('definition %s has schema + lazy loader + label', type => {
    const def = getDefinition(type)
    expect(def, `missing definition for ${type}`).toBeTruthy()
    expect(def!.label.length).toBeGreaterThan(0)
    expect(def!.schema).toBeTruthy()
    expect(typeof def!.load).toBe('function')
  })
})

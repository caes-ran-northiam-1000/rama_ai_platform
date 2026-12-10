// Golden-set contract tests — fixed fixtures pinning the artifact/stream
// surface so refactors can't silently change wire shapes or render inputs.
import { describe, it, expect } from 'vitest'
import { parseFence, unwrapFence, exportPayload, sanitizeSpec, toCanvasItem, canvasKindOf } from '../chat/canvas'
import { parseSsePayload, drainSseBlocks } from '../api/sse'
import { resolveContextRefs } from '../chat/contextRefs'
import type { Artifact } from '../../types'

const art = (partial: Partial<Artifact>): Artifact => ({
  id: 'a1', title: 'T', kind: 'document', content: '', updatedAt: '2026-01-01T00:00:00Z',
  ...partial,
})

describe('golden: fence contract', () => {
  it('splits a markdown fence into language + code', () => {
    const f = parseFence('```python\nprint("hi")\n```')
    expect(f?.language).toBe('python')
    expect(f?.code).toBe('print("hi")')
    expect(unwrapFence('```python\nprint("hi")\n```')).toBe('print("hi")')
    expect(unwrapFence('plain text')).toBe('plain text')
  })
})

describe('golden: kind inference', () => {
  it('spec.lang drives code/html kinds', () => {
    expect(canvasKindOf(art({ kind: 'document', spec: { lang: 'html' } }))).toBe('html')
    expect(canvasKindOf(art({ kind: 'document', spec: { lang: 'python' } }))).toBe('code')
  })
  it('unknown spec.kind falls back to document (registry resolves spec:* separately)', () => {
    expect(canvasKindOf(art({ kind: 'document', spec: { kind: 'map' } }))).toBe('document')
    expect(canvasKindOf(art({ kind: 'chart', spec: { kind: 'chart' } }))).toBe('chart')
  })
})

describe('golden: export payload shape', () => {
  it('returns body + extension + mime', () => {
    const p = exportPayload('document', '# Hello\n\nbody', 'markdown')
    expect(p.body).toContain('Hello')
    expect(typeof p.extension).toBe('string')
    expect(typeof p.mime).toBe('string')
  })
})

describe('golden: spec sanitization boundary', () => {
  it('toCanvasItem strips hostile spec shapes', () => {
    const item = toCanvasItem(art({ spec: { kind: 'map', lat: 1 } }))
    expect(item.spec).toEqual({ kind: 'map', lat: 1 })
    const bad = toCanvasItem(art({ spec: 'not-an-object' as any }))
    expect(bad.spec).toBeUndefined()
    const huge = toCanvasItem(art({ spec: { blob: 'x'.repeat(70 * 1024) } }))
    expect(huge.spec).toBeUndefined()
  })
})

describe('golden: SSE wire format', () => {
  it('parseSsePayload accepts JSON event objects', () => {
    expect(parseSsePayload('{"type":"token","text":"hi"}')).toEqual({ type: 'token', text: 'hi' })
    expect(parseSsePayload('not json')).toBeNull()
    expect(parseSsePayload('[1,2]')).toBeNull()
  })
  it('drainSseBlocks splits on blank lines and keeps remainder', () => {
    const r = drainSseBlocks('data: {"type":"token"}\n\ndata: {"type":"done"}\n\npartial')
    expect(r.data).toEqual(['{"type":"token"}', '{"type":"done"}'])
    expect(r.rest).toBe('partial')
  })
})

describe('golden: context refs', () => {
  const arts = [art({ id: 'x1', title: 'Spec', kind: 'document', content: 'canonical body' })]
  it('@artifact resolves bounded context', () => {
    const r = resolveContextRefs('review @artifact:x1', { artifacts: arts })
    expect(r.context).toContain('canonical body')
    expect(r.referenced[0].id).toBe('x1')
  })
})

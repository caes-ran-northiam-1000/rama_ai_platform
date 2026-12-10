import { describe, expect, it } from 'vitest'
import type { Artifact } from '../../../types'
import { buildExportArtifact, exportBytes, formatBytes, INLINE_EXPORT_LIMIT } from '../../artifacts/exportArtifact'
import { canvasKindOf } from '../../chat/canvas'
import { childrenOf, getArtifactRelations } from '../../artifacts/artifact-library'

const source: Artifact = {
  id: 'doc-1', title: 'Q3 review', kind: 'document', content: '# Q3', updatedAt: '2026-03-01T10:00:00Z', threadId: 't1', versions: [],
}

const record = {
  format: 'pdf' as const,
  filename: 'Q3-review-report.pdf',
  mime: 'application/pdf',
  bytes: new Uint8Array([37, 80, 68, 70]),
  preset: 'report',
  pages: 3,
  words: 1200,
  figures: 2,
  fingerprint: 'fp-1',
  warnings: ['Chart mix could not be rendered: timed out.'],
}

describe('buildExportArtifact', () => {
  it('creates an export-kind artifact that points back at its source', () => {
    const exported = buildExportArtifact(source, record, { id: 'exp-1', now: '2026-03-02T00:00:00Z' })
    expect(exported.kind).toBe('export')
    expect(canvasKindOf(exported)).toBe('export')
    expect(exported.spec?.sourceArtifactId).toBe('doc-1')
    expect(exported.threadId).toBe('t1')
    expect(exported.content).toMatch(/Pages:\*\* 3/)
    expect(exported.content).toMatch(/Chart mix could not be rendered/)
  })

  it('shows the export as a derived artifact on the source', () => {
    const exported = buildExportArtifact(source, record, { id: 'exp-1', now: '2026-03-02T00:00:00Z' })
    const library = [source, exported]
    expect(childrenOf(source, library).map(a => a.id)).toEqual(['exp-1'])
    const relations = getArtifactRelations(source, library)
    expect(relations).toEqual([expect.objectContaining({ type: 'derived' })])
    expect(getArtifactRelations(exported, library)).toEqual([expect.objectContaining({ type: 'source' })])
  })

  it('stores the file inline and returns the exact bytes', () => {
    const exported = buildExportArtifact(source, record, { id: 'exp-1', now: '2026-03-02T00:00:00Z' })
    expect(Array.from(exportBytes(exported)!)).toEqual([37, 80, 68, 70])
  })

  it('omits the payload for files over the inline limit', () => {
    const big = { ...record, bytes: new Uint8Array(INLINE_EXPORT_LIMIT + 1) }
    const exported = buildExportArtifact(source, big, { id: 'exp-2', now: '2026-03-02T00:00:00Z' })
    expect(exported.spec?.data).toBeNull()
    expect(exportBytes(exported)).toBeNull()
  })
})

describe('formatBytes', () => {
  it('formats sizes in B, KB and MB', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(2048)).toBe('2.0 KB')
    expect(formatBytes(3 * 1024 * 1024)).toBe('3.0 MB')
  })
})

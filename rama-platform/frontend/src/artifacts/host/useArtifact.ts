import { useMemo } from 'react'
import { ArtifactEnvelope } from '../contract/envelope'
import { LIMITS } from '../contract/limits'
import { getDefinition } from '../registry'

export type ArtifactState =
  | { phase: 'streaming'; bytes: number }
  | { phase: 'ready'; type: string; envelope: ArtifactEnvelope; spec: unknown }
  | { phase: 'failed'; reason: 'too-large' | 'json' | 'envelope' | 'unknown-type' | 'spec'; detail?: string }

const summarize = (issues: { path: PropertyKey[]; message: string }[]) =>
  issues.slice(0, 5).map(i => `${i.path.map(String).join('.') || '(root)'}: ${i.message}`).join('\n')

export function useArtifact(raw: string, closed: boolean): ArtifactState {
  return useMemo<ArtifactState>(() => {
    if (!closed) return { phase: 'streaming', bytes: raw.length }
    if (raw.length > LIMITS.rawChars) return { phase: 'failed', reason: 'too-large' }
    let json: unknown
    try { json = JSON.parse(raw) } catch (e) { return { phase: 'failed', reason: 'json', detail: String(e) } }
    const env = ArtifactEnvelope.safeParse(json)
    if (!env.success) return { phase: 'failed', reason: 'envelope', detail: summarize(env.error.issues) }
    const def = getDefinition(env.data.type)
    if (!def) return { phase: 'failed', reason: 'unknown-type', detail: env.data.type }
    let sourceSpec = env.data.spec as Record<string, unknown>
    if (env.data.type === 'table' && Array.isArray(sourceSpec.rows)) {
      const columns = Array.isArray(sourceSpec.columns) ? sourceSpec.columns as string[] : []
      const rows = sourceSpec.rows.map(row => Array.isArray(row) ? row :
        row && typeof row === 'object' && columns.length
          ? columns.map(column => (row as Record<string, unknown>)[column] ?? null)
          : row && typeof row === 'object' ? Object.values(row as Record<string, unknown>) : [row])
      sourceSpec = { ...sourceSpec, rows }
    }
    if ((env.data.type === 'graph' || env.data.type === 'cytoscape') && sourceSpec.elements) {
      const elements = sourceSpec.elements as { nodes?: Record<string, unknown>[]; edges?: Record<string, unknown>[] }
      const unwrap = (items: Record<string, unknown>[] = []) => items.map(item =>
        (item.data && typeof item.data === 'object' ? item.data : item) as Record<string, unknown>)
      sourceSpec = { ...sourceSpec, nodes: unwrap(elements.nodes), edges: unwrap(elements.edges) }
    }
    if (env.data.type === 'plotly') {
      const clean = (value: unknown): unknown => Array.isArray(value) ? value.map(clean) :
        value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k.trim(), clean(v)])) : value
      sourceSpec = clean(sourceSpec) as Record<string, unknown>
    }
    const spec = def.schema.safeParse(sourceSpec)
    if (!spec.success) return { phase: 'failed', reason: 'spec', detail: summarize(spec.error.issues) }
    return { phase: 'ready', type: env.data.type, envelope: env.data, spec: spec.data }
  }, [raw, closed])
}

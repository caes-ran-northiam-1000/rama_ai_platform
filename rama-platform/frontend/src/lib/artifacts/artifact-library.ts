import type { Artifact } from '../../types'
import {
  type CanvasItem,
  type CanvasKind,
  canvasKindOf,
  canvasKindLabel,
  downloadName,
  extensionFor,
  inferLanguageFromArtifact,
  normalizeCanvasContent,
} from '../chat/canvas'

export interface ArtifactFilter {
  query?: string
  kind?: CanvasKind | 'all'
  threadId?: string | null
  projectId?: string | null
  dateFrom?: string
  dateTo?: string
  archived?: boolean
}

export interface ArtifactRelation {
  id: string
  type: 'source' | 'derived' | 'version' | 'reference'
  artifact: Artifact
}

export interface ArtifactSearchResult {
  artifact: Artifact
  score: number
  matches: string[]
}

export function getArtifact(artifacts: Artifact[], id: string): Artifact | undefined {
  return artifacts.find(artifact => artifact.id === id)
}

export function getArtifactsForMessage(artifacts: Artifact[], messageId: string): Artifact[] {
  return artifacts.filter(artifact => artifact.messageId === messageId)
}

export function getArtifactsForThread(artifacts: Artifact[], threadId: string): Artifact[] {
  return artifacts.filter(artifact => !artifact.threadId || artifact.threadId === threadId)
}

export function getLatestArtifactVersion(artifact: Artifact): string {
  return artifact.versions?.at(-1)?.content ?? artifact.content
}

export function getArtifactMetrics(artifact: Artifact): { versions: number; characters: number; lines: number } {
  return {
    versions: artifact.versions?.length ?? 0,
    characters: artifact.content.length,
    lines: artifact.content ? artifact.content.split('\n').length : 0,
  }
}

export function hasChildren(artifact: Artifact, artifacts: Artifact[]): boolean {
  return artifacts.some(candidate =>
    candidate.id !== artifact.id &&
    (candidate.spec?.sourceArtifactId === artifact.id || candidate.spec?.parentArtifactId === artifact.id),
  )
}

export function childrenOf(artifact: Artifact, artifacts: Artifact[]): Artifact[] {
  return artifacts.filter(candidate =>
    candidate.id !== artifact.id &&
    (candidate.spec?.sourceArtifactId === artifact.id || candidate.spec?.parentArtifactId === artifact.id),
  )
}

export function getArtifactRelations(artifact: Artifact, artifacts: Artifact[]): ArtifactRelation[] {
  const relations: ArtifactRelation[] = []
  const push = (type: ArtifactRelation['type'], candidate: Artifact | undefined) => {
    if (!candidate || candidate.id === artifact.id || relations.some(relation => relation.artifact.id === candidate.id && relation.type === type)) return
    relations.push({ id: `${artifact.id}-${type}-${candidate.id}`, type, artifact: candidate })
  }
  const spec = artifact.spec ?? {}
  push('source', getArtifact(artifacts, String(spec.sourceArtifactId ?? '')))
  push('version', getArtifact(artifacts, String(spec.versionOf ?? '')))
  for (const child of childrenOf(artifact, artifacts)) push('derived', child)
  return relations
}

function searchableText(artifact: Artifact): string {
  return [
    artifact.title,
    artifact.content,
    artifact.kind,
    canvasKindLabel(canvasKindOf(artifact)),
    JSON.stringify(artifact.spec ?? {}),
  ].join('\n').toLowerCase()
}

export function searchArtifacts(artifacts: Artifact[], query: string): ArtifactSearchResult[] {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (!terms.length) return artifacts.map(artifact => ({ artifact, score: 1, matches: [] }))
  return artifacts.map(artifact => {
    const text = searchableText(artifact)
    const matches = terms.filter(term => text.includes(term))
    return { artifact, score: matches.length / terms.length, matches }
  }).filter(result => result.matches.length > 0).sort((a, b) => b.score - a.score)
}

export function filterArtifacts(artifacts: Artifact[], filter: ArtifactFilter = {}): Artifact[] {
  const results = searchArtifacts(artifacts, filter.query ?? '')
  const filtered = results.map(result => result.artifact).filter(artifact => {
    const kind = canvasKindOf(artifact)
    if (filter.kind && filter.kind !== 'all' && kind !== filter.kind) return false
    if (filter.threadId && artifact.threadId !== filter.threadId) return false
    if (filter.projectId && artifact.projectId !== filter.projectId) return false
    if (filter.archived !== undefined && artifact.archived === filter.archived) return filter.archived
    const updated = Date.parse(artifact.updatedAt)
    if (filter.dateFrom && updated < Date.parse(filter.dateFrom)) return false
    if (filter.dateTo && updated > Date.parse(filter.dateTo)) return false
    return true
  })
  return filtered.sort((a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt))
}

export function exportArtifact(artifact: Artifact): { filename: string; content: string; mimeType: string } {
  const item: CanvasItem = { ...artifact, canvasKind: canvasKindOf(artifact) }
  const language = inferLanguageFromArtifact(artifact)
  const extension = extensionFor(item.canvasKind, language)
  return {
    filename: downloadName(artifact.title, extension),
    content: normalizeCanvasContent(artifact.content),
    mimeType: extension === 'html' ? 'text/html' : 'text/plain',
  }
}

export function duplicateArtifact(artifact: Artifact, newId: string, now = new Date().toISOString()): Artifact {
  return {
    ...artifact,
    id: newId,
    title: `${artifact.title} (copy)`,
    updatedAt: now,
    versions: [...(artifact.versions ?? [])],
    spec: { ...(artifact.spec ?? {}) },
  }
}

export function archiveArtifact(artifact: Artifact, archived: boolean, now = new Date().toISOString()): Artifact {
  return { ...artifact, archived, updatedAt: now }
}

export function deleteArtifact(artifact: Artifact): boolean {
  return Boolean(artifact.id)
}

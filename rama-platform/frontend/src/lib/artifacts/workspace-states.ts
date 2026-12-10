import type { Artifact, ChatMessage } from '../../types'
import { type CanvasItem, type CanvasKind, type CanvasVersion, type DiffLine, type DiffStats, canvasKindOf, buildBlocks, collapseBlocks, blockHash, diffLines, diffStats, versionOf } from '../chat/canvas'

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

export type SaveState = 'local' | 'synced' | 'pending' | 'failed' | 'readonly'
export type SyncState = 'saved' | 'dirty' | 'syncing'

export function saveState(artifact: Artifact): SaveState {
  const state = artifact.spec?.saveState
  if (state === 'local' || state === 'synced' || state === 'pending' || state === 'failed' || state === 'readonly') return state
  return artifact.versions?.length ? 'local' : 'local'
}

function specId(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null
}

export function getLineage(artifact: Artifact, artifacts: Artifact[]): Artifact[] {
  const lineage: Artifact[] = []
  const seen = new Set<string>([artifact.id])
  let current: Artifact | undefined = artifact
  while (current) {
    const parentId: string | null = specId(current.spec?.sourceArtifactId) ?? specId(current.spec?.parentArtifactId) ?? specId(current.spec?.versionOf)
    if (!parentId || seen.has(parentId)) break
    const parent: Artifact | undefined = artifacts.find(candidate => candidate.id === parentId)
    if (!parent) break
    lineage.unshift(parent)
    seen.add(parent.id)
    current = parent
  }
  return lineage
}

function contentReferences(artifact: Artifact, artifacts: Artifact[]): Artifact[] {
  const content = artifact.content.toLowerCase()
  return artifacts.filter(candidate => {
    if (candidate.id === artifact.id) return false
    const title = candidate.title.toLowerCase()
    return title.length > 3 && content.includes(title)
  })
}

export function getReferences(artifact: Artifact, artifacts: Artifact[]): ArtifactRelation[] {
  const relations = new Map<string, ArtifactRelation>()
  const add = (type: ArtifactRelation['type'], candidate: Artifact | undefined) => {
    if (!candidate || candidate.id === artifact.id) return
    relations.set(`${type}:${candidate.id}`, { id: `${artifact.id}-${type}-${candidate.id}`, type, artifact: candidate })
  }
  const lineage = getLineage(artifact, artifacts)
  lineage.forEach(candidate => add('source', candidate))
  artifacts.filter(candidate => candidate.id !== artifact.id && (candidate.spec?.sourceArtifactId === artifact.id || candidate.spec?.parentArtifactId === artifact.id || candidate.spec?.versionOf === artifact.id)).forEach(candidate => add('derived', candidate))
  contentReferences(artifact, artifacts).forEach(candidate => add('reference', candidate))
  return [...relations.values()]
}

export function syncState(artifact: Artifact): SyncState {
  const state = saveState(artifact)
  if (state === 'pending') return 'syncing'
  if (state === 'failed') return 'dirty'
  if (state === 'readonly') return 'saved'
  return artifact.versions?.length ? 'saved' : 'saved'
}

export function compareBlocks(before: string, after: string): { added: string[]; removed: string[] } {
  const beforeBlocks = buildBlocks(before)
  const afterBlocks = buildBlocks(after)
  const beforeHashes = new Set(beforeBlocks.map(blockHash))
  const afterHashes = new Set(afterBlocks.map(blockHash))
  return {
    added: afterBlocks.filter((_, index) => !beforeHashes.has(blockHash(afterBlocks[index]))).slice(0, 20),
    removed: beforeBlocks.filter((_, index) => !afterHashes.has(blockHash(beforeBlocks[index]))).slice(0, 20),
  }
}

export function summarizeContent(content: string): { blocks: number; characters: number; lines: number } {
  return {
    blocks: buildBlocks(content).length,
    characters: content.length,
    lines: content ? content.split('\n').length : 0,
  }
}

export function isMarkdownArtifact(artifact: Artifact): boolean {
  return artifact.kind === 'document' || artifact.kind === 'brief' || artifact.kind === 'checklist' || artifact.kind === 'timeline' || canvasKindOf(artifact) === 'document'
}

export function artifactKindLabel(artifact: Artifact): string {
  return artifact.kind.replace(/_/g, ' ')
}

export { collapseBlocks, blockHash, diffLines, diffStats, versionOf }
export type { CanvasItem, CanvasKind, CanvasVersion, DiffLine, DiffStats, ChatMessage }

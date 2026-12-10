/**
 * Capability manifest — generated from the fence registry and artifact
 * registry so the model's view of what the UI can render can't drift from
 * what actually exists. Sent to the backend as `ui_capabilities`.
 */
import { getFence } from '../../components/chat/fenceRegistry'
import '../../components/chat/fences'
import { canvasKindOf } from './canvas'
import type { Artifact } from '../../types'

export interface UiCapability {
  /** Wire name sent to the model, e.g. 'chart@2'. */
  id: string
  /** Which surface renders it. */
  surface: 'fence' | 'artifact'
  /** Whether a rich (lazy) renderer is registered. */
  rich: boolean
}

const FENCE_IDS: Record<string, string> = {
  chart: 'chart@2',
  mermaid: 'mermaid',
  math: 'math',
  mathfence: 'math-fence',
  ascii: 'ascii',
  artifact: 'artifact',
}

/** Fence languages the renderer is guaranteed to handle. */
export function fenceCapabilities(): UiCapability[] {
  const out: UiCapability[] = []
  for (const [lang, id] of Object.entries(FENCE_IDS)) {
    if (getFence(lang)) out.push({ id, surface: 'fence', rich: true })
  }
  return out
}

/** Artifact canvas kinds the Canvas panel can preview/edit/export. */
export function artifactCapabilities(): UiCapability[] {
  const kinds = ['document', 'code', 'html', 'diagram', 'chart', 'math', 'data', 'image'] as const
  return kinds.map(kind => ({
    id: `artifact:${kind}`,
    surface: 'artifact' as const,
    rich: true,
  }))
}

/** Full manifest for the chat request. */
export function uiCapabilities(): string[] {
  return [
    ...fenceCapabilities().map(c => c.id),
    'table', 'callout', 'smiles',
  ]
}

/** Kind an artifact will resolve to — used by the model-facing docs/tests. */
export function artifactKindFor(item: Artifact) {
  return canvasKindOf(item)
}

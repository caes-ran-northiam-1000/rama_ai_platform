import type { Artifact } from '../types'
import { api } from './api/client'
import { artifactEvents } from './artifacts/artifactEvents'

export const APP_DATA_SPEC_KEY = 'ramaAppData'
export const APP_ID_SPEC_KEY = 'ramaAppId'
export const APP_ITEM_SPEC_KEY = 'ramaItemId'

export function appDataOf<T>(artifact: Artifact, appId: string): T | null {
  if (artifact.spec?.[APP_ID_SPEC_KEY] !== appId) return null
  const data = artifact.spec[APP_DATA_SPEC_KEY]
  return data !== null && typeof data === 'object' ? data as T : null
}

export function appDataArtifact<T>(input: {
  appId: string
  itemId: string
  title: string
  preview: string
  data: T
  updatedAt: number
  archived?: boolean
}): Artifact {
  const updatedAt = new Date(input.updatedAt).toISOString()
  return {
    id: `rama-app-${input.appId}-${input.itemId}`,
    title: input.title,
    kind: 'document',
    content: input.preview,
    spec: {
      [APP_ID_SPEC_KEY]: input.appId,
      [APP_ITEM_SPEC_KEY]: input.itemId,
      [APP_DATA_SPEC_KEY]: input.data,
    },
    updatedAt,
    versions: [{ content: input.preview, savedAt: updatedAt }],
    archived: input.archived ?? false,
  }
}

export function appDataArtifactSummary(artifact: Artifact): Artifact {
  const spec = { ...artifact.spec }
  delete spec[APP_DATA_SPEC_KEY]
  return { ...artifact, spec }
}

export async function listAppDataArtifacts(appId: string): Promise<Artifact[]> {
  const pageSize = 500
  const artifacts: Artifact[] = []
  for (let offset = 0; ; ) {
    const page = await api.artifacts.list({ appId, limit: pageSize, offset })
    artifacts.push(...page.filter(artifact => artifact.spec?.[APP_ID_SPEC_KEY] === appId))
    if (page.length < pageSize) return artifacts
    offset += page.length
  }
}

export async function saveAppDataArtifact(artifact: Artifact): Promise<void> {
  const saved = await api.artifacts.upsert(artifact)
  artifactEvents.updated(appDataArtifactSummary(saved))
}

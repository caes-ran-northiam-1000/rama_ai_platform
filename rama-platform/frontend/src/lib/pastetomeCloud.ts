import {
  appDataArtifact,
  appDataOf,
  APP_ITEM_SPEC_KEY,
  listAppDataArtifacts,
  saveAppDataArtifact,
} from './appDataArtifacts'
import { type Paste, type PasteCloudAdapter, type PasteCloudRecord } from './pastetome'

export const PASTETOME_APP_ID = 'pastetome'

interface PasteTombstone {
  id: string
  deleted: true
  deletedAt: number
}

export const pasteCloudStorage: PasteCloudAdapter = {
  async list() {
    const artifacts = await listAppDataArtifacts(PASTETOME_APP_ID)
    return artifacts.flatMap((artifact): PasteCloudRecord[] => {
      const data = appDataOf<Paste | PasteTombstone>(artifact, PASTETOME_APP_ID)
      if (!data || typeof data.id !== 'string' || artifact.spec?.[APP_ITEM_SPEC_KEY] !== data.id) {
        throw new Error(`Saved paste "${artifact.title}" has no valid data.`)
      }
      if ('deleted' in data && data.deleted === true && Number.isFinite(data.deletedAt)) {
        return [{ id: data.id, updatedAt: data.deletedAt, deleted: true as const }]
      }
      if (!isPaste(data)) {
        throw new Error(`Saved paste "${artifact.title}" has an unsupported format.`)
      }
      return [{ id: data.id, updatedAt: data.updatedAt, paste: data }]
    })
  },
  save: async paste => {
    const preview = paste.contentType === 'code'
      ? `\`\`\`${paste.language ?? ''}\n${paste.plainText.slice(0, 4000)}\n\`\`\``
      : paste.plainText.slice(0, 4000)
    const artifact = appDataArtifact({
      appId: PASTETOME_APP_ID,
      itemId: paste.id,
      title: paste.title,
      preview: preview || 'Saved in PasteToMe.',
      data: paste,
      updatedAt: paste.updatedAt,
      archived: paste.deletedAt !== undefined,
    })
    await saveAppDataArtifact(artifact)
  },
  purge: async (id, deletedAt) => {
    const tombstone: PasteTombstone = { id, deleted: true, deletedAt }
    const artifact = appDataArtifact({
      appId: PASTETOME_APP_ID,
      itemId: id,
      title: 'Deleted PasteToMe item',
      preview: 'This item was permanently deleted from PasteToMe.',
      data: tombstone,
      updatedAt: deletedAt,
      archived: true,
    })
    await saveAppDataArtifact(artifact)
  },
}

function isPaste(value: Paste | PasteTombstone): value is Paste {
  return 'content' in value
    && typeof value.title === 'string'
    && typeof value.plainText === 'string'
    && (value.contentType === 'text' || value.contentType === 'code')
    && typeof value.updatedAt === 'number'
}

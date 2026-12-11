import type { CreateDeckOptions } from '../../core/factories'
import { deserializeDeckFile } from '../../core/schema'
import type { Deck, DeckSummary, Id } from '../../core/types'
import { serializeDeckWithAssets } from '../export/json'
import { createIndexedDbStorage } from './indexedDb'
import type { SlidesStorage, StorageChange, StorageUsage } from './StorageAdapter'
import { appDataArtifact, appDataOf, listAppDataArtifacts, saveAppDataArtifact } from '../../../lib/appDataArtifacts'

const APP_ID = 'presentations'
const DELETE_QUEUE_KEY = 'rama.presentations.deleted.'
const SAVE_DEBOUNCE_MS = 600

interface PresentationData {
  deckId: string
  deckFile?: string
  thumbnail?: string
  deleted?: true
  deletedAt?: number
}

export type RamaSlidesSyncStatus = 'idle' | 'syncing' | 'synced' | 'error'

export interface RamaSlidesStorage extends SlidesStorage {
  sync(): Promise<void>
  syncStatus(): RamaSlidesSyncStatus
  syncError(): string | null
  subscribeSync(listener: () => void): () => void
}

export function createRamaArtifactStorage(userId: string): RamaSlidesStorage {
  const local = createIndexedDbStorage({
    dbName: `rama-presentations-${encodeURIComponent(userId)}`,
    version: 1,
  })
  const syncListeners = new Set<() => void>()
  const pendingSaves = new Map<Id, Deck>()
  const pendingDeletes = new Map<Id, number>()
  const deleteQueueKey = `${DELETE_QUEUE_KEY}${encodeURIComponent(userId)}`
  let state: RamaSlidesSyncStatus = 'idle'
  let error: string | null = null
  let syncPromise: Promise<void> | null = null
  let saveTimer: ReturnType<typeof setTimeout> | null = null

  const notifySync = () => syncListeners.forEach(listener => listener())
  const setSyncState = (next: RamaSlidesSyncStatus, message: string | null = null) => {
    state = next
    error = message
    notifySync()
  }
  const persistDeleteQueue = () => {
    try {
      localStorage.setItem(deleteQueueKey, JSON.stringify([...pendingDeletes]))
    } catch {
      setSyncState('error', 'Rama could not save the pending presentation deletions on this device.')
    }
  }
  try {
    const saved = localStorage.getItem(deleteQueueKey)
    const queue: unknown = saved ? JSON.parse(saved) : []
    if (Array.isArray(queue)) {
      for (const entry of queue) {
        if (Array.isArray(entry) && typeof entry[0] === 'string'
          && typeof entry[1] === 'number' && Number.isFinite(entry[1])) {
          pendingDeletes.set(entry[0], entry[1])
        }
      }
    }
  } catch {
    setSyncState('error', 'Rama could not read pending presentation deletions from this device.')
  }

  const saveCloudDeck = async (deck: Deck) => {
    const deckFile = await serializeDeckWithAssets(deck, local.getAssetBlob)
    const summary = (await local.listDecks()).find(item => item.id === deck.id)
    const artifact = appDataArtifact({
      appId: APP_ID,
      itemId: deck.id,
      title: deck.title || 'Untitled presentation',
      preview: `# ${deck.title || 'Untitled presentation'}\n\n${deck.slides.length} slides · My Presentations`,
      data: {
        deckId: deck.id,
        deckFile,
        ...(summary?.thumbnail ? { thumbnail: summary.thumbnail } : {}),
      } satisfies PresentationData,
      updatedAt: deck.updatedAt,
    })
    await saveAppDataArtifact(artifact)
  }

  const saveTombstone = async (deckId: Id, deletedAt: number) => {
    const artifact = appDataArtifact({
      appId: APP_ID,
      itemId: deckId,
      title: 'Deleted presentation',
      preview: 'This presentation was deleted from My Presentations.',
      data: { deckId, deleted: true, deletedAt } satisfies PresentationData,
      updatedAt: deletedAt,
      archived: true,
    })
    await saveAppDataArtifact(artifact)
  }

  const importCloudDeck = async (deckId: Id, data: PresentationData) => {
    if (!data.deckFile) throw new Error(`Saved presentation "${deckId}" has no deck data.`)
    const parsed = deserializeDeckFile(data.deckFile)
    if (parsed.deck.id !== deckId) throw new Error(`Saved presentation "${deckId}" has an invalid deck id.`)
    const existing = (await local.listDecks()).some(item => item.id === deckId)
    if (existing) await local.deleteDeck(deckId)
    const importedId = await local.importJson(data.deckFile)
    if (importedId !== deckId) throw new Error(`Saved presentation "${deckId}" could not be restored with its original id.`)
    const imported = await local.loadDeck(importedId)
    if (imported.updatedAt !== parsed.deck.updatedAt) {
      await local.saveDeck({ ...imported, updatedAt: parsed.deck.updatedAt })
    }
    if (data.thumbnail) await local.setThumbnail(deckId, data.thumbnail)
  }

  const flushPending = async () => {
    for (const [deckId, deletedAt] of [...pendingDeletes]) {
      await saveTombstone(deckId, deletedAt)
      pendingDeletes.delete(deckId)
      persistDeleteQueue()
    }
    for (const [deckId, deck] of [...pendingSaves]) {
      if (pendingDeletes.has(deckId)) continue
      await saveCloudDeck(deck)
      if (pendingSaves.get(deckId) === deck) pendingSaves.delete(deckId)
    }
  }

  const scheduleFlush = (delay = SAVE_DEBOUNCE_MS) => {
    if (saveTimer) clearTimeout(saveTimer)
    saveTimer = setTimeout(() => {
      saveTimer = null
      void sync()
    }, delay)
  }

  const sync = (): Promise<void> => {
    if (syncPromise) return syncPromise
    setSyncState('syncing')
    syncPromise = (async () => {
      const artifacts = await listAppDataArtifacts(APP_ID)
      const remote = new Map<Id, { deck?: Deck; data: PresentationData }>()
      for (const artifact of artifacts) {
        const data = appDataOf<PresentationData>(artifact, APP_ID)
        if (!data || typeof data.deckId !== 'string') {
          throw new Error(`Saved presentation "${artifact.title}" has invalid data.`)
        }
        if (data.deleted) {
          remote.set(data.deckId, { data })
          continue
        }
        if (!data.deckFile) throw new Error(`Saved presentation "${artifact.title}" has no deck file.`)
        const deck = deserializeDeckFile(data.deckFile).deck
        if (deck.id !== data.deckId) throw new Error(`Saved presentation "${artifact.title}" has a mismatched id.`)
        remote.set(data.deckId, { deck, data })
      }

      const localDecks = await local.listDecks()
      const localById = new Map(localDecks.map(deck => [deck.id, deck]))
      for (const [deckId, record] of remote) {
        if (record.data.deleted) {
          pendingSaves.delete(deckId)
          if (localById.has(deckId)) {
            await local.deleteDeck(deckId)
            localById.delete(deckId)
          }
          continue
        }
        if (pendingDeletes.has(deckId) || !record.deck) continue
        const localSummary = localById.get(deckId)
        if (pendingSaves.has(deckId)) continue
        if (!localSummary || record.deck.updatedAt >= localSummary.updatedAt) {
          await importCloudDeck(deckId, record.data)
          localById.set(deckId, { ...localSummary, ...summarizeForSync(record.deck) })
        } else {
          pendingSaves.set(deckId, await local.loadDeck(deckId))
        }
      }
      for (const deckId of localById.keys()) {
        if (!remote.has(deckId) && !pendingDeletes.has(deckId)) {
          pendingSaves.set(deckId, await local.loadDeck(deckId))
        } else if (pendingSaves.has(deckId) && !pendingDeletes.has(deckId)) {
          pendingSaves.set(deckId, await local.loadDeck(deckId))
        }
      }

      await flushPending()
      if (pendingSaves.size || pendingDeletes.size) scheduleFlush()
      else setSyncState('synced')
    })().catch(cause => {
      setSyncState('error', `My Presentations could not sync with Rama: ${cause instanceof Error ? cause.message : 'network error'}. Local decks are retained and will retry.`)
    }).finally(() => {
      syncPromise = null
      notifySync()
    })
    return syncPromise
  }

  const scheduleDeckSave = (deck: Deck) => {
    if (pendingDeletes.has(deck.id)) return
    pendingSaves.set(deck.id, structuredClone(deck))
    setSyncState('syncing')
    scheduleFlush()
  }

  const storage: RamaSlidesStorage = {
    kind: 'rama-artifact-sync',
    listDecks: async () => {
      await sync()
      return local.listDecks()
    },
    loadDeck: async id => {
      try {
        return await local.loadDeck(id)
      } catch (cause) {
        await sync()
        return local.loadDeck(id).catch(() => { throw cause })
      }
    },
    saveDeck: async deck => {
      await local.saveDeck(deck)
      scheduleDeckSave(deck)
    },
    createDeck: async (options?: CreateDeckOptions) => {
      const deck = await local.createDeck(options)
      scheduleDeckSave(deck)
      return deck
    },
    duplicateDeck: async id => {
      const deck = await local.duplicateDeck(id)
      scheduleDeckSave(deck)
      return deck
    },
    deleteDeck: async id => {
      await local.deleteDeck(id)
      pendingSaves.delete(id)
      pendingDeletes.set(id, Date.now())
      persistDeleteQueue()
      scheduleFlush(0)
    },
    setThumbnail: async (id, dataUrl) => {
      await local.setThumbnail(id, dataUrl)
      const deck = await local.loadDeck(id)
      scheduleDeckSave(deck)
    },
    putAsset: (meta, blob) => local.putAsset(meta, blob),
    getAssetBlob: id => local.getAssetBlob(id),
    deleteAsset: id => local.deleteAsset(id),
    pruneOrphanAssets: () => local.pruneOrphanAssets(),
    importJson: async text => {
      const id = await local.importJson(text)
      scheduleDeckSave(await local.loadDeck(id))
      return id
    },
    subscribe: listener => local.subscribe(listener),
    getUsage: (): Promise<StorageUsage | null> => local.getUsage(),
    close: () => {
      if (saveTimer) clearTimeout(saveTimer)
      local.close()
    },
    sync,
    syncStatus: () => state,
    syncError: () => error,
    subscribeSync: listener => {
      syncListeners.add(listener)
      return () => { syncListeners.delete(listener) }
    },
  }

  return storage
}

function summarizeForSync(deck: Deck): DeckSummary {
  return {
    id: deck.id,
    title: deck.title,
    createdAt: deck.createdAt,
    updatedAt: deck.updatedAt,
    slideCount: deck.slides.length,
  }
}

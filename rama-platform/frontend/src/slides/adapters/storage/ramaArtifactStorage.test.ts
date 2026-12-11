import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Artifact } from '../../../types'
import { appDataArtifact } from '../../../lib/appDataArtifacts'
import { createDeck } from '../../core/factories'
import { deserializeDeckFile, serializeDeck } from '../../core/schema'
import type { Deck, Id } from '../../core/types'
import type { SlidesStorage } from './StorageAdapter'

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  upsert: vi.fn(),
  createIndexedDbStorage: vi.fn(),
  updated: vi.fn(),
}))

vi.mock('../../../lib/api/client', () => ({
  api: { artifacts: { list: mocks.list, upsert: mocks.upsert } },
}))
vi.mock('../../../lib/artifacts/artifactEvents', () => ({
  artifactEvents: { updated: mocks.updated },
}))
vi.mock('./indexedDb', () => ({
  createIndexedDbStorage: mocks.createIndexedDbStorage,
}))

import { createRamaArtifactStorage } from './ramaArtifactStorage'

let remoteArtifacts: Artifact[]
const browserData = new Map<string, string>()

function memoryStorage(): SlidesStorage {
  const decks = new Map<Id, Deck>()
  return {
    kind: 'memory-test',
    listDecks: async () => [...decks.values()].map(deck => ({
      id: deck.id,
      title: deck.title,
      createdAt: deck.createdAt,
      updatedAt: deck.updatedAt,
      slideCount: deck.slides.length,
    })),
    loadDeck: async id => {
      const deck = decks.get(id)
      if (!deck) throw new Error(`Missing deck: ${id}`)
      return structuredClone(deck)
    },
    saveDeck: async deck => { decks.set(deck.id, structuredClone(deck)) },
    createDeck: async options => {
      const deck = createDeckFactory(options)
      decks.set(deck.id, deck)
      return deck
    },
    duplicateDeck: async id => {
      const original = decks.get(id)
      if (!original) throw new Error(`Missing deck: ${id}`)
      const deck = createDeckFactory({ title: `${original.title} copy` })
      decks.set(deck.id, deck)
      return deck
    },
    deleteDeck: async id => { decks.delete(id) },
    setThumbnail: async () => undefined,
    putAsset: async () => undefined,
    getAssetBlob: async () => null,
    deleteAsset: async () => undefined,
    pruneOrphanAssets: async () => 0,
    importJson: async text => {
      const deck = deserializeDeckFile(text).deck
      decks.set(deck.id, structuredClone(deck))
      return deck.id
    },
    subscribe: () => () => undefined,
    getUsage: async () => null,
    close: () => undefined,
  }
}

function createDeckFactory(options?: Parameters<typeof createDeck>[0]): Deck {
  return createDeck(options)
}

beforeEach(() => {
  browserData.clear()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => browserData.get(key) ?? null,
    setItem: (key: string, value: string) => { browserData.set(key, value) },
    removeItem: (key: string) => { browserData.delete(key) },
    clear: () => { browserData.clear() },
  })
  remoteArtifacts = []
  vi.clearAllMocks()
  mocks.list.mockImplementation(async () => remoteArtifacts)
  mocks.upsert.mockImplementation(async (artifact: Artifact) => {
    remoteArtifacts = remoteArtifacts.filter(item => item.id !== artifact.id)
    remoteArtifacts.push(artifact)
    return artifact
  })
  mocks.createIndexedDbStorage.mockImplementation(() => memoryStorage())
})

describe('Rama presentation artifact storage', () => {
  it('uploads local decks once and publishes a summary without app payload data', async () => {
    const storage = createRamaArtifactStorage('user-1')
    const deck = createDeck({ id: 'deck-cloud-1', title: 'Cloud deck' })

    await storage.saveDeck(deck)
    await storage.sync()

    expect(remoteArtifacts).toHaveLength(1)
    expect(remoteArtifacts[0]?.spec?.ramaAppData).toMatchObject({ deckId: deck.id })
    expect(storage.syncStatus()).toBe('synced')
    expect(mocks.updated).toHaveBeenCalledWith(expect.objectContaining({
      id: remoteArtifacts[0]?.id,
      spec: { ramaAppId: 'presentations', ramaItemId: deck.id },
    }))

    await storage.sync()
    expect(mocks.upsert).toHaveBeenCalledTimes(1)
    storage.close()
  })

  it('restores a cloud deck on a new device and syncs deletion as an archived tombstone', async () => {
    const deck = createDeck({ id: 'deck-cloud-2', title: 'Restored deck' })
    remoteArtifacts = [appDataArtifact({
      appId: 'presentations',
      itemId: deck.id,
      title: deck.title,
      preview: 'A saved presentation.',
      data: { deckId: deck.id, deckFile: serializeDeck(deck) },
      updatedAt: deck.updatedAt,
    })]
    const storage = createRamaArtifactStorage('user-2')

    expect(await storage.listDecks()).toMatchObject([{ id: deck.id, title: deck.title }])

    await storage.deleteDeck(deck.id)
    await storage.sync()

    expect(remoteArtifacts[0]).toMatchObject({
      archived: true,
      spec: {
        ramaAppData: { deckId: deck.id, deleted: true },
      },
    })

    const anotherDevice = createRamaArtifactStorage('user-3')
    expect(await anotherDevice.listDecks()).toEqual([])
    storage.close()
    anotherDevice.close()
  })
})

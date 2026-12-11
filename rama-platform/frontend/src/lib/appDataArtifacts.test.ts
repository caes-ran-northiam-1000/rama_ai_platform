import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  upsert: vi.fn(),
  updated: vi.fn(),
}))

vi.mock('./api/client', () => ({
  api: { artifacts: { list: mocks.list, upsert: mocks.upsert } },
}))
vi.mock('./artifacts/artifactEvents', () => ({
  artifactEvents: { updated: mocks.updated },
}))

import {
  appDataArtifact,
  listAppDataArtifacts,
  saveAppDataArtifact,
} from './appDataArtifacts'

beforeEach(() => {
  vi.clearAllMocks()
})

describe('app-scoped artifacts', () => {
  it('fetches every app-data page and filters records by app id', async () => {
    const firstPage = Array.from({ length: 500 }, (_, index) => appDataArtifact({
      appId: 'presentations',
      itemId: `deck-${index}`,
      title: `Deck ${index}`,
      preview: 'Saved presentation.',
      data: { deckId: `deck-${index}` },
      updatedAt: index,
    }))
    const finalPage = [appDataArtifact({
      appId: 'presentations',
      itemId: 'deck-last',
      title: 'Last deck',
      preview: 'Saved presentation.',
      data: { deckId: 'deck-last' },
      updatedAt: 501,
    }), appDataArtifact({
      appId: 'pastetome',
      itemId: 'paste-1',
      title: 'Paste',
      preview: 'Saved paste.',
      data: { id: 'paste-1' },
      updatedAt: 502,
    })]
    mocks.list.mockResolvedValueOnce(firstPage).mockResolvedValueOnce(finalPage)

    const result = await listAppDataArtifacts('presentations')

    expect(result).toHaveLength(501)
    expect(mocks.list).toHaveBeenNthCalledWith(1, { appId: 'presentations', limit: 500, offset: 0 })
    expect(mocks.list).toHaveBeenNthCalledWith(2, { appId: 'presentations', limit: 500, offset: 500 })
  })

  it('keeps large app payloads out of general saved-artifact events', async () => {
    const full = appDataArtifact({
      appId: 'pastetome',
      itemId: 'paste-1',
      title: 'Snippet',
      preview: 'print(1)',
      data: { content: 'print(1)' },
      updatedAt: 100,
    })
    mocks.upsert.mockResolvedValue(full)

    await saveAppDataArtifact(full)

    expect(mocks.upsert).toHaveBeenCalledWith(full)
    expect(mocks.updated).toHaveBeenCalledWith(expect.objectContaining({
      id: full.id,
      spec: { ramaAppId: 'pastetome', ramaItemId: 'paste-1' },
    }))
    expect(mocks.updated.mock.calls[0]?.[0]).not.toHaveProperty('spec.ramaAppData')
  })
})

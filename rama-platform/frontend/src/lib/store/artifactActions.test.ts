import { beforeEach, describe, expect, it, vi } from 'vitest'
import { waitFor } from '@testing-library/react'
import type { Dispatch, SetStateAction } from 'react'
import type { Artifact } from '../../types'

const mocks = vi.hoisted(() => ({
  upsert: vi.fn(async () => undefined),
  saveVersion: vi.fn(async () => undefined),
}))

vi.mock('../api/client', () => ({
  api: { artifacts: { upsert: mocks.upsert, saveVersion: mocks.saveVersion } },
}))
vi.mock('../artifacts/artifactEvents', () => ({
  artifactEvents: { created: vi.fn(), updated: vi.fn(), versioned: vi.fn() },
}))

import { createArtifactActions } from './artifactActions'
import { api } from '../api/client'

const source: Artifact = {
  id: 'artifact-old',
  title: 'Saved research',
  kind: 'document',
  content: '# Findings',
  threadId: 'thread-old',
  messageId: 'message-old',
  updatedAt: '2026-12-10T12:00:00.000Z',
  versions: [{ content: '# Findings', savedAt: '2026-12-10T12:00:00.000Z' }],
}

beforeEach(() => vi.clearAllMocks())

describe('addArtifactToActiveCanvas', () => {
  it('copies a saved artifact into the active conversation without changing the original', () => {
    let currentArtifacts = [source]
    const setArtifacts: Dispatch<SetStateAction<Artifact[]>> = updater => {
      currentArtifacts = typeof updater === 'function' ? updater(currentArtifacts) : updater
    }
    const showToast = vi.fn()
    const actions = createArtifactActions({
      artifacts: currentArtifacts,
      threads: [],
      activeThreadId: 'thread-current',
      setArtifacts,
      showToast,
    })

    const addedId = actions.addArtifactToActiveCanvas(source.id)

    expect(addedId).toBeTruthy()
    expect(addedId).not.toBe(source.id)
    expect(currentArtifacts).toHaveLength(2)
    expect(currentArtifacts[0]).toMatchObject({
      id: addedId,
      title: source.title,
      content: source.content,
      threadId: 'thread-current',
      spec: { branchOf: source.id, workspacePinOf: source.id },
    })
    expect(currentArtifacts[0].messageId).toBeUndefined()
    expect(currentArtifacts[0].versions).toHaveLength(1)
    expect(currentArtifacts[1]).toEqual(source)
    expect(api.artifacts.upsert).toHaveBeenCalledWith(currentArtifacts[0])
    expect(showToast).toHaveBeenCalledWith(`Pinned "${source.title}" to workspace`)
  })

  it('creates an active copy when pinning an archived artifact', () => {
    const archivedSource = { ...source, archived: true }
    let currentArtifacts: Artifact[] = [archivedSource]
    const setArtifacts: Dispatch<SetStateAction<Artifact[]>> = updater => {
      currentArtifacts = typeof updater === 'function' ? updater(currentArtifacts) : updater
    }
    const actions = createArtifactActions({
      artifacts: currentArtifacts,
      threads: [],
      activeThreadId: 'thread-old',
      setArtifacts,
      showToast: vi.fn(),
    })

    const pinnedId = actions.addArtifactToActiveCanvas(source.id)

    expect(pinnedId).not.toBe(source.id)
    expect(currentArtifacts[0]).toMatchObject({
      id: pinnedId,
      threadId: 'thread-old',
      archived: false,
    })
    expect(currentArtifacts[1]).toEqual(archivedSource)
  })

  it('copies a saved artifact into the global Canvas when no conversation is active', () => {
    let currentArtifacts = [source]
    const setArtifacts: Dispatch<SetStateAction<Artifact[]>> = updater => {
      currentArtifacts = typeof updater === 'function' ? updater(currentArtifacts) : updater
    }
    const actions = createArtifactActions({
      artifacts: currentArtifacts,
      threads: [],
      activeThreadId: null,
      setArtifacts,
      showToast: vi.fn(),
    })

    const addedId = actions.addArtifactToActiveCanvas(source.id)

    expect(addedId).toBeTruthy()
    expect(addedId).not.toBe(source.id)
    expect(currentArtifacts[0]).toMatchObject({
      id: addedId,
      title: source.title,
      content: source.content,
      spec: { branchOf: source.id, workspacePinOf: source.id },
    })
    expect(currentArtifacts[0].threadId).toBeUndefined()
    expect(currentArtifacts[1]).toEqual(source)
    expect(api.artifacts.upsert).toHaveBeenCalledWith(currentArtifacts[0])
  })

  it('returns the original when the artifact already belongs to the global Canvas', () => {
    const setArtifacts = vi.fn<Dispatch<SetStateAction<Artifact[]>>>()
    const actions = createArtifactActions({
      artifacts: [{ ...source, threadId: undefined }],
      threads: [],
      activeThreadId: null,
      setArtifacts,
      showToast: vi.fn(),
    })

    expect(actions.addArtifactToActiveCanvas(source.id)).toBe(source.id)
    expect(setArtifacts).not.toHaveBeenCalled()
  })

  it('unpins a copied saved artifact from the active workspace', () => {
    const pinnedCopy: Artifact = {
      ...source,
      id: 'pinned-copy',
      threadId: 'thread-current',
      spec: { branchOf: source.id, workspacePinOf: source.id },
    }
    let currentArtifacts: Artifact[] = [pinnedCopy, source]
    const setArtifacts: Dispatch<SetStateAction<Artifact[]>> = updater => {
      currentArtifacts = typeof updater === 'function' ? updater(currentArtifacts) : updater
    }
    const showToast = vi.fn()
    const actions = createArtifactActions({
      artifacts: currentArtifacts,
      threads: [],
      activeThreadId: 'thread-current',
      setArtifacts,
      showToast,
    })

    expect(actions.unpinArtifactFromActiveCanvas(source.id)).toBe(true)

    expect(currentArtifacts[0]).toMatchObject({
      id: pinnedCopy.id,
      archived: true,
    })
    expect(currentArtifacts[1]).toEqual(source)
    expect(api.artifacts.upsert).toHaveBeenCalledWith(currentArtifacts[0])
    expect(showToast).toHaveBeenCalledWith(`Unpinned "${source.title}" from workspace`)
  })
})

describe('archiveLegacyShelfNoteCopies', () => {
  it('archives legacy note artifacts only in the active workspace', () => {
    const legacyCopy: Artifact = {
      ...source,
      id: 'shelf-note-copy',
      title: 'Original shelf note',
      spec: { sourceShelfNoteId: 'shelf-note-1' },
    }
    const otherThreadCopy: Artifact = {
      ...legacyCopy,
      id: 'other-thread-copy',
      threadId: 'thread-other',
    }
    let currentArtifacts: Artifact[] = [legacyCopy, otherThreadCopy]
    const setArtifacts: Dispatch<SetStateAction<Artifact[]>> = updater => {
      currentArtifacts = typeof updater === 'function' ? updater(currentArtifacts) : updater
    }
    const showToast = vi.fn()
    const actions = createArtifactActions({
      artifacts: currentArtifacts,
      threads: [],
      activeThreadId: 'thread-old',
      setArtifacts,
      showToast,
    })

    expect(actions.archiveLegacyShelfNoteCopies('shelf-note-1')).toBe(true)
    expect(currentArtifacts[0]).toMatchObject({ archived: true, content: source.content })
    expect(currentArtifacts[1]).toEqual(otherThreadCopy)
    expect(api.artifacts.upsert).toHaveBeenCalledWith(currentArtifacts[0])
  })
})

describe('saveArtifactVersion', () => {
  it('surfaces server persistence failure while retaining the local session version', async () => {
    let currentArtifacts: Artifact[] = [source]
    const setArtifacts: Dispatch<SetStateAction<Artifact[]>> = updater => {
      currentArtifacts = typeof updater === 'function' ? updater(currentArtifacts) : updater
    }
    const showToast = vi.fn()
    mocks.saveVersion.mockRejectedValueOnce(new Error('offline'))
    const actions = createArtifactActions({
      artifacts: currentArtifacts, threads: [], activeThreadId: null,
      setArtifacts, showToast,
    })

    actions.saveArtifactVersion(source.id, '# Revised', 'Reviewed')

    expect(currentArtifacts[0].content).toBe('# Revised')
    await waitFor(() => expect(showToast).toHaveBeenCalledWith(
      'Version is saved in this session, but server sync failed.'))
  })
})

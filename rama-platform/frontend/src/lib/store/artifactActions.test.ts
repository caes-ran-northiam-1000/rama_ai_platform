import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Dispatch, SetStateAction } from 'react'
import type { Artifact } from '../../types'

const mocks = vi.hoisted(() => ({ upsert: vi.fn(async () => undefined) }))

vi.mock('../api/client', () => ({
  api: { artifacts: { upsert: mocks.upsert } },
}))
vi.mock('../artifacts/artifactEvents', () => ({
  artifactEvents: { created: vi.fn() },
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
      spec: { branchOf: source.id },
    })
    expect(currentArtifacts[0].messageId).toBeUndefined()
    expect(currentArtifacts[0].versions).toHaveLength(1)
    expect(currentArtifacts[1]).toEqual(source)
    expect(api.artifacts.upsert).toHaveBeenCalledWith(currentArtifacts[0])
    expect(showToast).toHaveBeenCalledWith(`Added "${source.title}" to active Canvas`)
  })

  it('returns the original when no conversation-specific copy is needed', () => {
    const setArtifacts = vi.fn<Dispatch<SetStateAction<Artifact[]>>>()
    const actions = createArtifactActions({
      artifacts: [source],
      threads: [],
      activeThreadId: null,
      setArtifacts,
      showToast: vi.fn(),
    })

    expect(actions.addArtifactToActiveCanvas(source.id)).toBe(source.id)
    expect(setArtifacts).not.toHaveBeenCalled()
  })
})

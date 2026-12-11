// @vitest-environment jsdom

import { beforeEach, describe, expect, it } from 'vitest'
import {
  readCanvasWorkspace,
  setWorkspaceShelfNotePinned,
  writeCanvasWorkspace,
} from './artifact-workspace'

describe('Canvas workspace Shelf note pins', () => {
  beforeEach(() => {
    const values = new Map<string, string>()
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      value: {
        getItem: (key: string) => values.get(key) ?? null,
        setItem: (key: string, value: string) => values.set(key, value),
      },
    })
  })

  it('persists note references per workspace without duplicate pins', () => {
    const state = readCanvasWorkspace('thread-1')
    const pinned = setWorkspaceShelfNotePinned(
      setWorkspaceShelfNotePinned(state, 'note-1', true),
      'note-1',
      true,
    )
    writeCanvasWorkspace('thread-1', pinned)

    expect(readCanvasWorkspace('thread-1').pinnedShelfNoteIds).toEqual(['note-1'])
    expect(readCanvasWorkspace('thread-2').pinnedShelfNoteIds).toEqual([])
  })

  it('removes a note reference without affecting other workspace state', () => {
    const state = {
      ...readCanvasWorkspace('thread-1'),
      selectedId: 'artifact-1',
      pinnedShelfNoteIds: ['note-1', 'note-2'],
    }

    expect(setWorkspaceShelfNotePinned(state, 'note-1', false)).toMatchObject({
      selectedId: 'artifact-1',
      pinnedShelfNoteIds: ['note-2'],
    })
  })
})

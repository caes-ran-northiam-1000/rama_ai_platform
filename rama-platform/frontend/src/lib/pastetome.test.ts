import { describe, expect, it } from 'vitest'
import {
  createPaste, createPasteStore, derivePasteTitle, filterPastes, pasteStorageKey,
  searchPastes, sortPastes, updatePaste, type PasteStorage,
} from './pastetome'

function memoryStorage(): PasteStorage {
  const values = new Map<string, string>()
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => { values.set(key, value) },
  }
}

describe('PasteToMe content and storage', () => {
  it('derives and updates titles from formatted content without mutating the original', () => {
    const paste = createPaste({ title: '', content: '<p>Useful <strong>snippet</strong></p>', contentType: 'text' }, 100)
    const next = updatePaste(paste, { content: '<p>Updated title</p>' }, 200)

    expect(paste.title).toBe('Useful snippet')
    expect(next.title).toBe('Updated title')
    expect(next.updatedAt).toBe(200)
    expect(paste.content).toContain('Useful')
    expect(derivePasteTitle('')).toBe('Untitled')
  })

  it('filters by type, requires every search term, and keeps pinned items first when sorting', () => {
    const text = createPaste({ title: 'Release notes', content: '<p>small update</p>', contentType: 'text' }, 100)
    const code = { ...createPaste({ title: 'Helper', content: '<p>typescript copy</p>', contentType: 'code' }, 200), pinned: true }

    expect(filterPastes([text, code], 'code')).toEqual([code])
    expect(searchPastes([text, code], 'helper typescript')).toEqual([code])
    expect(sortPastes([text, code], 'recent')).toEqual([code, text])
    expect(pasteStorageKey('user-1')).toBe('hotmt:user-1:pastes')
  })

  it('moves pastes to the recoverable bin, restores them, persists and can empty it', () => {
    const storage = memoryStorage()
    const store = createPasteStore('test', storage)
    const paste = createPaste({ title: 'A note', content: '<p>Body</p>', contentType: 'text' }, 100)
    store.save(paste)
    store.remove(paste.id)

    expect(store.list()).toEqual([])
    expect(store.trash()[0].id).toBe(paste.id)
    expect(storage.getItem(pasteStorageKey('test'))).toContain('"schemaVersion":2')

    store.restore(paste.id)
    expect(store.list()[0].id).toBe(paste.id)
    store.clear()
    store.emptyTrash()
    expect(store.trash()).toEqual([])
    store.dispose()
  })

  it('does not overwrite data written by a newer PasteToMe schema', () => {
    const existing = '{"schemaVersion":99,"pastes":[]}'
    const writes: string[] = []
    const storage: PasteStorage = {
      getItem: () => existing,
      setItem: (_key, value) => { writes.push(value) },
    }
    const store = createPasteStore('future', storage)
    store.save(createPaste({ title: 'Local only', content: '<p>Draft</p>', contentType: 'text' }))

    expect(store.error()).toContain('newer')
    expect(writes).toEqual([])
    store.dispose()
  })
})

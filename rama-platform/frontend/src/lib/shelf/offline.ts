// Offline layer for shelf notes: IndexedDB cache of notes + an outbox of
// queued mutations replayed when connectivity returns. API failures with
// kind 'network' trigger the cache/outbox paths; everything else surfaces
// honestly as an error.

const DB = 'rama-shelf-offline'
const STORE = 'kv'

function idb(): Promise<IDBDatabase> {
  return new Promise((res, rej) => {
    const r = indexedDB.open(DB, 1)
    r.onupgradeneeded = () => {
      if (!r.result.objectStoreNames.contains(STORE)) r.result.createObjectStore(STORE)
    }
    r.onsuccess = () => res(r.result)
    r.onerror = () => rej(r.error)
  })
}

async function idbGet<T>(key: string): Promise<T | undefined> {
  const db = await idb()
  return new Promise((res, rej) => {
    const tx = db.transaction(STORE, 'readonly')
    const rq = tx.objectStore(STORE).get(key)
    rq.onsuccess = () => res(rq.result as T | undefined)
    rq.onerror = () => rej(rq.error)
  })
}

async function idbSet(key: string, val: unknown): Promise<void> {
  const db = await idb()
  return new Promise((res, rej) => {
    const tx = db.transaction(STORE, 'readwrite')
    tx.objectStore(STORE).put(val, key)
    tx.oncomplete = () => res()
    tx.onerror = () => rej(tx.error)
  })
}

async function idbDel(key: string): Promise<void> {
  const db = await idb()
  return new Promise((res, rej) => {
    const tx = db.transaction(STORE, 'readwrite')
    tx.objectStore(STORE).delete(key)
    tx.oncomplete = () => res()
    tx.onerror = () => rej(tx.error)
  })
}

const LIST_KEY = 'notes:list'
const NOTE_PREFIX = 'note:'
const OUTBOX_KEY = 'outbox'

export interface OutboxItem {
  id: string
  op: 'create' | 'update' | 'remove' | 'transition'
  noteId?: string
  payload: Record<string, unknown>
  queued_at: number
}

export const offline = {
  async cacheList(items: unknown[]): Promise<void> {
    try { await idbSet(LIST_KEY, items) } catch { /* storage full/blocked */ }
  },
  async cachedList<T>(): Promise<T[] | null> {
    try { return (await idbGet<T[]>(LIST_KEY)) ?? null } catch { return null }
  },
  async cacheNote(note: Record<string, unknown> & { note_id?: string }): Promise<void> {
    if (!note.note_id) return
    try { await idbSet(NOTE_PREFIX + note.note_id, note) } catch { /* noop */ }
  },
  async cachedNote<T>(id: string): Promise<T | null> {
    try { return (await idbGet<T>(NOTE_PREFIX + id)) ?? null } catch { return null }
  },
  async dropNote(id: string): Promise<void> {
    try { await idbDel(NOTE_PREFIX + id) } catch { /* noop */ }
  },
  async outbox(): Promise<OutboxItem[]> {
    try { return (await idbGet<OutboxItem[]>(OUTBOX_KEY)) ?? [] } catch { return [] }
  },
  async enqueue(item: Omit<OutboxItem, 'id' | 'queued_at'>): Promise<void> {
    const items = await this.outbox()
    items.push({ ...item, id: `ob_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
                 queued_at: Date.now() })
    try { await idbSet(OUTBOX_KEY, items) } catch { /* noop */ }
  },
  async outboxCount(): Promise<number> {
    return (await this.outbox()).length
  },
  async setOutbox(items: OutboxItem[]): Promise<void> {
    try { await idbSet(OUTBOX_KEY, items) } catch { /* noop */ }
  },
  async clearOutbox(): Promise<void> {
    try { await idbDel(OUTBOX_KEY) } catch { /* noop */ }
  },
}

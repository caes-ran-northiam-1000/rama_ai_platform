import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * Generalised per-device draft store. Any surface that edits something the
 * server considers canonical (Canvas artifacts, the chat composer, forms)
 * can keep in-progress text here: debounced writes, flush on hide/unmount,
 * and restore-on-open. Storage failures are swallowed — the in-memory map
 * still works for the session.
 */
export interface DraftStorage {
  read(key: string): string | null
  write(key: string, value: string): void
  clear(key: string): void
}

export function createDraftStorage(prefix: string, maxChars = 500_000): DraftStorage {
  return {
    read(key) {
      try {
        return window.localStorage.getItem(prefix + key)
      } catch {
        return null
      }
    },
    write(key, value) {
      if (value.length > maxChars) return
      try {
        window.localStorage.setItem(prefix + key, value)
      } catch {
        // Storage unavailable or full; the in-memory draft still works.
      }
    },
    clear(key) {
      try {
        window.localStorage.removeItem(prefix + key)
      } catch {
        // Nothing to clear if storage is unavailable.
      }
    },
  }
}

export interface LocalDrafts {
  /** In-memory working copies by key. */
  drafts: Record<string, string>
  /** Record an edit; persisted after `debounceMs` of quiet. */
  update: (key: string, content: string) => void
  /** Drop the draft for a key (after save or explicit discard). */
  discard: (key: string) => void
  /** Write every pending draft now (mode switch, close, page hide). */
  flush: () => void
  /** Read the persisted draft for a key without marking it active. */
  read: (key: string) => string | null
  /** Adopt a persisted draft into memory (e.g. on first open). */
  restore: (key: string, content: string) => void
}

export function useLocalDrafts(
  storage: DraftStorage,
  debounceMs = 600,
): LocalDrafts {
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const pending = useRef(new Map<string, string>())
  const timers = useRef(new Map<string, number>())

  const flushKey = useCallback((key: string) => {
    const timer = timers.current.get(key)
    if (timer !== undefined) {
      window.clearTimeout(timer)
      timers.current.delete(key)
    }
    const value = pending.current.get(key)
    if (value === undefined) return
    pending.current.delete(key)
    storage.write(key, value)
  }, [storage])

  const flush = useCallback(() => {
    for (const key of [...pending.current.keys()]) flushKey(key)
  }, [flushKey])

  const update = useCallback((key: string, content: string) => {
    setDrafts(current => ({ ...current, [key]: content }))
    pending.current.set(key, content)
    const existing = timers.current.get(key)
    if (existing !== undefined) window.clearTimeout(existing)
    timers.current.set(key, window.setTimeout(() => flushKey(key), debounceMs))
  }, [debounceMs, flushKey])

  const discard = useCallback((key: string) => {
    const timer = timers.current.get(key)
    if (timer !== undefined) {
      window.clearTimeout(timer)
      timers.current.delete(key)
    }
    pending.current.delete(key)
    setDrafts(current => {
      if (current[key] === undefined) return current
      const next = { ...current }
      delete next[key]
      return next
    })
    storage.clear(key)
  }, [storage])

  const read = useCallback((key: string) => storage.read(key), [storage])

  const restore = useCallback((key: string, content: string) => {
    setDrafts(current => ({ ...current, [key]: content }))
  }, [])

  // Flush pending drafts on page hide and on unmount.
  useEffect(() => {
    const onHide = () => flush()
    window.addEventListener('pagehide', onHide)
    return () => {
      window.removeEventListener('pagehide', onHide)
      flush()
    }
  }, [flush])

  // Timer cleanup on unmount.
  useEffect(() => () => {
    for (const timer of timers.current.values()) window.clearTimeout(timer)
    timers.current.clear()
  }, [])

  return { drafts, update, discard, flush, read, restore }
}

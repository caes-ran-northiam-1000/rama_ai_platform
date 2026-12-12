/**
 * useComposerContext — manages per-conversation context settings
 * (scope / depth / selected collections) with localStorage persistence.
 *
 * Settings are remembered per thread, and the most recent choice seeds
 * new chats, so the controls no longer silently reset on conversation switch.
 */
import { useCallback, useEffect, useState } from 'react'
import {
  CTX_STORAGE_KEY,
  CTX_MAX_THREADS,
  DEPTH_LEVELS,
  SCOPE_MODES,
  DEFAULT_CTX,
  type ComposerContext,
  type Depth,
  type ScopeMode,
} from './constants'

function readCtxStore(): Record<string, ComposerContext> {
  try {
    return JSON.parse(localStorage.getItem(CTX_STORAGE_KEY) ?? '{}') as Record<string, ComposerContext>
  } catch {
    return {}
  }
}

function loadCtx(key: string): ComposerContext {
  const store = readCtxStore()
  const found = store[key] ?? store.last
  if (!found) return DEFAULT_CTX

  return {
    depth: DEPTH_LEVELS.includes(found.depth as Depth) ? found.depth as Depth : 'auto',
    scopeMode: SCOPE_MODES.includes(found.scopeMode as ScopeMode) ? found.scopeMode as ScopeMode : 'all',
    selected: Array.isArray(found.selected)
      ? found.selected.filter((id): id is string => typeof id === 'string')
      : [],
  }
}

function saveCtx(key: string, ctx: ComposerContext) {
  try {
    const store = readCtxStore()
    store[key] = ctx
    store.last = ctx
    const keys = Object.keys(store).filter(k => k !== 'last')
    // Evict oldest entries beyond the limit
    for (const old of keys.slice(0, Math.max(0, keys.length - CTX_MAX_THREADS))) {
      delete store[old]
    }
    localStorage.setItem(CTX_STORAGE_KEY, JSON.stringify(store))
  } catch {
    // Storage unavailable — settings just won't persist
  }
}

export function setDefaultComposerContext(ctx: ComposerContext): void {
  try {
    const store = readCtxStore()
    store.last = ctx
    localStorage.setItem(CTX_STORAGE_KEY, JSON.stringify(store))
  } catch {
    // Storage unavailable — new chats retain their built-in defaults.
  }
}

interface UseComposerContextReturn {
  ctx: ComposerContext
  updateCtx: (patch: Partial<ComposerContext>) => void
  /** Reload context for a new thread key. */
  reload: (key: string) => void
}

export function useComposerContext(threadKey: string): UseComposerContextReturn {
  const [ctx, setCtx] = useState<ComposerContext>(() => loadCtx(threadKey))

  // Reload when the thread key changes
  useEffect(() => {
    setCtx(loadCtx(threadKey))
  }, [threadKey])

  const updateCtx = useCallback((patch: Partial<ComposerContext>) => {
    setCtx(prev => {
      const next = { ...prev, ...patch }
      saveCtx(threadKey, next)
      return next
    })
  }, [threadKey])

  const reload = useCallback((key: string) => {
    setCtx(loadCtx(key))
  }, [])

  return { ctx, updateCtx, reload }
}

// @vitest-environment jsdom
// jsdom in this project exposes no localStorage — install a minimal shim
// before the hook module evaluation touches it.
class MemStorage {
  private m = new Map<string, string>()
  get length() { return this.m.size }
  key(i: number) { return [...this.m.keys()][i] ?? null }
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null }
  setItem(k: string, v: string) { this.m.set(k, String(v)) }
  removeItem(k: string) { this.m.delete(k) }
  clear() { this.m.clear() }
}
const mem = new MemStorage()
Object.defineProperty(globalThis, 'localStorage', { value: mem, configurable: true })
Object.defineProperty(window, 'localStorage', { value: mem, configurable: true })

import { describe, it, expect, beforeEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { useComposerContext } from './useComposerContext'
import { CTX_STORAGE_KEY, DEFAULT_CTX } from './constants'

beforeEach(() => {
  localStorage.clear()
})

describe('useComposerContext', () => {
  it('returns default context for new thread', () => {
    const { result } = renderHook(() => useComposerContext('new-thread'))
    expect(result.current.ctx).toEqual(DEFAULT_CTX)
  })

  it('persists context updates to localStorage', () => {
    const { result } = renderHook(() => useComposerContext('thread-1'))
    act(() => {
      result.current.updateCtx({ depth: 'detailed', scopeMode: 'selected', selected: ['col-1'] })
    })
    const stored = JSON.parse(localStorage.getItem(CTX_STORAGE_KEY) ?? '{}')
    expect(stored['thread-1']).toEqual({ depth: 'detailed', scopeMode: 'selected', selected: ['col-1'] })
    expect(stored.last).toEqual({ depth: 'detailed', scopeMode: 'selected', selected: ['col-1'] })
  })

  it('loads saved context for existing thread', () => {
    localStorage.setItem(CTX_STORAGE_KEY, JSON.stringify({
      'thread-2': { depth: 'brief', scopeMode: 'none', selected: [] },
    }))
    const { result } = renderHook(() => useComposerContext('thread-2'))
    expect(result.current.ctx).toEqual({ depth: 'brief', scopeMode: 'none', selected: [] })
  })

  it('falls back to last context for new threads', () => {
    localStorage.setItem(CTX_STORAGE_KEY, JSON.stringify({
      'old-thread': { depth: 'comprehensive', scopeMode: 'all', selected: [] },
      last: { depth: 'comprehensive', scopeMode: 'all', selected: [] },
    }))
    const { result } = renderHook(() => useComposerContext('brand-new'))
    expect(result.current.ctx.depth).toBe('comprehensive')
  })

  it('reloads context when thread key changes', () => {
    const { result, rerender } = renderHook(
      ({ key }) => useComposerContext(key),
      { initialProps: { key: 'thread-a' } },
    )
    act(() => {
      result.current.updateCtx({ depth: 'brief' })
    })
    expect(result.current.ctx.depth).toBe('brief')

    // Save different context for thread-b
    localStorage.setItem(CTX_STORAGE_KEY, JSON.stringify({
      'thread-b': { depth: 'detailed', scopeMode: 'none', selected: [] },
    }))

    rerender({ key: 'thread-b' })
    expect(result.current.ctx.depth).toBe('detailed')
  })

  it('handles corrupted localStorage gracefully', () => {
    localStorage.setItem(CTX_STORAGE_KEY, 'not valid json')
    const { result } = renderHook(() => useComposerContext('thread-x'))
    expect(result.current.ctx).toEqual(DEFAULT_CTX)
  })

  it('evicts old entries beyond max threads', () => {
    // Pre-fill with 50 threads
    const store: Record<string, unknown> = { last: DEFAULT_CTX }
    for (let i = 0; i < 50; i++) {
      store[`thread-${i}`] = DEFAULT_CTX
    }
    localStorage.setItem(CTX_STORAGE_KEY, JSON.stringify(store))

    const { result } = renderHook(() => useComposerContext('thread-51'))
    act(() => {
      result.current.updateCtx({ depth: 'brief' })
    })

    const stored = JSON.parse(localStorage.getItem(CTX_STORAGE_KEY) ?? '{}')
    const keys = Object.keys(stored).filter(k => k !== 'last')
    expect(keys.length).toBeLessThanOrEqual(50)
  })
})

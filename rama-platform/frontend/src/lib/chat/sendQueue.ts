/**
 * sendQueue.ts — module-level store (no provider needed) for messages typed
 * while a response is streaming. The Composer only enqueues; the flusher
 * (useSendQueueFlusher, mounted in ChatView) sends them one by one once the
 * stream ends. Items are scoped to the thread they were typed in.
 */
import { useSyncExternalStore } from 'react'
import type { ChatRequestOptions } from '../api/ramaAdapter'

export interface QueuedMessage {
  id: string
  threadKey: string            // activeThreadId ?? 'new'
  text: string
  projectId?: string
  options: ChatRequestOptions
  queuedAt: number
}
interface QueueState { items: QueuedMessage[]; paused: boolean }

export const MAX_QUEUED = 5

let state: QueueState = { items: [], paused: false }
const subs = new Set<() => void>()
const set = (next: Partial<QueueState>) => {
  const merged = { ...state, ...next }
  if (!merged.items.length) merged.paused = false // an empty queue is never "paused"
  state = merged
  subs.forEach(fn => fn())
}
const uid = () =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `q${Date.now()}${Math.random()}`

export const sendQueue = {
  get: () => state,
  subscribe(fn: () => void) { subs.add(fn); return () => { subs.delete(fn) } },
  /** Returns false when the queue is full. */
  enqueue(item: Omit<QueuedMessage, 'id' | 'queuedAt'>): boolean {
    if (state.items.length >= MAX_QUEUED) return false
    set({ items: [...state.items, { ...item, id: uid(), queuedAt: Date.now() }] })
    return true
  },
  /** Put a message back at the front (used when a send fails, so order is kept). */
  requeueFront(item: QueuedMessage) { set({ items: [item, ...state.items] }) },
  remove(id: string) { set({ items: state.items.filter(i => i.id !== id) }) },
  take(id: string): QueuedMessage | undefined {
    const found = state.items.find(i => i.id === id)
    if (found) set({ items: state.items.filter(i => i.id !== id) })
    return found
  },
  /** Move an item to the front so the flusher sends it next. */
  promote(id: string) {
    const found = state.items.find(i => i.id === id)
    if (found) set({ items: [found, ...state.items.filter(i => i.id !== id)] })
  },
  next(threadKey: string) { return state.items.find(i => i.threadKey === threadKey) },
  clear(threadKey?: string) {
    set({ items: threadKey ? state.items.filter(i => i.threadKey !== threadKey) : [] })
  },
  pause() { if (state.items.length && !state.paused) set({ paused: true }) },
  resume() { if (state.paused) set({ paused: false }) },
}

export function useSendQueue(threadKey: string) {
  const snap = useSyncExternalStore(sendQueue.subscribe, sendQueue.get, sendQueue.get)
  return { items: snap.items.filter(i => i.threadKey === threadKey), paused: snap.paused }
}

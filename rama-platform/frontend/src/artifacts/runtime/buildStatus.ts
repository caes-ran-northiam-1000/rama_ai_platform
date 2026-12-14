import { useSyncExternalStore } from 'react'

let stale = false
const listeners = new Set<() => void>()
const notify = () => listeners.forEach(listener => listener())
const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
const getSnapshot = () => stale

/** Mark the current page as serving an older build after a chunk preload fails. */
export function markStale(): void {
  if (stale) return
  stale = true
  notify()
}
export function clearStale(): void {
  if (!stale) return
  stale = false
  notify()
}
export function useStaleBuild(): boolean {
  return useSyncExternalStore(subscribe, getSnapshot, () => false)
}

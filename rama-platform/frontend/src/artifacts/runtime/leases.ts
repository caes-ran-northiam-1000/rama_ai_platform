import { useCallback, useSyncExternalStore } from 'react'

type ResourceKind = 'webgl' | 'worker'
type Entry = {
  id: string
  kind: ResourceKind
  lastUsed: number
  evicted: boolean
  destroyers: Set<() => void>
  listeners: Set<() => void>
}
const CAPACITY: Record<ResourceKind, number> = { webgl: 2, worker: 2 }
const entries = new Map<string, Entry>()
const subscribers = new Map<string, Set<() => void>>()
let clock = 0

function notify(entry: Entry) {
  for (const listener of subscribers.get(entry.id) ?? []) listener()
}
function destroy(entry: Entry) {
  if (entry.evicted) return
  entry.evicted = true
  for (const fn of [...entry.destroyers]) {
    try { fn() } catch { /* teardown must not block other leases */ }
  }
  notify(entry)
}
function acquire(id: string, kind: ResourceKind): Entry {
  let entry = entries.get(id)
  if (!entry) {
    entry = { id, kind, lastUsed: ++clock, evicted: true, destroyers: new Set() }
    entries.set(id, entry)
  }
  entry.lastUsed = ++clock
  if (!entry.evicted) return entry
  const active = [...entries.values()].filter(item => item.kind === kind && !item.evicted && item.id !== id)
  if (active.length >= CAPACITY[kind]) {
    const victim = active.sort((a, b) => a.lastUsed - b.lastUsed)[0]
    if (victim) destroy(victim)
  }
  entry.evicted = false
  notify(entry)
  return entry
}
function register(id: string, callback: () => void) {
  const entry = entries.get(id)
  if (!entry) return () => undefined
  entry.destroyers.add(callback)
  return () => entry.destroyers.delete(callback)
}
function release(id: string) {
  const entry = entries.get(id)
  if (!entry) return
  destroy(entry)
  entries.delete(id)
}

export function useResourceLease(id: string, kind: ResourceKind) {
  const leaseId = `${kind}:${id}`
  const subscribe = useCallback((listener: () => void) => {
    let set = subscribers.get(leaseId)
    if (!set) { set = new Set(); subscribers.set(leaseId, set) }
    set.add(listener)
    return () => {
      set?.delete(listener)
      if (set?.size === 0) subscribers.delete(leaseId)
    }
  }, [leaseId])
  const getSnapshot = useCallback(() => entries.get(leaseId)?.evicted ?? false, [leaseId])
  const evicted = useSyncExternalStore(subscribe, getSnapshot, () => false)
  const rejoin = useCallback(() => { acquire(leaseId, kind) }, [leaseId, kind])
  const registerDestroy = useCallback((callback: () => void) => register(leaseId, callback), [leaseId])
  const registerTeardown = registerDestroy
  // Acquire only after subscription is established; this also handles StrictMode
  // mount/unmount replay without leaving phantom active leases.
  ReactUseEffect(() => { acquire(leaseId, kind); return () => release(leaseId) }, [leaseId, kind])
  return { evicted, rejoin, registerDestroy, registerTeardown }
}
import { useEffect as ReactUseEffect } from 'react'

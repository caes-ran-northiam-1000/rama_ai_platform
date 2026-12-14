import { useCallback, useEffect, useMemo, useState } from 'react'

type ResourceKind = 'webgl' | 'worker'
type Entry = {
  id: string
  kind: ResourceKind
  lastUsed: number
  evicted: boolean
  destroyers: Set<() => void>
}
const CAPACITY: Record<ResourceKind, number> = { webgl: 2, worker: 2 }
const entries = new Map<string, Entry>()
let clock = 0

function destroy(entry: Entry) {
  if (entry.evicted) return
  entry.evicted = true
  for (const fn of [...entry.destroyers]) {
    try { fn() } catch { /* teardown must not block other leases */ }
  }
}
function acquire(id: string, kind: ResourceKind): boolean {
  let entry = entries.get(id)
  if (!entry) {
    entry = { id, kind, lastUsed: ++clock, evicted: false, destroyers: new Set() }
    entries.set(id, entry)
  }
  entry.lastUsed = ++clock
  if (!entry.evicted) return true
  const active = [...entries.values()].filter(item => item.kind === kind && !item.evicted)
  if (active.length >= CAPACITY[kind]) {
    const victim = active.sort((a, b) => a.lastUsed - b.lastUsed)[0]
    if (victim) destroy(victim)
  }
  entry.evicted = false
  return true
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
  const [evicted, setEvicted] = useState(false)
  const leaseId = `${kind}:${id}`
  useEffect(() => {
    acquire(leaseId, kind)
    setEvicted(false)
    return () => release(leaseId)
  }, [leaseId, kind])
  const rejoin = useCallback(() => {
    acquire(leaseId, kind)
    setEvicted(false)
  }, [leaseId, kind])
  const registerDestroy = useCallback((callback: () => void) => register(leaseId, callback), [leaseId])
  const registerTeardown = registerDestroy
  return useMemo(() => ({ evicted, rejoin, registerDestroy, registerTeardown }), [evicted, rejoin, registerDestroy])
}

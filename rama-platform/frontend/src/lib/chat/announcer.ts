/** announcer.ts — tiny pub/sub feeding the polite/assertive live regions. */
type Priority = 'polite' | 'assertive'
type Listener = (message: string, priority: Priority) => void
const listeners = new Set<Listener>()

export function announce(message: string, priority: Priority = 'polite') {
  listeners.forEach(fn => fn(message, priority))
}

export function subscribeAnnouncer(fn: Listener) {
  listeners.add(fn)
  return () => { listeners.delete(fn) }
}

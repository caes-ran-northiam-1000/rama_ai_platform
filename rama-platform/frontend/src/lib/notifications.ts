import { useSyncExternalStore } from 'react'
import { api } from './api/client'

export interface AppNotification {
  id: string
  kind: string
  title: string
  body?: string
  link?: string | null
  read: boolean
  created_at?: string
}

interface State { items: AppNotification[]; unread: number; loaded: boolean }

let state: State = { items: [], unread: 0, loaded: false }
const listeners = new Set<() => void>()
let timer: number | null = null
let localSeq = 0

const emit = () => listeners.forEach(fn => fn())
const set = (patch: Partial<State>) => { state = { ...state, ...patch }; emit() }

function normalize(raw: Record<string, unknown>): AppNotification {
  return {
    id: String(raw.id ?? raw.notification_id ?? `n-${Date.now()}-${++localSeq}`),
    kind: String(raw.kind ?? 'info'),
    title: String(raw.title ?? 'Notification'),
    body: raw.body ? String(raw.body) : undefined,
    link: raw.link ? String(raw.link) : null,
    read: raw.read_at != null || raw.read === true,
    created_at: raw.created_at ? String(raw.created_at) : undefined,
  }
}

export async function refreshNotifications(): Promise<void> {
  try {
    const res = await api.sydney.notifications({ limit: 50 }) as Record<string, unknown>
    const list = Array.isArray(res.notifications) ? res.notifications as Record<string, unknown>[] : []
    set({
      items: list.map(normalize).sort((x, y) => String(y.created_at ?? '').localeCompare(String(x.created_at ?? ''))),
      unread: typeof res.unread_count === 'number' ? res.unread_count : list.filter(n => !n.read).length,
      loaded: true,
    })
  } catch {
    // flag off / offline — keep prior state, mark loaded so UI stops spinning
    set({ loaded: true })
  }
}

export function startNotificationPolling(intervalMs = 30000): () => void {
  void refreshNotifications()
  timer = window.setInterval(() => { if (!document.hidden) void refreshNotifications() }, intervalMs)
  const onVisible = () => { if (!document.hidden) void refreshNotifications() }
  document.addEventListener('visibilitychange', onVisible)
  return () => {
    if (timer != null) window.clearInterval(timer)
    document.removeEventListener('visibilitychange', onVisible)
  }
}

export async function markNotificationRead(id: string): Promise<void> {
  set({ items: state.items.map(n => n.id === id ? { ...n, read: true } : n), unread: Math.max(0, state.unread - 1) })
  try { await api.sydney.markRead(id) } catch { /* best-effort */ }
}

export async function markAllNotificationsRead(): Promise<void> {
  set({ items: state.items.map(n => ({ ...n, read: true })), unread: 0 })
  try { await api.sydney.markAllRead() } catch { /* best-effort */ }
}

/** Client-side notification for events the backend doesn't emit (stream done,
 *  artifact ready). Persisted locally so it survives reloads in-session. */
export function pushLocalNotification(kind: string, title: string, body?: string, link?: string): void {
  const item: AppNotification = {
    id: `local-${Date.now()}-${++localSeq}`, kind, title, body,
    link: link ?? null, read: false, created_at: new Date().toISOString(),
  }
  set({ items: [item, ...state.items].slice(0, 50), unread: state.unread + 1 })
  try {
    const raw = JSON.parse(localStorage.getItem('rama.notifications.local') ?? '[]') as AppNotification[]
    raw.unshift(item)
    localStorage.setItem('rama.notifications.local', JSON.stringify(raw.slice(0, 50)))
  } catch { /* storage unavailable */ }
}

export function hydrateLocalNotifications(): void {
  try {
    const raw = JSON.parse(localStorage.getItem('rama.notifications.local') ?? '[]') as AppNotification[]
    if (raw.length && !state.items.some(n => n.id.startsWith('local-'))) {
      set({ items: [...raw.filter(n => !state.items.some(m => m.id === n.id)), ...state.items].slice(0, 50) })
    }
  } catch { /* ignore */ }
}

export function useNotifications(): State & {
  refresh: () => Promise<void>
  markRead: (id: string) => Promise<void>
  markAllRead: () => Promise<void>
} {
  const snap = useSyncExternalStore(
    fn => { listeners.add(fn); return () => listeners.delete(fn) },
    () => state)
  return { ...snap, refresh: refreshNotifications, markRead: markNotificationRead, markAllRead: markAllNotificationsRead }
}

import { useEffect, useRef, useState } from 'react'
import { useAppActions } from '../../lib/store/AppStore'
import Icon from './Icon'
import { useNotifications, startNotificationPolling, hydrateLocalNotifications, type AppNotification } from '../../lib/notifications'

function timeLabel(iso?: string): string {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const diff = Date.now() - t
  if (diff < 60_000) return 'just now'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}m ago`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}h ago`
  return new Date(iso).toLocaleDateString()
}

export default function NotificationBell() {
  const a = useAppActions()
  const n = useNotifications()
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)

  useEffect(() => startNotificationPolling(), [])
  useEffect(() => { hydrateLocalNotifications() }, [])

  useEffect(() => {
    if (!open) return
    const onDown = (event: PointerEvent) => { if (!wrapRef.current?.contains(event.target as Node)) setOpen(false) }
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') { event.stopPropagation(); setOpen(false) } }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('pointerdown', onDown); document.removeEventListener('keydown', onKey) }
  }, [open])

  const openItem = (item: AppNotification) => {
    void n.markRead(item.id)
    setOpen(false)
    if (item.link?.startsWith('thread:')) {
      void a.openThread(item.link.slice(7)).then(() => a.setView('chat')).catch(() => a.showToast('That conversation could not be opened.'))
    } else if (item.link?.startsWith('view:')) {
      a.setView(item.link.slice(5) as Parameters<typeof a.setView>[0])
    }
  }

  return (
    <div className="menu-wrap notif-wrap" ref={wrapRef}>
      <button
        type="button"
        className={`icon-btn ${open ? 'on' : ''}`}
        aria-label={n.unread ? `Notifications, ${n.unread} unread` : 'Notifications'}
        aria-haspopup="dialog"
        aria-expanded={open}
        title="Notifications"
        onClick={() => setOpen(o => !o)}
      >
        <Icon name="bell" size={17} />
        {n.unread > 0 && <span className="notif-badge" aria-hidden>{n.unread > 9 ? '9+' : n.unread}</span>}
      </button>
      {open && (
        <div className="notif-panel" role="dialog" aria-label="Notifications">
          <div className="notif-head">
            <strong>Notifications</strong>
            <div>
              <button type="button" className="text-button" onClick={() => void n.refresh()}>Refresh</button>
              {n.unread > 0 && <button type="button" className="text-button" onClick={() => void n.markAllRead()}>Mark all read</button>}
            </div>
          </div>
          <div className="notif-list">
            {n.items.length === 0 && (
              <p className="muted" style={{ padding: '18px 14px', fontSize: 13 }}>
                {n.loaded ? 'No notifications yet. Responses, missions and artifacts will show up here.' : 'Loading…'}
              </p>
            )}
            {n.items.map(item => (
              <button
                key={item.id}
                type="button"
                className={`notif-item ${item.read ? '' : 'unread'}`}
                onClick={() => openItem(item)}
              >
                <span className="notif-dot" aria-hidden />
                <span className="notif-body">
                  <strong>{item.title}</strong>
                  {item.body && <span>{item.body}</span>}
                  <small>{item.kind} · {timeLabel(item.created_at)}</small>
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

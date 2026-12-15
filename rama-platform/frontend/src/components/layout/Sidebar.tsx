import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import type { ChatThread, View } from '../../types'
import ConvPalette from '../common/ConvPalette'
import RamaBreatherQuote from './RamaBreatherQuote'
import Icon from '../common/Icon'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import { isSurfaceVisible, navGroupsFor, surfaceForView } from '../../lib/navigation/routes'
import { ALT_KEY, SHIFT_KEY } from '../common/ShortcutsDialog'

const MIN_W = 200
const MAX_W = 520
const RECENT_HEIGHT_KEY = 'rama.sidebar.recentHeight'
const MIN_RECENT_HEIGHT = 150
const MAX_RECENT_HEIGHT = 720
const isMobile = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 900px)').matches
const clampW = (w: number) => Math.min(MAX_W, Math.max(MIN_W, w))
const clampRecentHeight = (h: number) => Math.min(MAX_RECENT_HEIGHT, Math.max(MIN_RECENT_HEIGHT, h))

/** Collapsed sidebars must be removed from the tab order, not just hidden. */
const inertProps = (collapsed: boolean) => (collapsed ? ({ inert: '' } as Record<string, string>) : {})

function AccountMenu() {
  const a = useAppActions()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId, dark: s.dark, projects: s.projects, sidebarOpen: s.sidebarOpen, sidebarWidth: s.sidebarWidth, threads: s.threads, user: s.user, view: s.view }))
  
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const btnRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setOpen(false); btnRef.current?.focus() }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const items = Array.from(wrapRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])
        if (!items.length) return
        event.preventDefault()
        const at = items.indexOf(document.activeElement as HTMLButtonElement)
        const next = event.key === 'ArrowDown' ? (at + 1) % items.length : (at - 1 + items.length) % items.length
        items[next].focus()
      }
    }
    document.addEventListener('keydown', onKey)
    // Move focus into the menu so arrow keys work immediately.
    wrapRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()
    // Radix owns outside-pointer dismissal. The menu content is portalled
    // outside wrapRef, so a custom pointerdown listener here would unmount
    // the item before its onSelect handler could navigate.
    return () => { document.removeEventListener('keydown', onKey) }
  }, [open])

  const user = st.user
  const name = String(user?.first_name || user?.username || 'Account')
  const sub = String(user?.email || (user?.username && user.username !== name ? user.username : '') || 'Signed in')
  const initial = (name[0] ?? '?').toUpperCase()

  const pick = (fn: () => void) => { setOpen(false); fn() }

  return (
    <div className="menu-wrap" ref={wrapRef} style={{ width: '100%' }}>
      <DropdownMenu.Root open={open} onOpenChange={setOpen}>
        <DropdownMenu.Trigger asChild>
          <button type="button" className="account-btn">
            <span className="account-avatar" aria-hidden>{initial}</span>
            <span className="account-meta"><strong>{name}</strong><small>{sub}</small></span>
            <Icon name="chevron-down" size={14} />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="menu-pop up" side="top" align="start" sideOffset={6} aria-label="Account" style={{ width: '100%' }}>
            <DropdownMenu.Item onSelect={() => pick(() => { a.setView('account'); if (isMobile()) a.setSidebar(false) })}>
              <Icon name="user" size={16} /> Account and access
            </DropdownMenu.Item>
            {isSurfaceVisible(surfaceForView('admin'), st.user) && <DropdownMenu.Item onSelect={() => pick(() => { a.setView('admin'); if (isMobile()) a.setSidebar(false) })}>
              <Icon name="admin" size={16} /> Users, trust &amp; admin
            </DropdownMenu.Item>}
            <DropdownMenu.Separator className="menu-sep" />
            <DropdownMenu.Item onSelect={() => window.dispatchEvent(new CustomEvent('rama:show-shortcuts'))}>
              <Icon name="keyboard" size={16} /> Keyboard shortcuts
            </DropdownMenu.Item>
            <DropdownMenu.Item onSelect={() => a.toggleDark()}>
              <Icon name={st.dark ? 'sun' : 'moon'} size={16} /> {st.dark ? 'Light mode' : 'Dark mode'}
            </DropdownMenu.Item>
            <DropdownMenu.Separator className="menu-sep" />
            <DropdownMenu.Item className="danger" onSelect={() => void a.logout()}>
              <Icon name="logout" size={16} /> Sign out
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </div>
  )
}

export default function Sidebar() {
  const a = useAppActions()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId, dark: s.dark, projects: s.projects, sidebarOpen: s.sidebarOpen, sidebarWidth: s.sidebarWidth, threads: s.threads, user: s.user, view: s.view }))
  
  const [q, setQ] = useState('')
  const [chatsOnly, setChatsOnly] = useState(false)
  const [recentExpanded, setRecentExpanded] = useState(false)
  const [recentHeight, setRecentHeight] = useState(() => {
    try {
      const saved = Number(window.localStorage.getItem(RECENT_HEIGHT_KEY))
      return Number.isFinite(saved) && saved > 0 ? clampRecentHeight(saved) : 320
    } catch { return 320 }
  })
  const [paletteFor, setPaletteFor] = useState<ChatThread | null>(null)
  const [brandIntroKey, setBrandIntroKey] = useState<number | null>(null)
  const recentDrag = useRef<{ y: number; height: number } | null>(null)
  const brandIntroSequence = useRef(0)
  const needle = q.trim().toLowerCase()
  const collapsed = !st.sidebarOpen
  const groups = useMemo(() => navGroupsFor(st.user), [st.user])

  const all = useMemo(() => {
    // Copy first: sorting st.threads in place would mutate store state.
    const rows = [...(chatsOnly ? st.threads : st.threads.filter(t => !t.archived))]
    const filtered = needle ? rows.filter(t => `${t.title} ${t.preview}`.toLowerCase().includes(needle)) : rows
    return filtered.sort((x, y) => Number(y.pinned) - Number(x.pinned) || y.updatedAt.localeCompare(x.updatedAt))
  }, [st.threads, needle, chatsOnly])
  const pinned = all.filter(t => t.pinned)
  const recent = all.filter(t => !t.pinned && !t.archived)
  const archived = chatsOnly ? all.filter(t => t.archived) : []

  const closeOnMobile = () => { if (isMobile()) a.setSidebar(false) }
  const go = (view: View) => { a.setView(view); closeOnMobile() }
  const playBrandIntro = () => {
    setBrandIntroKey(++brandIntroSequence.current)
    go('home')
  }
  const stopBrandIntro = () => {
    setBrandIntroKey(null)
  }
  useEffect(() => {
    if (brandIntroKey === null) return
    const onPointerDown = (event: PointerEvent) => {
      if (!(event.target instanceof Element) || (!event.target.closest('.brand-home') && !event.target.closest('.rama-brand-intro-close'))) stopBrandIntro()
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') stopBrandIntro()
    }
    document.addEventListener('pointerdown', onPointerDown, true)
    document.addEventListener('keydown', onKeyDown, true)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true)
      document.removeEventListener('keydown', onKeyDown, true)
    }
  }, [brandIntroKey])
  const onRecentResizeStart = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    recentDrag.current = { y: e.clientY, height: recentHeight }
  }
  const onRecentResizeMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!recentDrag.current) return
    setRecentHeight(clampRecentHeight(recentDrag.current.height + recentDrag.current.y - e.clientY))
  }
  const onRecentResizeEnd = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!recentDrag.current) return
    recentDrag.current = null
    try { window.localStorage.setItem(RECENT_HEIGHT_KEY, String(recentHeight)) } catch { /* Storage may be unavailable. */ }
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
  }
  const onRecentResizeKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown' && e.key !== 'Home' && e.key !== 'End') return
    e.preventDefault()
    const next = e.key === 'Home' ? MIN_RECENT_HEIGHT : e.key === 'End' ? MAX_RECENT_HEIGHT : clampRecentHeight(recentHeight + (e.key === 'ArrowUp' ? 24 : -24))
    setRecentHeight(next)
    try { window.localStorage.setItem(RECENT_HEIGHT_KEY, String(next)) } catch { /* Storage may be unavailable. */ }
  }

  // ---- resizing (pointer drag + keyboard) ----
  const drag = useRef<{ x: number; w: number } | null>(null)
  const onResizeStart = (e: React.PointerEvent) => {
    e.preventDefault()
    drag.current = { x: e.clientX, w: st.sidebarWidth }
    const move = (ev: PointerEvent) => {
      if (!drag.current) return
      a.setPref('sidebarWidth', clampW(drag.current.w + ev.clientX - drag.current.x))
    }
    const up = () => { drag.current = null; window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up)
  }
  const onResizeKey = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 48 : 16
    if (e.key === 'ArrowLeft') { e.preventDefault(); a.setPref('sidebarWidth', clampW(st.sidebarWidth - step)) }
    else if (e.key === 'ArrowRight') { e.preventDefault(); a.setPref('sidebarWidth', clampW(st.sidebarWidth + step)) }
    else if (e.key === 'Home') { e.preventDefault(); a.setPref('sidebarWidth', MIN_W) }
    else if (e.key === 'End') { e.preventDefault(); a.setPref('sidebarWidth', MAX_W) }
  }
  const resizer = (
    <div
      className="sidebar-resizer"
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize sidebar"
      aria-valuemin={MIN_W}
      aria-valuemax={MAX_W}
      aria-valuenow={st.sidebarWidth}
      tabIndex={0}
      onPointerDown={onResizeStart}
      onKeyDown={onResizeKey}
    />
  )

  const chatRow = (t: (typeof all)[number]) => {
    const current = st.activeThreadId === t.id && st.view === 'chat'
    return (
      <div key={t.id} className="chat-row">
        <button
          className={`chat-item ${current ? 'active' : ''}`}
          onClick={() => { void a.openThread(t.id); closeOnMobile() }}
          aria-current={current ? 'page' : undefined}
        >
          <span className="chat-title">
            {t.pinned && <Icon name="pin" size={12} style={{ display: 'inline', marginRight: 6, verticalAlign: '-1px' }} title="Pinned" />}
            {t.title}
          </span>
          <span className="chat-preview">{t.archived ? 'Archived · ' : ''}{t.preview || 'No messages yet'}</span>
        </button>
        <button
          className="icon-btn chat-menu-btn"
          aria-label={`Options for ${t.title}`}
          title="Conversation options"
          onClick={() => setPaletteFor(t)}
        >
          <Icon name="more" />
        </button>
      </div>
    )
  }

  const sidebarStyle = { '--sidebar-w': `${st.sidebarWidth}px`, '--recent-pane-height': `${recentHeight}px` } as React.CSSProperties

  // ---------- "all conversations" view ----------
  if (chatsOnly) {
    return (
      <aside className={`sidebar ${collapsed ? 'collapsed' : ''}`} aria-label="Conversations" style={sidebarStyle} {...inertProps(collapsed)}>
        {resizer}
        <div className="sidebar-inner">
          <div className="sidebar-head">
            <button className="icon-btn" onClick={() => setChatsOnly(false)} aria-label="Back to workspace" title="Back">
              <Icon name="arrow-left" />
            </button>
            <span className="sidebar-label chats-only-title">Conversations</span>
          </div>
          <label className="search sidebar-search">
            <span className="search-icon" aria-hidden><Icon name="search" size={15} /></span>
            <input className="search-input" type="search" placeholder="Find a conversation" value={q} onChange={e => setQ(e.target.value)} aria-label="Search conversations" />
            {q && <button type="button" className="search-clear" onClick={() => setQ('')} aria-label="Clear search"><Icon name="close" size={13} /></button>}
          </label>
          <div className="chat-list chats-only-list edge-fade">
            {pinned.length > 0 && <div className="sidebar-label list-label">Pinned</div>}
            {pinned.map(chatRow)}
            {recent.length > 0 && <div className="sidebar-label list-label">Recent</div>}
            {recent.map(chatRow)}
            {archived.length > 0 && <div className="sidebar-label list-label">Archived</div>}
            {archived.map(chatRow)}
            {!all.length && <div className="sidebar-empty">{needle ? 'No conversations match your search.' : 'No conversations yet.'}</div>}
          </div>
        </div>
        {paletteFor && <ConvPalette thread={paletteFor} onClose={() => setPaletteFor(null)} />}
      </aside>
    )
  }

  // ---------- primary navigation ----------
  return (
    <>
    <aside className={`sidebar ${collapsed ? 'collapsed' : ''} ${recentExpanded ? 'recent-open' : ''}`} aria-label="Primary navigation" style={sidebarStyle} {...inertProps(collapsed)}>
      {resizer}
      <div className="sidebar-inner">
        <div className="sidebar-head">
          <button className="brand brand-home" onClick={playBrandIntro} aria-label="Play Rama animation and go home">
            <img className="brand-mark" src="/rama_logo.svg" alt="" />
            <span className="brand-caption">Rama by Ran.</span>
          </button>
        </div>

        <button
          className="sidebar-new"
          onClick={() => { void a.newThread() }}
          title={`New chat (${ALT_KEY}+${SHIFT_KEY}+N)`}
        >
          <Icon name="plus" size={16} /> New chat
        </button>

        <nav className="nav" aria-label="Workspace">
          {groups.map(group => (
            <div className="nav-group" key={group.id} role="group" aria-label={group.label || 'Home'}>
              {group.label && <div className="nav-group-label" aria-hidden>{group.label}</div>}
              {group.items.map(item => (
                <button
                  key={item.view}
                  className={`nav-item ${st.view === item.view ? 'active' : ''}`}
                  aria-current={st.view === item.view ? 'page' : undefined}
                  title={item.hint}
                  onClick={() => go(item.view)}
                >
                  <span className="nav-icon" aria-hidden><Icon name={item.icon} size={17} /></span>
                  <span>{item.title}</span>
                  {item.view === 'projects' && st.projects.length > 0 && <span className="nav-count">{st.projects.length}</span>}
                </button>
              ))}
            </div>
          ))}
        </nav>

        <section className={`sidebar-recent ${recentExpanded ? 'expanded' : 'retracted'}`} aria-label="Recent conversations">
          {recentExpanded && <div
            className="sidebar-recent-resizer"
            role="separator"
            aria-orientation="horizontal"
            aria-label="Resize conversations drawer"
            aria-valuemin={MIN_RECENT_HEIGHT}
            aria-valuemax={MAX_RECENT_HEIGHT}
            aria-valuenow={recentHeight}
            tabIndex={0}
            onPointerDown={onRecentResizeStart}
            onPointerMove={onRecentResizeMove}
            onPointerUp={onRecentResizeEnd}
            onPointerCancel={onRecentResizeEnd}
            onKeyDown={onRecentResizeKey}
          />}
          <button type="button" className="sidebar-recent-toggle" onClick={() => setRecentExpanded(value => !value)}
            aria-expanded={recentExpanded} aria-controls="sidebar-recent-list">
            <span>{recentExpanded ? 'Recent conversations' : 'Conversations'}</span>
            {!recentExpanded && all.length > 0 && <small>{all.length}</small>}
            <Icon name={recentExpanded ? 'arrow-down' : 'arrow-up'} size={15} />
          </button>
          {recentExpanded && <div id="sidebar-recent-list" className="chat-list edge-fade">
            {pinned.length > 0 && <div className="sidebar-label list-label">Pinned</div>}
            {pinned.slice(0, 16).map(chatRow)}
            {recent.length > 0 && <div className="sidebar-label list-label">Recent</div>}
            {recent.slice(0, Math.max(0, 16 - pinned.length)).map(chatRow)}
            {!all.length && <div className="sidebar-empty">Your conversations will appear here.</div>}
            {all.length > 16 && (
              <button className="text-button sidebar-view-all" onClick={() => { setChatsOnly(true); setQ('') }}>
                View all {all.length} conversations
              </button>
            )}
          </div>}
        </section>

        <div className="sidebar-bottom">
          <div className="sidebar-bottom-actions">
            <button
              className={`nav-item settings-link ${st.view === 'settings' ? 'active' : ''}`}
              onClick={() => go('settings')}
              aria-current={st.view === 'settings' ? 'page' : undefined}
            >
              <span className="nav-icon" aria-hidden><Icon name="settings" size={17} /></span>
              <span>Settings</span>
            </button>
          </div>
          <AccountMenu />
        </div>
      </div>
      {paletteFor && <ConvPalette thread={paletteFor} onClose={() => setPaletteFor(null)} />}
    </aside>
    {brandIntroKey !== null && createPortal((
        <div
          key={brandIntroKey}
          className="rama-brand-intro"
          role="status"
          aria-label="Playing Rama animation"
        >
          <div className="rama-breather-content">
            <img className="rama-brand-intro-mark" src="/rama_animation.svg" alt="Rama eye animation" />
            <RamaBreatherQuote />
          </div>
          <button type="button" className="rama-brand-intro-close" onClick={stopBrandIntro}>Close</button>
        </div>
      ), document.body)}
    </>
  )
}

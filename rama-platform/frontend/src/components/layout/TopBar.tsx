import { useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import ConvPalette from '../common/ConvPalette'
import NotificationBell from '../common/NotificationBell'
import { ttsBus, useTtsPlaying } from '../../lib/ttsBus'
import Icon from '../common/Icon'
import { MOD_KEY } from '../common/ShortcutsDialog'
import { surfaceForView } from '../../lib/navigation/routes'
import type { View } from '../../types'

interface Crumb {
  label: string
  /** When present the crumb is a real button. */
  onClick?: () => void
  title?: string
}

/** Global read-aloud stop — appears only while narration is playing. */
function TtsStopButton() {
  const playing = useTtsPlaying()
  if (!playing) return null
  return (
    <button type="button" className="icon-btn tts-stop-btn" onClick={() => ttsBus.stop()}
            aria-label="Stop reading aloud" title="Stop reading aloud">
      <Icon name="stop" size={15} />
    </button>
  )
}

export default function TopBar() {
  const a = useAppActions()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId, dark: s.dark, rightOpen: s.rightOpen, sidebarOpen: s.sidebarOpen, threads: s.threads, view: s.view }))
  
  const thread =
    st.threads.find(t => t.id === st.activeThreadId) ??
    (st.activeThreadId
      ? { id: st.activeThreadId, title: 'New chat', pinned: false, archived: false, updatedAt: '', preview: '' }
      : undefined)
  const [paletteOpen, setPaletteOpen] = useState(false)

  const crumbs: Crumb[] =
    st.view === 'home'
      ? [{ label: 'Home' }]
      : st.view === 'chat'
        ? thread
          ? [{ label: 'Chats', onClick: () => a.setSidebar(true), title: 'Show conversations' }, { label: thread.title }]
          : [{ label: 'Chats' }]
        : [{ label: 'Home', onClick: () => a.setView('home'), title: 'Back to Home' }, { label: surfaceForView(st.view as View).title }]

  const navLabel = st.sidebarOpen ? 'Hide navigation' : 'Show navigation'

  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          className="icon-btn menu-toggle"
          onClick={() => a.setSidebar(!st.sidebarOpen)}
          aria-label={navLabel}
          aria-expanded={st.sidebarOpen}
          title={navLabel}
        >
          <Icon name={st.sidebarOpen ? 'chevron-left' : 'menu'} size={18} />
        </button>

        <nav className="breadcrumbs" aria-label="Breadcrumb">
          {crumbs.map((crumb, index) => {
            const last = index === crumbs.length - 1
            return (
              <span key={`${crumb.label}-${index}`} style={{ display: 'contents' }}>
                {index > 0 && <span className="crumb-sep" aria-hidden><Icon name="chevron-right" size={13} /></span>}
                {last ? (
                  <span className="crumb-current" aria-current="page" title={crumb.label}>{crumb.label}</span>
                ) : crumb.onClick ? (
                  <button type="button" className="crumb-link" onClick={crumb.onClick} title={crumb.title}>{crumb.label}</button>
                ) : (
                  <span className="crumb">{crumb.label}</span>
                )}
              </span>
            )
          })}
        </nav>
      </div>

      <div className="topbar-actions">
        <button
          className="icon-btn"
          onClick={() => a.setCommandOpen(true)}
          aria-label="Search and commands"
          title={`Search and commands (${MOD_KEY}+K)`}
        >
          <Icon name="search" size={17} />
        </button>
        <div className="topbar-divider" />
        <TtsStopButton />
        <NotificationBell />
        <button
          className={`icon-btn ${st.rightOpen ? 'on' : ''}`}
          onClick={() => a.setRight(!st.rightOpen)}
          aria-label="Toggle research panel"
          aria-pressed={st.rightOpen}
          title="Research panel"
        >
          <Icon name="panel" size={17} />
        </button>
        <button
          className="icon-btn"
          onClick={a.toggleDark}
          aria-label={st.dark ? 'Switch to light mode' : 'Switch to dark mode'}
          title={st.dark ? 'Switch to light mode' : 'Switch to dark mode'}
        >
          <Icon name={st.dark ? 'sun' : 'moon'} size={17} />
        </button>
        {thread && st.view === 'chat' && (
          <button
            className="icon-btn"
            onClick={() => setPaletteOpen(true)}
            aria-haspopup="dialog"
            aria-expanded={paletteOpen}
            aria-label="Conversation options"
            title="Conversation options"
          >
            <Icon name="more" size={17} />
          </button>
        )}
      </div>

      {paletteOpen && thread && <ConvPalette thread={thread} onClose={() => setPaletteOpen(false)} />}
    </header>
  )
}

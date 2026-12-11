import { useEffect, useRef, useState } from 'react'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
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
  const ttsPlaying = useTtsPlaying()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId, canvasOpen: s.prefs.canvasOpen, rightOpen: s.rightOpen, sidebarOpen: s.sidebarOpen, threads: s.threads, view: s.view }))
  
  const thread =
    st.threads.find(t => t.id === st.activeThreadId) ??
    (st.activeThreadId
      ? { id: st.activeThreadId, title: 'New chat', pinned: false, archived: false, updatedAt: '', preview: '' }
      : undefined)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [compactActions, setCompactActions] = useState(false)
  const [overflowOpen, setOverflowOpen] = useState(false)
  const topbarRef = useRef<HTMLElement>(null)

  useEffect(() => {
    const topbar = topbarRef.current
    if (!topbar) return
    const observer = new ResizeObserver(([entry]) => {
      const width = entry.contentRect.width
      setCompactActions(current => current ? width < 660 : width < 620)
    })
    observer.observe(topbar)
    return () => observer.disconnect()
  }, [])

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
    <header className="topbar" ref={topbarRef}>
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
        {!compactActions && (
          <>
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
          </>
        )}
        <NotificationBell />
        {!compactActions && (
          <>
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
              className={`icon-btn ${st.canvasOpen ? 'on' : ''}`}
              onClick={() => a.setPref('canvasOpen', !st.canvasOpen)}
              aria-label="Toggle Canvas"
              aria-pressed={st.canvasOpen}
              title="Canvas"
            >
              <Icon name="canvas" size={17} />
            </button>
          </>
        )}
        {thread && st.view === 'chat' && !compactActions && (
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
        {compactActions && (
          <DropdownMenu.Root open={overflowOpen} onOpenChange={setOverflowOpen}>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                className={`icon-btn ${overflowOpen ? 'on' : ''}`}
                aria-label="More top bar actions"
                title="More actions"
              >
                <Icon name="more" size={17} />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu-pop down end" align="end" sideOffset={6} aria-label="Top bar actions">
                <DropdownMenu.Item onSelect={() => a.setCommandOpen(true)}>
                  <Icon name="search" size={16} /> Search and commands <span className="topbar-menu-shortcut">{MOD_KEY}+K</span>
                </DropdownMenu.Item>
                {ttsPlaying && (
                  <DropdownMenu.Item onSelect={() => ttsBus.stop()}>
                    <Icon name="stop" size={16} /> Stop reading aloud
                  </DropdownMenu.Item>
                )}
                <DropdownMenu.Item onSelect={() => a.setRight(!st.rightOpen)}>
                  <Icon name="panel" size={16} /> {st.rightOpen ? 'Hide research panel' : 'Show research panel'}
                </DropdownMenu.Item>
                <DropdownMenu.Item onSelect={() => a.setPref('canvasOpen', !st.canvasOpen)}>
                  <Icon name="canvas" size={16} /> {st.canvasOpen ? 'Close Canvas' : 'Open Canvas'}
                </DropdownMenu.Item>
                {thread && st.view === 'chat' && (
                  <DropdownMenu.Item onSelect={() => setPaletteOpen(true)}>
                    <Icon name="more" size={16} /> Conversation options
                  </DropdownMenu.Item>
                )}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        )}
      </div>

      {paletteOpen && thread && <ConvPalette thread={thread} onClose={() => setPaletteOpen(false)} />}
    </header>
  )
}

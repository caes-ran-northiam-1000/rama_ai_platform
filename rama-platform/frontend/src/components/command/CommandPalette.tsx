import { useEffect, useMemo, useState } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { navGroupsFor, surfaceForView } from '../../lib/navigation/routes'
import { useFocusTrap } from '../../lib/useFocusTrap'
import Icon, { type IconName } from '../common/Icon'

interface Item {
  id: string
  label: string
  sub?: string
  group: string
  preview?: string
  keywords?: string
  icon?: IconName
  run: () => void
}

/** Section order in the list. */
const GROUP_ORDER = ['Actions', 'Chats', 'Projects', 'Go to', 'Sources', 'Messages in this chat']

/** -1 = no match; lower is better (prefix > substring > secondary text). */
function score(item: Item, needle: string): number {
  if (!needle) return 0
  const label = item.label.toLowerCase()
  if (label.startsWith(needle)) return 0
  if (label.includes(needle)) return 1
  if (`${item.sub ?? ''} ${item.keywords ?? ''}`.toLowerCase().includes(needle)) return 2
  return -1
}

export default function CommandPalette({ onClose }: { onClose: () => void }) {
  const a = useAppActions()
  const st = useAppState(s => ({ dark: s.dark, messages: s.messages, projects: s.projects, sources: s.sources, threads: s.threads, user: s.user }))
  
  const [q, setQ] = useState('')
  const [active, setActive] = useState(0)
  const ref = useFocusTrap<HTMLDivElement>({ onEscape: onClose })

  const flat = useMemo(() => {
    const needle = q.trim().toLowerCase()

    const actions: Item[] = [
      { id: 'new', label: 'New chat', group: 'Actions', icon: 'plus', preview: 'Start a fresh conversation in this workspace.', run: () => void a.newThread() },
      { id: 'theme', label: st.dark ? 'Switch to light mode' : 'Switch to dark mode', group: 'Actions', icon: st.dark ? 'sun' : 'moon', keywords: 'theme appearance color', preview: 'Toggle between light and dark appearance.', run: a.toggleDark },
      { id: 'shortcuts', label: 'Keyboard shortcuts', group: 'Actions', icon: 'keyboard', keywords: 'help keys hotkeys', preview: 'See every keyboard shortcut.', run: () => window.dispatchEvent(new CustomEvent('rama:show-shortcuts')) },
      { id: 'signout', label: 'Sign out', group: 'Actions', icon: 'logout', keywords: 'logout log out', preview: 'End this session on this device.', run: () => void a.logout() },
    ]

    const surfaces = [...navGroupsFor(st.user).flatMap(g => g.items), surfaceForView('settings'), surfaceForView('account')]
    const goTo: Item[] = surfaces.map(s => ({
      id: `go-${s.view}`, label: `Go to ${s.title}`, group: 'Go to', icon: s.icon,
      keywords: `${s.title} ${s.keywords ?? ''}`, preview: s.hint,
      run: () => a.setView(s.view),
    }))

    const chats: Item[] = [...st.threads]
      .sort((x, y) => y.updatedAt.localeCompare(x.updatedAt))
      .map(t => ({
        id: `c-${t.id}`, label: t.title, sub: t.preview, group: 'Chats', icon: 'chat' as const,
        preview: t.preview || 'No messages yet — open it to start the conversation.',
        run: () => void a.openThread(t.id),
      }))

    const projects: Item[] = [...st.projects]
      .sort((x, y) => y.updatedAt.localeCompare(x.updatedAt))
      .map(p => ({
        id: `p-${p.id}`, label: p.name, sub: p.description, group: 'Projects', icon: 'projects' as const,
        preview: p.description || 'Open this project workspace.',
        run: () => a.setView('projects'),
      }))

    const sources: Item[] = st.sources.map(s => ({
      id: `s-${s.id}`, label: s.title, group: 'Sources', icon: 'sources' as const,
      sub: s.publisher || s.type,
      preview: s.content?.trim() || s.excerpt?.trim() || 'Open the Rama library to inspect this source.',
      run: () => a.setView('sources'),
    }))

    const messages: Item[] = needle
      ? st.messages
          .filter(m => m.content.toLowerCase().includes(needle))
          .slice(0, 6)
          .map(m => ({
            id: `m-${m.id}`, label: m.content.slice(0, 80), sub: `${m.role} message`,
            group: 'Messages in this chat', icon: 'chat' as const, preview: m.content,
            run: () => a.setView('chat'),
          }))
      : []

    const limits: Record<string, number> = needle
      ? { Actions: 4, Chats: 6, Projects: 4, 'Go to': 15, Sources: 4, 'Messages in this chat': 6 }
      : { Actions: 4, Chats: 5, Projects: 3, 'Go to': 15, Sources: 0, 'Messages in this chat': 0 }

    const pool = [...actions, ...chats, ...projects, ...goTo, ...sources, ...messages]
    const scored = pool
      .map((item, order) => ({ item, order, s: score(item, needle) }))
      .filter(x => x.s >= 0)
      .sort((x, y) => x.s - y.s || x.order - y.order)

    const taken: Record<string, number> = {}
    const kept = scored.filter(({ item }) => {
      taken[item.group] = (taken[item.group] ?? 0) + 1
      return taken[item.group] <= (limits[item.group] ?? 5)
    }).map(x => x.item)

    // Group in display order; the flat array is what the keyboard walks.
    return GROUP_ORDER.flatMap(group => kept.filter(item => item.group === group))
  }, [q, st.threads, st.projects, st.sources, st.messages, st.user, st.dark])

  const idx = Math.min(active, Math.max(flat.length - 1, 0))
  const current = flat[idx]
  const groups = GROUP_ORDER.filter(group => flat.some(item => item.group === group))

  // Keep the highlighted row in view while arrowing through a long list.
  useEffect(() => {
    document.getElementById(`cmd-opt-${idx}`)?.scrollIntoView({ block: 'nearest' })
  }, [idx])

  const choose = (item: Item | undefined) => {
    if (!item) return
    onClose()
    item.run()
  }

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return
    const n = flat.length
    if (event.key === 'ArrowDown') { event.preventDefault(); if (n) setActive((idx + 1) % n) }
    else if (event.key === 'ArrowUp') { event.preventDefault(); if (n) setActive((idx - 1 + n) % n) }
    else if (event.key === 'Home') { event.preventDefault(); setActive(0) }
    else if (event.key === 'End') { event.preventDefault(); setActive(Math.max(n - 1, 0)) }
    else if (event.key === 'Enter') { event.preventDefault(); choose(current) }
  }

  return (
    <div className="command-overlay" onMouseDown={onClose}>
      <div
        ref={ref}
        className="command with-preview"
        role="dialog"
        aria-modal="true"
        aria-label="Search and commands"
        onMouseDown={event => event.stopPropagation()}
      >
        <div className="command-input-row">
          <span className="search-icon" aria-hidden><Icon name="search" size={18} /></span>
          <input
            autoFocus
            value={q}
            placeholder="Search commands, chats, projects and messages"
            role="combobox"
            aria-expanded="true"
            aria-controls="cmd-list"
            aria-activedescendant={current ? `cmd-opt-${idx}` : undefined}
            aria-autocomplete="list"
            aria-label="Search commands, chats and projects"
            onChange={event => { setQ(event.target.value); setActive(0) }}
            onKeyDown={onKeyDown}
          />
        </div>

        <div className="command-split">
          <div className="command-list edge-fade" id="cmd-list" role="listbox" aria-label="Results">
            {flat.length === 0 && <div className="command-empty" role="status">Nothing matches “{q}”.</div>}
            {groups.map(group => (
              <div key={group} role="presentation">
                <div className="command-group" role="presentation">{group}</div>
                {flat.map((item, i) => item.group !== group ? null : (
                  <button
                    key={item.id}
                    id={`cmd-opt-${i}`}
                    role="option"
                    tabIndex={-1}
                    aria-selected={i === idx}
                    className="command-item"
                    onMouseMove={() => { if (i !== idx) setActive(i) }}
                    onClick={() => choose(item)}
                  >
                    <span style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                      {item.icon && <Icon name={item.icon} size={16} />}
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{item.label}</span>
                    </span>
                    {item.sub && <span className="command-sub">{item.sub}</span>}
                  </button>
                ))}
              </div>
            ))}
          </div>

          <div className="command-preview" aria-live="polite">
            {current
              ? <>
                  <span className="command-preview-group">{current.group}</span>
                  <strong>{current.label}</strong>
                  {current.sub && <small>{current.sub}</small>}
                  <p>{(current.preview ?? current.sub ?? 'No preview available.').slice(0, 4000)}</p>
                </>
              : <p className="muted">Search the workspace, then select a result to preview it here.</p>}
          </div>
        </div>

        <div className="command-foot" aria-hidden>
          <span><kbd className="kbd">↑</kbd> <kbd className="kbd">↓</kbd> navigate</span>
          <span><kbd className="kbd">↵</kbd> open</span>
          <span><kbd className="kbd">esc</kbd> close</span>
        </div>
      </div>
    </div>
  )
}

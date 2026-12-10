import { useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { api } from '../../lib/api/client'
import { exportDoc, exportMarkdown, exportPdf, exportText } from '../../lib/export'
import { useFocusTrap } from '../../lib/useFocusTrap'
import type { ChatThread } from '../../types'
import Icon from './Icon'

interface MenuItem { label: string; danger?: boolean; checked?: boolean; run: () => void }
interface MenuGroup { label: string; items: MenuItem[] }

/**
 * Conversation options menu.
 *  - Rename happens inline inside this dialog (no window.prompt).
 *  - Delete goes through the shared styled ConfirmDialog (no window.confirm).
 *  - Arrow keys move through items; Escape steps back / closes.
 */
export default function ConvPalette({ thread, onClose }: { thread: ChatThread; onClose: () => void }) {
  const a = useAppActions()
  const st = useAppState(s => ({ projects: s.projects }))
  
  const [mode, setMode] = useState<'menu' | 'rename'>('menu')
  const [title, setTitle] = useState(thread.title)
  const listRef = useRef<HTMLDivElement>(null)

  const ref = useFocusTrap<HTMLDivElement>({
    onEscape: () => (mode === 'rename' ? setMode('menu') : onClose()),
  })

  const run = (fn: () => void) => { onClose(); fn() }

  const share = async () => {
    try {
      const { url } = await api.chat.share(thread.id)
      await navigator.clipboard.writeText(`${url}?expires=${Date.now() + 86400000}`)
      a.showToast('Share link copied · expires in 24 hours')
    } catch { a.showToast('Could not create a share link.') }
  }

  const doExport = async (format: 'markdown' | 'pdf' | 'doc' | 'text') => {
    try {
      const messages = await api.chat.getMessages(thread.id)
      if (format === 'markdown') exportMarkdown(thread, messages)
      else if (format === 'pdf') { if (!exportPdf(thread, messages)) a.showToast('Allow pop-ups to export this conversation as PDF.') }
      else if (format === 'doc') exportDoc(thread, messages)
      else exportText(thread, messages)
      a.showToast(`${format.toUpperCase()} export prepared`)
    } catch { a.showToast('Could not export this conversation.') }
  }

  const saveRename = () => {
    const next = title.trim()
    if (next && next !== thread.title) void a.updateThreadMeta(thread.id, { title: next })
    onClose()
  }

  const groups: MenuGroup[] = [
    { label: 'Conversation', items: [
      { label: 'New chat', run: () => void a.newThread() },
      { label: 'Rename…', run: () => { setTitle(thread.title); setMode('rename') } },
      { label: thread.pinned ? 'Unpin' : 'Pin', run: () => void a.updateThreadMeta(thread.id, { pinned: !thread.pinned }) },
      { label: thread.archived ? 'Unarchive' : 'Archive', run: () => void a.updateThreadMeta(thread.id, { archived: !thread.archived }) },
      { label: 'Summarize', run: () => { void a.openThread(thread.id).then(() => a.setDraft(thread.id, 'Summarize this conversation into key findings, unresolved questions and next actions.')) } },
    ]},
    { label: 'Project', items: [
      { label: 'No project', checked: !thread.projectId, run: () => void a.setThreadProject(thread.id, undefined) },
      ...st.projects.map(project => ({
        label: `Link to ${project.name}`,
        checked: thread.projectId === project.id,
        run: () => void a.setThreadProject(thread.id, project.id),
      })),
    ]},
    { label: 'Share & export', items: [
      { label: 'Share conversation', run: () => void share() },
      { label: 'Export as Markdown', run: () => void doExport('markdown') },
      { label: 'Export as PDF', run: () => void doExport('pdf') },
      { label: 'Export as Word', run: () => void doExport('doc') },
      { label: 'Export as Text', run: () => void doExport('text') },
    ]},
    { label: 'Danger zone', items: [
      {
        label: 'Delete chat', danger: true,
        run: () => a.requestConfirm({
          title: `Delete “${thread.title}”?`,
          detail: 'This conversation and its messages will be removed.',
          confirmLabel: 'Delete chat',
          destructive: true,
          run: () => a.deleteThread(thread.id),
        }),
      },
    ]},
  ]

  const onListKey = (event: React.KeyboardEvent) => {
    const keys = ['ArrowDown', 'ArrowUp', 'Home', 'End']
    if (!keys.includes(event.key)) return
    const items = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])
    if (!items.length) return
    event.preventDefault()
    const current = items.indexOf(document.activeElement as HTMLButtonElement)
    let next = current
    if (event.key === 'ArrowDown') next = (current + 1) % items.length
    else if (event.key === 'ArrowUp') next = (current - 1 + items.length) % items.length
    else if (event.key === 'Home') next = 0
    else next = items.length - 1
    items[next].focus()
  }

  return createPortal(
    <div className="conv-palette-overlay" onMouseDown={onClose}>
      <div
        ref={ref}
        className="command conv-palette"
        role="dialog"
        aria-modal="true"
        aria-label={`Options for ${thread.title}`}
        onMouseDown={event => event.stopPropagation()}
      >
        <div className="command-input-row">
          <span className="conv-palette-title">{thread.title}</span>
        </div>

        {mode === 'rename' ? (
          <form
            className="command-list"
            onSubmit={event => { event.preventDefault(); saveRename() }}
            style={{ display: 'grid', gap: 10, padding: 14 }}
          >
            <label className="visually-hidden" htmlFor="conv-rename">Conversation name</label>
            <input
              id="conv-rename"
              className="rename-input"
              value={title}
              maxLength={200}
              autoFocus
              onFocus={event => event.currentTarget.select()}
              onChange={event => setTitle(event.target.value)}
            />
            <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
              <button type="button" className="btn" onClick={() => setMode('menu')}>Cancel</button>
              <button type="submit" className="btn primary" disabled={!title.trim()}>Save name</button>
            </div>
          </form>
        ) : (
          <div className="command-list edge-fade" ref={listRef} role="menu" onKeyDown={onListKey}>
            {groups.map(group => (
              <div key={group.label} role="group" aria-label={group.label}>
                <div className="command-group" aria-hidden>{group.label}</div>
                {group.items.map(item => (
                  <button
                    key={item.label}
                    role="menuitem"
                    className={`command-item${item.danger ? ' danger' : ''}`}
                    onClick={() => (item.label === 'Rename…' ? item.run() : run(item.run))}
                  >
                    <span>{item.label}</span>
                    {item.checked && <Icon name="check" size={15} title="Current" />}
                  </button>
                ))}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>,
    document.body,
  )
}

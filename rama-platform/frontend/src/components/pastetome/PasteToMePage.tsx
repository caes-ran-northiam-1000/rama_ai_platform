import { Extension } from '@tiptap/core'
import CodeBlock from '@tiptap/extension-code-block'
import StarterKit from '@tiptap/starter-kit'
import { Plugin } from '@tiptap/pm/state'
import { EditorContent, NodeViewContent, NodeViewWrapper, ReactNodeViewRenderer, useEditor, type NodeViewProps } from '@tiptap/react'
import DOMPurify from 'dompurify'
import hljs from 'highlight.js/lib/core'
import bash from 'highlight.js/lib/languages/bash'
import css from 'highlight.js/lib/languages/css'
import diff from 'highlight.js/lib/languages/diff'
import go from 'highlight.js/lib/languages/go'
import java from 'highlight.js/lib/languages/java'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import markdown from 'highlight.js/lib/languages/markdown'
import python from 'highlight.js/lib/languages/python'
import rust from 'highlight.js/lib/languages/rust'
import sql from 'highlight.js/lib/languages/sql'
import typescript from 'highlight.js/lib/languages/typescript'
import xml from 'highlight.js/lib/languages/xml'
import yaml from 'highlight.js/lib/languages/yaml'
import { useCallback, useEffect, useId, useMemo, useRef, useState, useSyncExternalStore, type FocusEvent as ReactFocusEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { useAppState } from '../../lib/store/AppStore'
import {
  createPaste, escapeHtml, filterPastes, getPasteStore, highlightMatches, pasteExportJson,
  pasteToMarkdown, safeFilename, searchPastes, sortPastes, textToPasteHtml, updatePaste,
  type Paste, type PasteDraft, type PasteFilter, type PasteSort,
} from '../../lib/pastetome'
import { pasteCloudStorage } from '../../lib/pastetomeCloud'
import Icon from '../common/Icon'
import './pastetome.css'

const CODE_LANGUAGES = ['plaintext', 'typescript', 'tsx', 'javascript', 'jsx', 'json', 'python', 'bash', 'html', 'css', 'sql', 'markdown', 'rust', 'go', 'java', 'yaml', 'xml', 'diff']
hljs.registerLanguage('bash', bash)
hljs.registerLanguage('css', css)
hljs.registerLanguage('diff', diff)
hljs.registerLanguage('go', go)
hljs.registerLanguage('java', java)
hljs.registerLanguage('javascript', javascript)
hljs.registerLanguage('json', json)
hljs.registerLanguage('markdown', markdown)
hljs.registerLanguage('python', python)
hljs.registerLanguage('rust', rust)
hljs.registerLanguage('sql', sql)
hljs.registerLanguage('typescript', typescript)
hljs.registerLanguage('xml', xml)
hljs.registerLanguage('yaml', yaml)

const CodeBlockWithView = CodeBlock.extend({
  addNodeView() {
    return ReactNodeViewRenderer(PasteCodeBlock)
  },
})

const PlainPaste = Extension.create({
  name: 'pasteToMePlainPaste',
  addProseMirrorPlugins() {
    let shiftPressed = false
    return [new Plugin({
      props: {
        transformPastedHTML(html) {
          return html.replace(/\sstyle=("[^"]*"|'[^']*')/gi, '').replace(/\sclass=("[^"]*"|'[^']*')/gi, '')
        },
        handleDOMEvents: {
          keydown(_view, event) {
            if (event.key === 'Shift') shiftPressed = true
            return false
          },
          keyup(_view, event) {
            if (event.key === 'Shift') shiftPressed = false
            return false
          },
        },
        handlePaste(view, event) {
          if (!shiftPressed) return false
          const text = event.clipboardData?.getData('text/plain')
          if (text === undefined || text === '') return false
          view.dispatch(view.state.tr.insertText(text))
          return true
        },
      },
      view(view) {
        const ownerWindow = view.dom.ownerDocument.defaultView
        const resetShift = () => { shiftPressed = false }
        ownerWindow?.addEventListener('blur', resetShift)
        return {
          destroy() {
            ownerWindow?.removeEventListener('blur', resetShift)
            shiftPressed = false
          },
        }
      },
    })]
  },
})

export default function PasteToMePage() {
  const { userId, dark } = useAppState(state => ({ userId: state.user?.user_id ?? 'local', dark: state.dark }))
  const workspaceId = `rama-${encodeURIComponent(userId)}`
  const store = useMemo(() => getPasteStore(workspaceId, pasteCloudStorage), [workspaceId])
  const pastes = useSyncExternalStore(store.subscribe, store.list, store.list)
  const trashed = useSyncExternalStore(store.subscribe, store.trash, store.trash)
  const storageError = useSyncExternalStore(store.subscribe, store.error, store.error)
  const syncStatus = useSyncExternalStore(store.subscribe, store.syncStatus, store.syncStatus)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<PasteFilter>('all')
  const [sort, setSort] = useState<PasteSort>('recent')
  const [view, setView] = useState<'pastes' | 'trash'>('pastes')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<'move-all' | 'empty-bin' | Paste | null>(null)
  const [status, setStatus] = useState('')

  const selected = useMemo(() => pastes.find(paste => paste.id === selectedId) ?? null, [pastes, selectedId])
  const results = useMemo(
    () => sortPastes(filterPastes(searchPastes(pastes, query), filter), sort),
    [pastes, query, filter, sort],
  )

  const create = useCallback((draft: PasteDraft) => {
    const paste = createPaste(draft)
    store.save(paste)
    setView('pastes')
    setSelectedId(paste.id)
  }, [store])

  const createFromClipboard = async () => {
    try {
      const text = await navigator.clipboard.readText()
      create({ title: '', content: textToPasteHtml(text), contentType: 'text' })
      setStatus(text ? 'Clipboard text added as a new paste.' : 'Created a blank paste; paste or type into the editor.')
    } catch {
      create({ title: '', content: '<p><br></p>', contentType: 'text' })
      setStatus('Clipboard access was unavailable. A blank paste is ready for editing.')
    }
  }

  const update = (id: string, patch: Partial<PasteDraft>) => {
    const current = store.get(id)
    if (current && current.deletedAt === undefined) store.save(updatePaste(current, patch))
  }

  const handleDelete = (id: string) => {
    store.remove(id)
    if (selectedId === id) setSelectedId(null)
  }

  const copyPaste = async (paste: Paste) => {
    try {
      if (typeof ClipboardItem !== 'undefined' && navigator.clipboard.write) {
        await navigator.clipboard.write([new ClipboardItem({
          'text/html': new Blob([DOMPurify.sanitize(paste.content)], { type: 'text/html' }),
          'text/plain': new Blob([paste.plainText], { type: 'text/plain' }),
        })])
      } else {
        await navigator.clipboard.writeText(paste.plainText)
      }
      setStatus(`Copied “${paste.title}” to the clipboard.`)
    } catch {
      try {
        await navigator.clipboard.writeText(paste.plainText)
        setStatus(`Copied plain text from “${paste.title}” to the clipboard.`)
      } catch {
        setStatus('Clipboard access was unavailable. Check your browser permissions and try again.')
      }
    }
  }

  const download = (filename: string, content: string, type: string) => {
    const url = URL.createObjectURL(new Blob([content], { type }))
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
    URL.revokeObjectURL(url)
  }

  const shownCount = view === 'trash' ? trashed.length : results.length
  const totalCount = view === 'trash' ? trashed.length : pastes.length

  useEffect(() => {
    let active = true
    const sync = () => {
      if (active && document.visibilityState === 'visible') void store.sync()
    }
    void store.sync()
    const timer = window.setInterval(sync, 30_000)
    window.addEventListener('focus', sync)
    window.addEventListener('online', sync)
    document.addEventListener('visibilitychange', sync)
    return () => {
      active = false
      window.clearInterval(timer)
      window.removeEventListener('focus', sync)
      window.removeEventListener('online', sync)
      document.removeEventListener('visibilitychange', sync)
    }
  }, [store])

  return (
    <div className="page pastetome-page">
      <header className="pastetome-heading">
        <div>
          <div className="pastetome-eyebrow"><Icon name="clipboard" size={16} /> Apps and Accessories</div>
          <h1>PasteToMe</h1>
          <p>Keep useful text and code close at hand.</p>
        </div>
        <div className="pastetome-export" aria-label="Export workspace">
          <button type="button" disabled={!selected} onClick={() => {
            if (selected) download(`${safeFilename(selected.title)}.md`, pasteToMarkdown(selected), 'text/markdown')
          }}>Export selected .md</button>
          <button type="button" disabled={!pastes.length} onClick={() => {
            download('pastetome-pastes.json', pasteExportJson(pastes), 'application/json')
          }}>Export all .json</button>
        </div>
      </header>
      <div className="hotmt" data-workspace={workspaceId} data-theme={dark ? 'dark' : 'light'}>
        <aside className="hotmt-sidebar" aria-label="Paste workspace">
          <header className="hotmt-sidebar-header">
            <div className="hotmt-title-row">
              <h2 className="hotmt-title">Pastes</h2>
              <button type="button" className="hotmt-bin-toggle" aria-pressed={view === 'trash'}
                onClick={() => setView(current => current === 'trash' ? 'pastes' : 'trash')}>
                Bin{trashed.length ? ` (${trashed.length})` : ''}
              </button>
            </div>
            <input className="hotmt-search" type="search" placeholder="Search pastes" aria-label="Search pastes"
              value={query} onChange={event => setQuery(event.target.value)} />
          </header>
          {view === 'pastes' && <>
            <div className="hotmt-action-cards">
              <button type="button" className="hotmt-action-card is-paste" onClick={() => void createFromClipboard()}>
                <span className="hotmt-action-title">Click to Paste</span>
                <span className="hotmt-action-hint">Create a note from your clipboard</span>
              </button>
              <button type="button" className="hotmt-action-card is-danger" disabled={!pastes.length}
                onClick={() => setConfirm('move-all')}>
                <span className="hotmt-action-title">Move all to bin</span>
                <span className="hotmt-action-hint">You can restore them later</span>
              </button>
            </div>
            <div className="hotmt-list-controls">
              <span className="hotmt-count" aria-live="polite">{shownCount === totalCount ? `${totalCount} total` : `${shownCount} of ${totalCount}`}</span>
              <div className="hotmt-filter-bar">
                <label><span className="hotmt-sr-only">Filter by type</span>
                  <select aria-label="Filter by type" value={filter} onChange={event => setFilter(event.target.value as PasteFilter)}>
                    <option value="all">All types</option><option value="text">Text</option><option value="code">Code</option>
                  </select>
                </label>
                <label><span className="hotmt-sr-only">Sort pastes</span>
                  <select aria-label="Sort pastes" value={sort} onChange={event => setSort(event.target.value as PasteSort)}>
                    <option value="recent">Recent</option><option value="title">Title</option><option value="size">Size</option>
                  </select>
                </label>
              </div>
            </div>
          </>}
          {view === 'trash' && <div className="hotmt-list-controls">
            <span className="hotmt-count">{trashed.length} in bin</span>
            {trashed.length > 0 && <button type="button" className="hotmt-small-button is-danger" onClick={() => setConfirm('empty-bin')}>Empty bin</button>}
          </div>}
          <div className="hotmt-cards">
            {view === 'pastes' ? results.map(paste => (
              <PasteCard key={paste.id} paste={paste} query={query} selected={paste.id === selectedId}
                onSelect={setSelectedId} onTogglePin={id => {
                  const current = store.get(id)
                  if (current) store.save({ ...current, pinned: !current.pinned })
                }} onRename={(id, title) => update(id, { title })} onDelete={handleDelete}
                onCopy={() => void copyPaste(paste)} />
            )) : <>
              {trashed.map(paste => (
                <TrashCard key={paste.id} paste={paste} onRestore={() => store.restore(paste.id)}
                  onPurge={() => setConfirm(paste)} />
              ))}
              {trashed.length === 0 && <p className="hotmt-muted">The bin is empty.</p>}
            </>}
            {view === 'pastes' && results.length === 0 && <p className="hotmt-muted">
              {pastes.length === 0 ? 'No pastes yet. Click to Paste to create one.' : 'No pastes match your search. Try another word or clear the filter.'}
            </p>}
          </div>
        </aside>
        <main className="hotmt-main">
          {selected ? <PasteEditor key={selected.id} paste={selected} onSave={update} /> : (
            <div className="hotmt-empty">
              <p className="hotmt-empty-title">Select a paste or create a new one.</p>
              <p className="hotmt-empty-description">Your editor will appear here.</p>
            </div>
          )}
        </main>
      </div>
      {(storageError || status || syncStatus !== 'local') && <div className={`pastetome-status ${storageError || syncStatus === 'error' ? 'is-error' : ''}`} role="status">
        {storageError || status || (syncStatus === 'syncing' ? 'Syncing your pastes to Rama…'
          : syncStatus === 'synced' ? 'Pastes are saved to Rama and synced across devices.'
            : 'Waiting to sync pastes to Rama.')}
      </div>}
      {confirm && <ConfirmDialog
        title={confirm === 'move-all' ? 'Move all pastes to the bin?' : confirm === 'empty-bin' ? 'Empty the bin?' : 'Delete this paste forever?'}
        message={confirm === 'move-all'
          ? 'You can restore them from the bin later.'
          : confirm === 'empty-bin'
            ? 'Every item in the bin will be deleted permanently.'
            : `“${confirm.title}” cannot be restored after deletion.`}
        confirmLabel={confirm === 'move-all' ? 'Move to bin' : confirm === 'empty-bin' ? 'Empty bin' : 'Delete forever'}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (confirm === 'move-all') { store.clear(); setSelectedId(null) }
          else if (confirm === 'empty-bin') store.emptyTrash()
          else { store.purge(confirm.id); if (selectedId === confirm.id) setSelectedId(null) }
          setConfirm(null)
        }}
      />}
    </div>
  )
}

function PasteCard({ paste, query, selected, onSelect, onTogglePin, onRename, onDelete, onCopy }: {
  paste: Paste
  query: string
  selected: boolean
  onSelect: (id: string) => void
  onTogglePin: (id: string) => void
  onRename: (id: string, title: string) => void
  onDelete: (id: string) => void
  onCopy: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [titleDraft, setTitleDraft] = useState(paste.title)
  const parts = highlightMatches(paste.plainText.replace(/\s+/g, ' ').slice(0, 160), query)
  const commitRename = () => {
    const title = titleDraft.trim()
    if (title && title !== paste.title) onRename(paste.id, title)
    setEditing(false)
  }
  const handleTitleKey = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') { event.preventDefault(); commitRename() }
    if (event.key === 'Escape') { event.preventDefault(); setTitleDraft(paste.title); setEditing(false) }
  }
  return (
    <article className={`hotmt-card ${selected ? 'is-selected' : ''} ${paste.pinned ? 'is-pinned' : ''}`}>
      <div className="hotmt-card-body">
        <div className="hotmt-card-meta"><span className="hotmt-badge">{paste.contentType}</span>{paste.pinned && <span className="hotmt-badge">Pinned</span>}</div>
        {editing ? <input autoFocus className="hotmt-card-title-input" aria-label="Paste title" value={titleDraft}
          onChange={event => setTitleDraft(event.target.value)} onKeyDown={handleTitleKey} onBlur={commitRename} /> : (
          <button type="button" className="hotmt-card-select" aria-pressed={selected} onClick={() => onSelect(paste.id)}>
            <span className="hotmt-card-title">{paste.title}</span>
          </button>
        )}
        <p className="hotmt-card-preview">{parts.map((part, index) => part.match
          ? <mark className="hotmt-mark" key={`${index}-${part.text}`}>{part.text}</mark>
          : <span key={`${index}-${part.text}`}>{part.text}</span>)}</p>
        <time className="hotmt-card-time" dateTime={new Date(paste.updatedAt).toISOString()}>{formatPasteTime(paste.updatedAt)}</time>
      </div>
      <div className="hotmt-card-actions" aria-label={`Actions for ${paste.title}`}>
        <button type="button" aria-label={paste.pinned ? 'Unpin' : 'Pin'} onClick={() => onTogglePin(paste.id)}>{paste.pinned ? 'Unpin' : 'Pin'}</button>
        <button type="button" onClick={onCopy}>Copy</button>
        <button type="button" onClick={() => { setTitleDraft(paste.title); setEditing(true) }}>Rename</button>
        <button type="button" className="is-danger" onClick={() => onDelete(paste.id)}>Move to bin</button>
      </div>
    </article>
  )
}

function TrashCard({ paste, onRestore, onPurge }: { paste: Paste; onRestore: () => void; onPurge: () => void }) {
  return <article className="hotmt-card">
    <div className="hotmt-card-body">
      <h3 className="hotmt-card-title">{paste.title}</h3>
      <time className="hotmt-card-time">Deleted {new Date(paste.deletedAt ?? 0).toLocaleDateString()}</time>
    </div>
    <div className="hotmt-card-actions"><button type="button" onClick={onRestore}>Restore</button>
      <button type="button" className="is-danger" onClick={onPurge}>Delete forever</button></div>
  </article>
}

function PasteEditor({ paste, onSave }: { paste: Paste; onSave: (id: string, patch: Partial<PasteDraft>) => void }) {
  const [value, setValue] = useState(paste.content)
  const onChangeRef = useRef(onSave)
  const lastSaved = useRef(value)
  const pending = useRef<string | null>(null)
  useEffect(() => { onChangeRef.current = onSave }, [onSave])

  useEffect(() => {
    if (lastSaved.current === value) return
    pending.current = value
    const timer = window.setTimeout(() => {
      pending.current = null
      lastSaved.current = value
      onChangeRef.current(paste.id, { content: value, contentType: /<pre\b/i.test(value) ? 'code' : 'text' })
    }, 500)
    return () => window.clearTimeout(timer)
  }, [paste.id, value])

  useEffect(() => () => {
    if (pending.current === null) return
    const latest = pending.current
    pending.current = null
    lastSaved.current = latest
    onChangeRef.current(paste.id, { content: latest, contentType: /<pre\b/i.test(latest) ? 'code' : 'text' })
  }, [paste.id])

  const extensions = useMemo(() => [StarterKit.configure({ codeBlock: false }), CodeBlockWithView, PlainPaste], [])
  const editor = useEditor({
    extensions,
    content: value,
    editable: true,
    immediatelyRender: false,
    editorProps: { attributes: { class: 'hotmt-editor', spellcheck: 'true', 'aria-label': 'Paste editor' } },
    onUpdate: ({ editor: current }) => setValue(current.getHTML()),
  })

  useEffect(() => {
    if (editor && editor.getHTML() !== value) editor.commands.setContent(value, { emitUpdate: false })
  }, [editor, value])

  return <div className="hotmt-editor-pane">
    <div className="hotmt-editor-shell">
      {editor && <div className="hotmt-editor-toolbar" role="toolbar" aria-label="Text formatting">
        <button type="button" aria-label="Bold" aria-pressed={editor.isActive('bold')} onClick={() => editor.chain().focus().toggleBold().run()}>Bold</button>
        <button type="button" aria-label="Italic" aria-pressed={editor.isActive('italic')} onClick={() => editor.chain().focus().toggleItalic().run()}>Italic</button>
        <button type="button" aria-label="Heading 1" aria-pressed={editor.isActive('heading', { level: 1 })} onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}>H1</button>
        <button type="button" aria-label="Bulleted list" aria-pressed={editor.isActive('bulletList')} onClick={() => editor.chain().focus().toggleBulletList().run()}>List</button>
        <button type="button" aria-label="Numbered list" aria-pressed={editor.isActive('orderedList')} onClick={() => editor.chain().focus().toggleOrderedList().run()}>1.</button>
        <button type="button" aria-label="Blockquote" aria-pressed={editor.isActive('blockquote')} onClick={() => editor.chain().focus().toggleBlockquote().run()}>Quote</button>
        <button type="button" aria-label="Code block" aria-pressed={editor.isActive('codeBlock')} onClick={() => editor.chain().focus().toggleCodeBlock().run()}>Code</button>
        <span className="hotmt-toolbar-spacer" />
        <button type="button" aria-label="Undo" disabled={!editor.can().chain().undo().run()} onClick={() => editor.chain().focus().undo().run()}>Undo</button>
        <button type="button" aria-label="Redo" disabled={!editor.can().chain().redo().run()} onClick={() => editor.chain().focus().redo().run()}>Redo</button>
      </div>}
      <EditorContent editor={editor} className="hotmt-editor-root" />
    </div>
  </div>
}

function PasteCodeBlock({ node, updateAttributes, editor, getPos }: NodeViewProps) {
  const language = (node.attrs.language as string | null) ?? 'plaintext'
  const code = node.textContent
  const [focused, setFocused] = useState(false)
  const [copied, setCopied] = useState(false)
  const highlighted = highlightPasteCode(code, language)
  const enterEditing = () => {
    if (!editor.isEditable) return
    setFocused(true)
    requestAnimationFrame(() => {
      const position = getPos()
      if (typeof position === 'number') editor.chain().setTextSelection(position + 1).focus().run()
    })
  }
  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1400)
    } catch {
      setCopied(false)
    }
  }
  return <NodeViewWrapper className="hotmt-code-block" data-focused={focused}
    onFocus={() => setFocused(true)}
    onBlur={(event: ReactFocusEvent<HTMLDivElement>) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocused(false) }}>
    <div className="hotmt-code-toolbar" contentEditable={false}>
      <label className="hotmt-sr-only" htmlFor={`hotmt-lang-${String(getPos())}`}>Code language</label>
      <select id={`hotmt-lang-${String(getPos())}`} aria-label="Code language" value={language}
        onChange={event => updateAttributes({ language: event.target.value })}>
        {CODE_LANGUAGES.map(item => <option key={item} value={item}>{item}</option>)}
      </select>
      <button type="button" onClick={() => void copyCode()}>{copied ? 'Copied' : 'Copy code'}</button>
    </div>
    {!focused && <div className="hotmt-code-highlight" contentEditable={false} role="button" tabIndex={0}
      aria-label="Edit code block" onClick={enterEditing} onKeyDown={event => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); enterEditing() }
      }} dangerouslySetInnerHTML={{ __html: highlighted || escapeHtml(code) }} />}
    <pre className={focused ? 'hotmt-code-editing' : 'hotmt-hidden'}><NodeViewContent /></pre>
  </NodeViewWrapper>
}

function ConfirmDialog({ title, message, confirmLabel, onCancel, onConfirm }: {
  title: string
  message: string
  confirmLabel: string
  onCancel: () => void
  onConfirm: () => void
}) {
  const titleId = useId()
  useEffect(() => {
    const onKeyDown = (event: globalThis.KeyboardEvent) => { if (event.key === 'Escape') onCancel() }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onCancel])
  return <div className="hotmt-dialog-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onCancel() }}>
    <div role="alertdialog" aria-modal="true" aria-labelledby={titleId} className="hotmt-dialog">
      <h2 id={titleId} className="hotmt-dialog-title">{title}</h2><p className="hotmt-dialog-message">{message}</p>
      <div className="hotmt-dialog-actions"><button type="button" onClick={onCancel}>Cancel</button>
        <button type="button" className="is-danger" onClick={onConfirm}>{confirmLabel}</button></div>
    </div>
  </div>
}

function formatPasteTime(timestamp: number): string {
  return new Date(timestamp).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
}

function highlightPasteCode(code: string, language: string): string {
  try {
    const resolvedLanguage = language === 'tsx' ? 'typescript'
      : language === 'jsx' ? 'javascript'
        : language === 'html' ? 'xml'
          : language
    return resolvedLanguage !== 'plaintext' && hljs.getLanguage(resolvedLanguage)
      ? hljs.highlight(code, { language: resolvedLanguage }).value
      : hljs.highlightAuto(code).value
  } catch {
    return escapeHtml(code)
  }
}

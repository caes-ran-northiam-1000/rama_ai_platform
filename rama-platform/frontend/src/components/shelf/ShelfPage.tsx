import { lazy, Suspense, useCallback, useEffect, useMemo, useState, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import {
  saveShelfNoteRevision,
  shelfNotes,
  flushOutbox,
  syncDown,
  type ShelfNote,
  type ShelfNoteRevision,
  type ShelfNoteStatus,
  type ShelfFolder,
  type ShelfCollection,
  type ShelfStats,
} from '../../lib/shelf/notes'
import { noteToMarkdown, markdownToHtml, parseFrontmatter } from '../../lib/shelf/markdown'
import { buildImageMarkdownArchive } from '../../lib/images/inlineImages'
import { offline } from '../../lib/shelf/offline'
import type { ApiErrorKind, ApiResult } from '../../lib/api/result'
import PersonalContextPanel from './PersonalContextPanel'
import RichTextEditor from './RichTextEditor'
import NoteCollabPanel from './NoteCollabPanel'
import PromptDialog from '../common/PromptDialog'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import Icon from '../common/Icon'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'

const CytoscapeGraph = lazy(() => import('../chat/renderers/CytoscapeGraph'))

// Extra Prompt 03 — Shelf: personal knowledge notes (V5 shelf_notes).
// All state is backend truth via the shelfNotes ApiResult boundary —
// the page renders exactly what /api/v5/shelf/notes* returns. Stale edits
// retry against the latest revision so both edits remain in the history.

function errText(kind: ApiErrorKind | undefined, fallback: string,
                 message?: string): string {
  // Validation/conflict responses carry the server's honest reason
  // (e.g. "note is at revision 3; expected 1") — prefer it when present.
  if (kind === 'validation' && message) return message
  switch (kind) {
    case 'unauthorized': return 'Your session expired — sign in again.'
    case 'forbidden': return 'You do not have permission for this action.'
    case 'not_found': return 'Shelf notes are not available (feature off or note not found).'
    case 'network': return 'Network problem — check your connection and retry.'
    default: return 'The server could not complete the request.'
  }
}

function statusBadge(status: string | undefined) {
  const s = status ?? 'unknown'
  return <span className={`badge ${s === 'published' ? 'ok' : ''}`}>{s}</span>
}

function fmtTime(ts: number | undefined): string {
  if (!ts) return ''
  try { return new Date(ts * 1000).toLocaleString() } catch { return '' }
}

function fmtClock(ts: number): string {
  try { return new Date(ts * 1000).toLocaleTimeString() } catch { return '' }
}

function stripHtml(html: string): string {
  const tmp = document.createElement('div')
  tmp.innerHTML = html
  return tmp.textContent || tmp.innerText || ''
}

function bodyTextLines(html: string): string {
  const tmp = document.createElement('div')
  tmp.innerHTML = html
  const blocks = Array.from(tmp.querySelectorAll(
    'p, h1, h2, h3, h4, h5, h6, li, blockquote, pre'))
    .map(block => block.textContent?.trim() ?? '')
    .filter(Boolean)
  return blocks.length ? blocks.join('\n') : stripHtml(html)
}

// deterministic tag → chip color (hash → hue)
function tagColor(tag: string): string {
  let h = 0
  for (let i = 0; i < tag.length; i++) h = (h * 31 + tag.charCodeAt(i)) >>> 0
  return `hsl(${h % 360} 55% 42%)`
}

// crude keyword tags for the offline AI fallback — top non-stop words
function heuristicTags(text: string): string[] {
  const stop = new Set(('the a an and or of to in for on with is are was were be been it its this that these those as at by from not no do does did will would can could should may might must about into over after before between through during without within').split(' '))
  const freq = new Map<string, number>()
  for (const w of text.toLowerCase().match(/[a-z][a-z0-9-]{2,}/g) ?? []) {
    if (stop.has(w)) continue
    freq.set(w, (freq.get(w) ?? 0) + 1)
  }
  return [...freq.entries()].sort((a, b) => b[1] - a[1])
    .slice(0, 6).map(([w]) => w)
}

function TagChips({ tags }: { tags?: string[] }) {
  if (!tags?.length) return null
  return <span className="shelf-tag-chips">
    {tags.map(t => <span key={t} className="shelf-tag-chip"
      style={{ background: `color-mix(in srgb, ${tagColor(t)} 18%, transparent)`,
               color: tagColor(t), borderColor: `color-mix(in srgb, ${tagColor(t)} 45%, transparent)` }}>
      {t}</span>)}
  </span>
}

const NOTE_TEMPLATES: Array<{ name: string; body: string; tags: string }> = [
  { name: 'Blank', body: '', tags: '' },
  { name: 'Meeting notes',
    body: '<h2>Attendees</h2><ul><li></li></ul><h2>Agenda</h2><ol><li></li></ol><h2>Decisions</h2><ul><li></li></ul><h2>Action items</h2><ul><li></li></ul>',
    tags: 'meeting' },
  { name: 'Reading note',
    body: '<p><strong>Source:</strong> </p><h2>Summary</h2><p></p><h2>Key ideas</h2><ul><li></li></ul><h2>Quotes</h2><blockquote></blockquote><h2>My take</h2><p></p>',
    tags: 'reading' },
  { name: 'Project brief',
    body: '<h2>Goal</h2><p></p><h2>Context</h2><p></p><h2>Plan</h2><ol><li></li></ol><h2>Risks</h2><ul><li></li></ul><h2>Next steps</h2><ul><li></li></ul>',
    tags: 'project' },
  { name: 'Daily log',
    body: '<h2>Today</h2><ul><li></li></ul><h2>Wins</h2><ul><li></li></ul><h2>Blockers</h2><ul><li></li></ul><h2>Tomorrow</h2><ul><li></li></ul>',
    tags: 'daily' },
]

interface EditState {
  title: string
  bodyHtml: string
  bodyText: string
  tags: string
  icon: string
  summary: string
}

type SortMode = 'updated' | 'created' | 'title' | 'manual'

interface SearchPreset {
  name: string
  search: string
  tags: string
  tagsMode: 'and' | 'or'
  dateFrom: string
  dateTo: string
  sort: SortMode
  status: string
}

const PRESETS_KEY = 'shelf.searchPresets.v1'

function loadPresets(): SearchPreset[] {
  try {
    const raw = localStorage.getItem(PRESETS_KEY)
    const arr = raw ? JSON.parse(raw) : []
    return Array.isArray(arr) ? arr : []
  } catch { return [] }
}

function savePresets(presets: SearchPreset[]) {
  try { localStorage.setItem(PRESETS_KEY, JSON.stringify(presets)) } catch { /* quota */ }
}

function dateToUnix(d: string, endOfDay: boolean): number | undefined {
  if (!d) return undefined
  const t = new Date(`${d}T${endOfDay ? '23:59:59' : '00:00:00'}`).getTime()
  return Number.isNaN(t) ? undefined : t / 1000
}

export function RevisionList({ note, revisions, onRestore, busy }:
    { note: ShelfNote; revisions: ShelfNoteRevision[] | null;
      onRestore: (rev: number) => void; busy: boolean }) {
  const editable = note.status !== 'archived'
  return <div>
    <h3 className="panel-title-sm">Revisions</h3>
    {revisions === null && <p className="muted">Loading revisions…</p>}
    {revisions !== null && revisions.length === 0 &&
      <p className="muted">No revisions.</p>}
    <ul className="src-snap-list">
      {(revisions ?? []).slice().reverse().map(r => <li key={r.revision}>
        <span>
          rev {r.revision}
          {r.revision === note.current_revision &&
            <span className="badge ok" style={{ marginLeft: 6 }}>current</span>}
        </span>
        <span className="muted">
          {r.origin} · {r.author_id} · {fmtTime(r.created_at)}
          {r.change_summary ? ` · ${r.change_summary}` : ''}
        </span>
        {editable && r.revision !== note.current_revision &&
          <button type="button" className="text-button"
            disabled={busy} onClick={() => onRestore(r.revision)}>
            Restore as new revision
          </button>}
        {r.body !== undefined &&
          <details><summary className="muted" style={{ fontSize: 12 }}>
            body snapshot</summary>
            <pre className="src-transient-body">{r.body.slice(0, 2000)}</pre>
          </details>}
      </li>)}
    </ul>
  </div>
}

interface FolderNodeProps {
  folder: ShelfFolder
  childrenOf: Map<string | null, ShelfFolder[]>
  depth: number
  selectedId: string | null
  expanded: Set<string>
  busy: boolean
  onToggle: (id: string) => void
  onSelect: (id: string) => void
  onNewSub: (parent: ShelfFolder) => void
  onRename: (f: ShelfFolder) => void
  onDelete: (f: ShelfFolder) => void
  editing?: boolean
  editValue?: string
  onEditValue?: (v: string) => void
  onEditCommit?: () => void
  onEditCancel?: () => void
}

function FolderNode({ folder, childrenOf, depth, selectedId, expanded,
    busy, onToggle, onSelect, onNewSub, onRename, onDelete,
    editing, editValue, onEditValue, onEditCommit, onEditCancel }: FolderNodeProps) {
  const kids = childrenOf.get(folder.folder_id) ?? []
  const isOpen = expanded.has(folder.folder_id)
  return <li>
    <div className="shelf-folder-row"
      style={{ paddingLeft: 8 + depth * 16 }}>
      {kids.length > 0
        ? <button type="button" className="text-button shelf-folder-caret"
            onClick={() => onToggle(folder.folder_id)}
            aria-label={isOpen ? 'Collapse folder' : 'Expand folder'}>
            {isOpen ? '▾' : '▸'}</button>
        : <span className="shelf-folder-caret" />}
      {editing
        ? <input className="input" autoFocus value={editValue ?? ''}
            onChange={e => onEditValue?.(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') { e.preventDefault(); onEditCommit?.() }
              if (e.key === 'Escape') { e.preventDefault(); onEditCancel?.() }
            }}
            onBlur={() => onEditCommit?.()}
            aria-label="Folder name" style={{ flex: 1, minWidth: 0 }} />
        : <button type="button"
          className={`src-item shelf-folder-btn ${selectedId === folder.folder_id ? 'active' : ''}`}
          onClick={() => onSelect(folder.folder_id)}>
          <span className="src-item-name">{folder.name}</span>
        </button>}
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button type="button" className="shelf-folder-menu-trigger"
            disabled={busy || editing} aria-label={`Options for ${folder.name}`}
            title="Folder options">
            <Icon name="more" size={16} />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="menu-pop shelf-folder-menu"
            align="end" sideOffset={5} aria-label={`${folder.name} options`}>
            <DropdownMenu.Item onSelect={() => onNewSub(folder)}>
              <Icon name="plus" size={15} /><span>New subfolder</span>
            </DropdownMenu.Item>
            <DropdownMenu.Item onSelect={() => onRename(folder)}>
              <Icon name="edit" size={15} /><span>Rename folder</span>
            </DropdownMenu.Item>
            <DropdownMenu.Separator className="menu-sep" />
            <DropdownMenu.Item className="danger" onSelect={() => onDelete(folder)}>
              <Icon name="trash" size={15} /><span>Delete folder</span>
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </div>
    {isOpen && kids.length > 0 &&
      <ul className="src-list">
        {kids.map(k => <FolderNode key={k.folder_id} folder={k}
          childrenOf={childrenOf} depth={depth + 1} selectedId={selectedId}
          expanded={expanded} busy={busy} onToggle={onToggle}
          onSelect={onSelect} onNewSub={onNewSub} onRename={onRename}
          onDelete={onDelete} editing={editing} editValue={editValue}
          onEditValue={onEditValue} onEditCommit={onEditCommit}
          onEditCancel={onEditCancel} />)}
      </ul>}
  </li>
}

export default function ShelfPage() {
  const a = useAppActions()
  const st = useAppState(s => ({ user: s.user }))
  
  const [view, setView] = useState<'notes' | 'context' | 'insights'>('notes')
  const [stats, setStats] = useState<ShelfStats | null>(null)
  const [checked, setChecked] = useState<Set<string>>(new Set())
  const [newIcon, setNewIcon] = useState('')
  const [newTemplate, setNewTemplate] = useState('')
  const [notes, setNotes] = useState<ShelfNote[] | null>(null)
  const [allNotes, setAllNotes] = useState<ShelfNote[] | null>(null)
  const [listErr, setListErr] = useState<{ kind?: ApiErrorKind; msg: string } | null>(null)
  const [includeArchived, setIncludeArchived] = useState(false)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [statusFilter, setStatusFilter] = useState('')
  const [searchQuery, setSearchQuery] = useState('')
  const [filterTags, setFilterTags] = useState<string[]>([])
  const [tagsMode, setTagsMode] = useState<'and' | 'or'>('or')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [sortBy, setSortBy] = useState<SortMode>('updated')
  const [presets, setPresets] = useState<SearchPreset[]>(loadPresets)
  const [folders, setFolders] = useState<ShelfFolder[]>([])
  const [collections, setCollections] = useState<ShelfCollection[]>([])
  const [collectionDialogOpen, setCollectionDialogOpen] = useState(false)
  const [showAllNotesOpen, setShowAllNotesOpen] = useState(false)
  const [showAllNotesQuery, setShowAllNotesQuery] = useState('')
  const [showAllFolderFilter, setShowAllFolderFilter] = useState('')
  const [showAllStatusFilter, setShowAllStatusFilter] = useState('')
  const [showAllSort, setShowAllSort] = useState<'title' | 'updated' | 'created'>('updated')
  const [showAllNotesSelection, setShowAllNotesSelection] = useState<Set<string>>(new Set())
  const [showAllPreviewNoteId, setShowAllPreviewNoteId] = useState<string | null>(null)
  const [showAllPreviewNote, setShowAllPreviewNote] = useState<ShelfNote | null>(null)
  const [collectionDialogMode, setCollectionDialogMode] = useState<'create' | 'edit' | 'rename'>('create')
  const [editingCollectionId, setEditingCollectionId] = useState<string | null>(null)
  const [collectionName, setCollectionName] = useState('')
  const [collectionSelection, setCollectionSelection] = useState<Set<string>>(new Set())
  const [collectionPreviewNoteId, setCollectionPreviewNoteId] = useState<string | null>(null)
  const [collectionPreviewNote, setCollectionPreviewNote] = useState<ShelfNote | null>(null)
  const [collectionExpandedFolders, setCollectionExpandedFolders] = useState<Set<string>>(new Set())
  const [selectedFolder, setSelectedFolder] = useState<string | null>(null)
  const [movingFolderNoteId, setMovingFolderNoteId] = useState<string | null>(null)
  const [expandedFolders, setExpandedFolders] = useState<Set<string>>(new Set())
  const [editorContext, setEditorContext] = useState<{ kind: 'collection'; id: string } | { kind: 'folder'; id: string | null } | null>(null)
  const [selected, setSelected] = useState<ShelfNote | null>(null)
  const [revisions, setRevisions] = useState<ShelfNoteRevision[] | null>(null)
  const [references, setReferences] = useState<Array<{ note_id: string; title: string; status: string }> | null>(null)
  const [backlinks, setBacklinks] = useState<Array<{ note_id: string; title: string; status: string }> | null>(null)
  const [showGraph, setShowGraph] = useState(false)
  const [editorExpanded, setEditorExpanded] = useState(false)
  const [graph, setGraph] = useState<{ nodes: Array<{ id: string; title: string; status: string; folder_id?: string }>; edges: Array<{ from: string; to: string; type: string }> } | null>(null)
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle')
  const [savedAt, setSavedAt] = useState<number | null>(null)
  const [isDirty, setIsDirty] = useState(false)
  const autoSaveTimeoutRef = useRef<number | null>(null)
  const [edit, setEdit] = useState<EditState | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [actionErr, setActionErr] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)

  // create-draft form
  const [newTitle, setNewTitle] = useState('')
  const [newBodyHtml, setNewBodyHtml] = useState('')
  const [newBodyText, setNewBodyText] = useState('')
  const [newTags, setNewTags] = useState('')
  const [newFolderId, setNewFolderId] = useState('')
  const searchRef = useRef<HTMLInputElement>(null)
  const titleRef = useRef<HTMLInputElement>(null)
  const importRef = useRef<HTMLInputElement>(null)
  const [aiResult, setAiResult] = useState<string | null>(null)
  const [aiBusy, setAiBusy] = useState(false)
  const [queued, setQueued] = useState(0)

  useEffect(() => {
    if (!collectionDialogOpen && !showAllNotesOpen) return
    const body = document.body
    const root = document.documentElement
    const previousBodyOverflow = body.style.overflow
    const previousRootOverflow = root.style.overflow
    body.style.overflow = 'hidden'
    root.style.overflow = 'hidden'
    return () => {
      body.style.overflow = previousBodyOverflow
      root.style.overflow = previousRootOverflow
    }
  }, [collectionDialogOpen, showAllNotesOpen])

  useEffect(() => {
    if (!showAllNotesOpen || !showAllPreviewNoteId) {
      setShowAllPreviewNote(null)
      return
    }
    let cancelled = false
    const listed = (allNotes ?? notes ?? []).find(note => note.note_id === showAllPreviewNoteId)
    if (listed?.body) setShowAllPreviewNote(listed)
    else setShowAllPreviewNote(null)
    void shelfNotes.get(showAllPreviewNoteId).then(result => {
      if (!cancelled) {
        if (result.ok) setShowAllPreviewNote(result.value)
        else setActionErr(errText(result.kind, 'Could not load note preview.', result.message))
      }
    })
    return () => { cancelled = true }
  }, [showAllNotesOpen, showAllPreviewNoteId, allNotes, notes])

  useEffect(() => {
    if (!collectionDialogOpen || !collectionPreviewNoteId || collectionDialogMode === 'rename') {
      setCollectionPreviewNote(null)
      return
    }
    let cancelled = false
    const listed = (allNotes ?? notes ?? []).find(note => note.note_id === collectionPreviewNoteId)
    if (listed?.body) setCollectionPreviewNote(listed)
    else setCollectionPreviewNote(null)
    void shelfNotes.get(collectionPreviewNoteId).then(result => {
      if (!cancelled) {
        if (result.ok) setCollectionPreviewNote(result.value)
        else setActionErr(errText(result.kind, 'Could not load this note preview.', result.message))
      }
    })
    return () => { cancelled = true }
  }, [collectionDialogOpen, collectionDialogMode, collectionPreviewNoteId, allNotes, notes])

  const patchEdit = useCallback((patch: Partial<EditState>) => {
    setEdit(prev => prev ? { ...prev, ...patch } : prev)
    setIsDirty(true)
  }, [])

  const loadFolders = useCallback(async () => {
    const res = await shelfNotes.listFolders({ flat: true })
    if (res.ok) {
      setFolders(res.value)
      setExpandedFolders(prev => {
        const ids = new Set(res.value.map(f => f.folder_id))
        return new Set([...prev].filter(id => ids.has(id)))
      })
    }
  }, [])

  const loadCollections = useCallback(async () => {
    const res = await shelfNotes.listCollections()
    if (res.ok) setCollections(res.value)
  }, [])

  const load = useCallback(async () => {
    setListErr(null)
    const res = await shelfNotes.list({
      status: statusFilter || undefined,
      include_archived: includeArchived,
      search: searchQuery || undefined,
      tags: filterTags.length > 0 ? filterTags : undefined,
      tags_mode: tagsMode,
      created_after: dateToUnix(dateFrom, false),
      created_before: dateToUnix(dateTo, true),
      sort: sortBy,
    })
    if (res.ok) { setNotes(res.value.items); return true }
    setListErr({ kind: res.kind,
      msg: errText(res.kind, 'Could not load shelf notes.', res.message) })
    return false
  }, [includeArchived, statusFilter, searchQuery, filterTags, tagsMode,
      dateFrom, dateTo, sortBy])

  const loadAllNotes = useCallback(async () => {
    const result = await shelfNotes.list({ include_archived: true, limit: 1000, sort: 'title' })
    if (result.ok) setAllNotes(result.value.items)
  }, [])

  useEffect(() => { void load() }, [load])
  useEffect(() => { void loadAllNotes() }, [loadAllNotes])
  useEffect(() => { void loadFolders() }, [loadFolders])
  useEffect(() => { void loadCollections() }, [loadCollections])

  // Offline sync effect is declared below refreshDetail (it uses it).
  useEffect(() => {
    if (view !== 'insights') return
    void shelfNotes.getStats().then(res => {
      if (res.ok) setStats(res.value)
      else setActionErr(errText(res.kind, 'Could not load stats.', res.message))
    })
  }, [view])

  const refreshDetail = useCallback(async (id: string) => {
    const [g, rev, refs, backs] = await Promise.all([
      shelfNotes.get(id), shelfNotes.revisions(id, true),
      shelfNotes.getReferences(id), shelfNotes.getBacklinks(id)])
    if (g.ok) {
      setSelected(g.value)
      setEdit({ title: g.value.title, bodyHtml: g.value.body ?? '',
        bodyText: stripHtml(g.value.body ?? ''),
        tags: (g.value.tags ?? []).join(', '),
        icon: g.value.icon ?? '', summary: '' })
      setIsDirty(false)
      setConflict(false)
    } else {
      setSelected(null); setEdit(null); setIsDirty(false)
      setActionErr(errText(g.kind, 'Could not load the note.', g.message))
    }
    if (rev.ok) setRevisions(rev.value)
    else setRevisions([])
    if (refs.ok) setReferences(refs.value.references)
    else setReferences([])
    if (backs.ok) setBacklinks(backs.value.backlinks)
    else setBacklinks([])
  }, [])

  // Offline: replay queued mutations + pull server state when connectivity
  // returns; keep the queued-count badge fresh. Server→client sync never
  // clobbers unsaved edits — a dirty open note just gets a notice.
  useEffect(() => {
    const refresh = () => void offline.outboxCount().then(setQueued)
    const sync = async () => {
      const n = await flushOutbox()
      setQueued(n)
      const fresh = await syncDown()
      if (fresh) {
        setNotes(fresh)
        if (selected && !isDirty) {
          const srv = fresh.find(x => x.note_id === selected.note_id)
          if (srv && srv.updated_at !== selected.updated_at) {
            await refreshDetail(selected.note_id)
          }
        } else if (selected && isDirty) {
          const srv = fresh.find(x => x.note_id === selected.note_id)
          if (srv && srv.updated_at !== selected.updated_at) {
            setActionErr('This note was updated elsewhere — save now to '
              + 'keep your version, or reload to discard yours.')
          }
        }
      } else if (n === 0) {
        void load()
      }
    }
    refresh()
    window.addEventListener('online', sync)
    const t = window.setInterval(refresh, 15000)
    const t2 = window.setInterval(() => { void sync() }, 60000)
    return () => { window.removeEventListener('online', sync);
      clearInterval(t); clearInterval(t2) }
  }, [load, selected?.note_id, selected?.updated_at, isDirty, refreshDetail])

  const select = useCallback(async (n: ShelfNote, preserveContext = false) => {
    setNotice(null); setActionErr(null); setConflict(false)
    if (!preserveContext) setEditorContext({ kind: 'folder', id: n.folder_id ?? null })
    setSelected(n); setEdit(null); setIsDirty(false)
    setRevisions(null); setReferences(null); setBacklinks(null)
    setShowGraph(false); setGraph(null)
    await refreshDetail(n.note_id)
  }, [refreshDetail])

  const openCollection = useCallback(async (collection: ShelfCollection) => {
    setNotice(null)
    setActionErr(null)
    setConflict(false)
    if (collection.notes.length === 0) {
      setActionErr('This collection has no notes to open.')
      return
    }

    // Set the editor context before fetching the note. The editor and its
    // collection sidebar then mount together instead of racing the detail load.
    setEditorContext({ kind: 'collection', id: collection.collection_id })
    setEditorExpanded(true)
    setRevisions(null)
    setReferences(null)
    setBacklinks(null)
    setShowGraph(false)
    setGraph(null)

    const firstId = collection.notes[0].note_id
    const cached = [...(allNotes ?? []), ...(notes ?? [])]
      .find(note => note.note_id === firstId)
    if (cached) {
      setSelected(cached)
      setEdit(null)
      setIsDirty(false)
    } else {
      setSelected(null)
      setEdit(null)
      setIsDirty(false)
    }

    // Always load the canonical note by id. The shelf list may be filtered,
    // paginated, or stale, while collection membership is authoritative.
    const result = await shelfNotes.get(firstId)
    if (!result.ok) {
      setSelected(null)
      setEdit(null)
      setActionErr(errText(result.kind, 'Could not open the first note in this collection.', result.message))
      return
    }
    await select(result.value, true)
  }, [allNotes, notes, select])

  const createCollection = async () => {
    const name = collectionName.trim()
    if (!name || collectionSelection.size === 0) return
    setBusy('collection-create'); setActionErr(null)
    const res = await shelfNotes.createCollection(name, [...collectionSelection])
    setBusy(null)
    if (!res.ok) { setActionErr(errText(res.kind, 'Could not create collection.', res.message)); return }
    await loadCollections()
    setCollectionName(''); setCollectionSelection(new Set()); setCollectionDialogOpen(false)
    setNotice(`Collection “${res.value.name}” created.`)
  }

  const openCollectionDialog = (collection: ShelfCollection, mode: 'edit' | 'rename') => {
    setCollectionDialogMode(mode)
    setEditingCollectionId(collection.collection_id)
    setCollectionName(collection.name)
    setCollectionSelection(new Set(collection.notes.map(note => note.note_id)))
    setCollectionPreviewNoteId(collection.notes[0]?.note_id ?? null)
    if (mode === 'edit') setCollectionExpandedFolders(new Set(folders.map(folder => folder.folder_id)))
    setCollectionDialogOpen(true)
  }

  const saveCollectionChanges = async () => {
    const name = collectionName.trim()
    if (!name) return
    if (collectionDialogMode === 'create') { await createCollection(); return }
    if (!editingCollectionId) return
    const payload = collectionDialogMode === 'rename'
      ? { name }
      : { name, note_ids: [...collectionSelection] }
    setBusy('collection-update'); setActionErr(null)
    const res = await shelfNotes.updateCollection(editingCollectionId, payload)
    setBusy(null)
    if (!res.ok) { setActionErr(errText(res.kind, 'Could not update collection.', res.message)); return }
    await loadCollections()
    setCollectionDialogOpen(false)
    setEditingCollectionId(null)
    setNotice(collectionDialogMode === 'rename' ? 'Collection renamed.' : 'Collection updated.')
  }

  const selectInContext = async (noteId: string) => {
    if (isDirty && selected && saveStatus !== 'saving') {
      const saved = await doSave(true)
      if (!saved) return
    }
    await openNoteId(noteId, true)
  }

  const contextualNotes = useMemo(() => {
    if (!editorContext || !selected) return [] as Array<{ note_id: string; title: string; folder_id?: string | null; body?: string | null }>
    if (editorContext.kind === 'collection') {
      const collection = collections.find(item => item.collection_id === editorContext.id)
      return (collection?.notes ?? []).map(member => ({ note_id: member.note_id, title: member.title,
        folder_id: member.folder_id, body: member.body }))
    }
    return (allNotes ?? notes ?? []).filter(note => (note.folder_id ?? null) === editorContext.id)
      .sort((left, right) => left.title.localeCompare(right.title))
      .map(note => ({ note_id: note.note_id, title: note.title, folder_id: note.folder_id, body: note.body }))
  }, [editorContext, selected, collections, notes, allNotes])

  // Open a note by id even when it isn't in the current filtered list
  // (backlinks, graph nodes, wiki-links can point anywhere).
  const openNoteId = useCallback(async (id: string, preserveContext = false) => {
    const found = notes?.find(n => n.note_id === id)
    if (found) { await select(found, preserveContext); return }
    const res = await shelfNotes.get(id)
    if (res.ok) {
      setNotice(null); setActionErr(null); setConflict(false)
      if (!preserveContext) setEditorContext({ kind: 'folder', id: res.value.folder_id ?? null })
      setSelected(res.value); setEdit(null); setIsDirty(false)
      setRevisions(null); setReferences(null); setBacklinks(null)
      setShowGraph(false); setGraph(null)
      await refreshDetail(id)
    } else {
      setActionErr(errText(res.kind, 'Could not open that note.', res.message))
    }
  }, [notes, select, refreshDetail])

  const openNoteByTitle = useCallback(async (title: string) => {
    const t = title.trim().toLowerCase()
    const found = notes?.find(n => n.title.toLowerCase() === t)
    if (found) { void select(found); return }
    const res = await shelfNotes.list({ search: title, limit: 20 })
    if (res.ok) {
      const exact = res.value.items.find(n => n.title.toLowerCase() === t)
      if (exact) { void openNoteId(exact.note_id); return }
    }
    setActionErr(`No note titled “${title}” — create it first, then link.`)
  }, [notes, select, openNoteId])

  const run = useCallback(async (key: string,
      fn: () => Promise<ApiResult<unknown>>, okMsg: string,
      refreshId?: string) => {
    setBusy(key); setNotice(null); setActionErr(null); setConflict(false)
    try {
      const res = await fn()
      if (res.ok) {
        setNotice(okMsg)
        await load()
        if (refreshId) await refreshDetail(refreshId)
        return true
      } else {
        const isConflict = res.kind === 'validation' &&
          /revision/i.test(res.message ?? '')
        setConflict(isConflict)
        setActionErr(errText(res.kind, 'The action failed.', res.message))
        if (isConflict) await load()
        return false
      }
    } finally { setBusy(null) }
  }, [load, refreshDetail])

  const doCreate = async () => {
    const firstLine = (newBodyText || bodyTextLines(newBodyHtml))
      .split(/\r?\n/).map(line => line.trim()).find(Boolean) ?? ''
    const title = (newTitle.trim() || firstLine).slice(0, 500).trim()
    if (!title) {
      setActionErr('Add a title or write a first line in the note body.')
      return
    }
    setBusy('create'); setActionErr(null); setNotice(null)
    const res = await shelfNotes.create({
      title,
      body: newBodyHtml,
      tags: newTags.split(',').map(t => t.trim()).filter(Boolean),
      folder_id: newFolderId || undefined,
      icon: newIcon.trim() || undefined,
    })
    setBusy(null)
    if (!res.ok) {
      setActionErr(errText(res.kind, 'Could not create the note.', res.message))
      return
    }
    setNewTitle(''); setNewBodyHtml(''); setNewBodyText(''); setNewTags('')
    setNewFolderId(''); setNewIcon(''); setNewTemplate('')
    await load()
    await loadAllNotes()
    await loadFolders()
    await select(res.value)   // select() clears transient notices — set after
    setNotice(`Note “${res.value.title}” saved as draft.`)
  }

  const doSave = useCallback(async (manual = false) => {
    if (!selected || !edit) return false
    if (!manual) setSaveStatus('saving')
    const success = await run('save', () => saveShelfNoteRevision(selected.note_id, {
      title: edit.title.trim() || undefined,
      body: edit.bodyHtml,
      tags: edit.tags.split(',').map(t => t.trim()).filter(Boolean),
      icon: edit.icon.trim() || '',
      change_summary: edit.summary.trim() || `Shelf edit · rev ${selected.current_revision + 1}`,
      expected_revision: selected.current_revision,
    }), 'Note saved — a new revision was appended.', selected.note_id)
    if (success) {
      await Promise.all([loadAllNotes(), loadCollections()])
      setIsDirty(false)
      if (!manual) {
        setSaveStatus('saved')
        setSavedAt(Date.now() / 1000)
        setTimeout(() => setSaveStatus(s => s === 'saved' ? 'idle' : s), 2500)
      }
    } else if (!manual) {
      setSaveStatus('error')
    }
    return success
  }, [selected, edit, run, loadAllNotes, loadCollections])

  // Debounced auto-save — only fires when the editor content actually
  // differs from the last server state (isDirty), never on note open.
  useEffect(() => {
    if (autoSaveTimeoutRef.current !== null) {
      clearTimeout(autoSaveTimeoutRef.current)
      autoSaveTimeoutRef.current = null
    }
    if (!isDirty || !selected || !edit || saveStatus === 'saving') return
    autoSaveTimeoutRef.current = window.setTimeout(() => {
      void doSave(false)
    }, 2000)
    return () => {
      if (autoSaveTimeoutRef.current !== null) {
        clearTimeout(autoSaveTimeoutRef.current)
      }
    }
  }, [isDirty, edit?.bodyHtml, edit?.title, edit?.tags,
      selected?.note_id, saveStatus, doSave])

  // Keyboard shortcuts: Cmd/Ctrl+N focus new-note title, Cmd/Ctrl+S save
  // the open note, Cmd/Ctrl+F focus search. Ignored while typing in fields
  // except the save chord.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey
      if (!mod) return
      const k = e.key.toLowerCase()
      const inField = (e.target as HTMLElement)?.closest?.(
        'input, textarea, select, [contenteditable="true"]')
      if (k === 's') {
        e.preventDefault()
        if (selected && edit && !inField) void doSave(true)
        else if (selected && edit) void doSave(true)
        return
      }
      if (inField) return
      if (k === 'n') { e.preventDefault(); titleRef.current?.focus() }
      else if (k === 'f') { e.preventDefault(); searchRef.current?.focus() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selected, edit, doSave])

  // -- bulk operations ---------------------------------------------------------

  const toggleChecked = (id: string) => {
    setChecked(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }

  const [promptDlg, setPromptDlg] = useState<{
    title: string; initial?: string; submitLabel?: string
    onSubmit: (v: string) => void
  } | null>(null)

  const applyBulkTags = async (raw: string) => {
    const add = raw.split(',').map(t => t.trim()).filter(Boolean)
    if (!add.length) return
    setBusy('bulk-tags')
    for (const id of checked) {
      const n = notes?.find(x => x.note_id === id)
      if (!n) continue
      const merged = [...new Set([...(n.tags ?? []), ...add])]
      await shelfNotes.update(id, { tags: merged,
        expected_revision: n.current_revision })
    }
    setBusy(null); setChecked(new Set()); await load()
    if (selected) await refreshDetail(selected.note_id)
  }

  const bulkSetStatus = (status: ShelfNoteStatus) => {
    a.requestConfirm({
      title: `Set ${checked.size} note(s) to "${status}"?`,
      confirmLabel: 'Set status',
      run: async () => {
        setBusy('bulk-status')
        for (const id of checked) {
          const n = notes?.find(x => x.note_id === id)
          if (n && n.status !== status) {
            await shelfNotes.transition(id, status)
          }
        }
        setBusy(null); setChecked(new Set()); await load()
        if (selected) await refreshDetail(selected.note_id)
      },
    })
  }

  const bulkMoveFolder = async (folderId: string) => {
    setBusy('bulk-move')
    for (const id of checked) {
      await shelfNotes.moveNoteToFolder(id, folderId || null)
    }
    setBusy(null); setChecked(new Set()); await load()
    await loadAllNotes()
    await loadFolders()
  }

  const bulkDelete = () => {
    a.requestConfirm({
      title: `Delete ${checked.size} note(s)?`,
      detail: 'This permanently removes the notes and all revisions.',
      confirmLabel: 'Delete notes',
      destructive: true,
      run: async () => {
        setBusy('bulk-delete')
        for (const id of checked) await shelfNotes.remove(id)
        setBusy(null); setChecked(new Set())
        setSelected(null); setEdit(null); setIsDirty(false)
        await load()
        await Promise.all([loadAllNotes(), loadCollections()])
      },
    })
  }

  const exportMarkdown = async () => {
    if (!selected || !edit) return
    try {
      const md = noteToMarkdown({ title: edit.title || selected.title,
        body: edit.bodyHtml, tags: edit.tags.split(',').map(t => t.trim()).filter(Boolean) })
      const title = edit.title || selected.title
      const archive = await buildImageMarkdownArchive(md, title)
      const blob = archive
        ? new Blob([archive.bytes.slice().buffer as ArrayBuffer], { type: 'application/zip' })
        : new Blob([md], { type: 'text/markdown;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const el = document.createElement('a')
      el.href = url
      el.download = archive?.filename ?? `${title.replace(/[^\w\- ]+/g, '').trim().replace(/\s+/g, '-').toLowerCase() || 'note'}.md`
      el.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setNotice(archive ? `Downloaded Markdown and ${archive.imageCount} image(s) in ${archive.filename}.` : 'Downloaded Markdown note.')
    } catch (error) {
      setActionErr(error instanceof Error ? error.message : 'The Markdown export could not be created.')
    }
  }

  // -- import / bulk export -----------------------------------------------------

  const importFiles = async (files: FileList | null) => {
    if (!files?.length) return
    setBusy('import'); setActionErr(null)
    let ok = 0, fail = 0
    for (const f of Array.from(files)) {
      if (!/\.md$/i.test(f.name)) { fail++; continue }
      const text = await f.text()
      const { title, tags, body } = parseFrontmatter(text)
      const h1 = body.match(/^#\s+(.+)$/m)
      const noteTitle = title ?? (h1 ? h1[1].trim() : f.name.replace(/\.md$/i, ''))
      const html = markdownToHtml(body.replace(/^#\s+.+\n?/, ''))
      const res = await shelfNotes.create({
        title: noteTitle.slice(0, 500), body: html,
        tags: tags.length ? tags : undefined })
      if (res.ok) ok++; else fail++
    }
    setBusy(null)
    setNotice(`Imported ${ok} note(s)${fail ? `, ${fail} failed/skipped` : ''}.`)
    await load()
  }

  const bulkExport = async () => {
    const res = await shelfNotes.list({ limit: 1000 })
    if (!res.ok) { setActionErr('Export failed.'); return }
    const bundle = {
      schema: 'rama.v5.shelf-export/1',
      exported_at: new Date().toISOString(),
      notes: await Promise.all(res.value.items.map(async n => {
        const full = await shelfNotes.get(n.note_id)
        return full.ok ? full.value : n
      })),
    }
    const blob = new Blob([JSON.stringify(bundle, null, 2)],
      { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const el = document.createElement('a')
    el.href = url
    el.download = `shelf-export-${new Date().toISOString().slice(0, 10)}.json`
    el.click()
    URL.revokeObjectURL(url)
    setNotice(`Exported ${bundle.notes.length} note(s).`)
  }

  // -- AI assist ---------------------------------------------------------------

  const aiAssist = async (kind: 'summary' | 'tags') => {
    if (!selected || !edit) return
    setAiBusy(true); setAiResult(null)
    const text = stripHtml(edit.bodyHtml).slice(0, 12000)
    const prompt = kind === 'summary'
      ? `Summarize this note in 3-5 bullet points.\n\nTitle: ${edit.title}\n\n${text}`
      : `Suggest 3-8 comma-separated tags for this note. Reply with ONLY the tags.\n\nTitle: ${edit.title}\n\n${text}`
    try {
      const res = await fetch('/v1/chat/completions', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: 'rama', stream: false,
          messages: [{ role: 'user', content: prompt }] }),
      })
      if (!res.ok) throw new Error(`AI request failed (${res.status})`)
      const data = await res.json()
      const answer = data?.choices?.[0]?.message?.content
        ?? data?.answer ?? ''
      setAiResult(String(answer).trim() || '(empty response)')
    } catch (err) {
      // Model unavailable → honest extractive fallback so the feature
      // still produces something useful offline.
      const plain = stripHtml(edit.bodyHtml).replace(/\s+/g, ' ').trim()
      const sentences = plain.match(/[^.!?]+[.!?]+/g) ?? [plain]
      setAiResult(kind === 'summary'
        ? '(offline heuristic — model unavailable)\n' +
          sentences.slice(0, 5).map(s => `• ${s.trim()}`).join('\n')
        : '(offline heuristic — model unavailable)\n' +
          heuristicTags(edit.title + ' ' + plain).join(', '))
      void err
    } finally { setAiBusy(false) }
  }

  const doTransition = (status: ShelfNoteStatus) => {
    if (!selected) return
    const label = status === 'published' ? 'published'
      : status === 'archived' ? 'archived' : 'moved back to draft'
    void run(`transition-${status}`, () => shelfNotes.transition(
      selected.note_id, status), `Note ${label}.`, selected.note_id)
  }

  const doRestore = (rev: number) => {
    if (!selected) return
    void run(`restore-${rev}`, () => shelfNotes.restore(
      selected.note_id, rev,
      { expected_revision: selected.current_revision }),
      `Revision ${rev} restored as a new revision.`, selected.note_id)
  }

  const doPromote = () => {
    if (!selected) return
    void run('promote', () => shelfNotes.promote(selected.note_id, {}),
      'Note promoted — pinned to the current revision.', selected.note_id)
  }

  const doRevoke = () => {
    if (!selected) return
    void run('revoke', () => shelfNotes.revoke(selected.note_id),
      'Promotion revoked — the note and its history are unchanged.',
      selected.note_id)
  }

  const doDelete = () => {
    if (!selected) return
    a.requestConfirm({
      title: `Delete “${selected.title}”?`,
      detail: 'This permanently removes the note and all revisions.',
      confirmLabel: 'Delete note',
      destructive: true,
      run: () => {
        void run('delete', () => shelfNotes.remove(selected.note_id),
          'Note deleted.')
          .then(() => {
            setSelected(null); setEdit(null); setIsDirty(false); setRevisions(null)
            void loadAllNotes(); void loadCollections()
          })
      },
    })
  }

  // -- folders ---------------------------------------------------------------

  const childrenOf = useMemo(() => {
    const m = new Map<string | null, ShelfFolder[]>()
    for (const f of folders) {
      const key = f.parent_id ?? null
      const arr = m.get(key) ?? []
      arr.push(f)
      m.set(key, arr)
    }
    for (const arr of m.values()) arr.sort((x, y) => x.name.localeCompare(y.name))
    return m
  }, [folders])

  const rootFolders = useMemo(() => childrenOf.get(null) ?? [], [childrenOf])

  // ids of selectedFolder + all descendants (folder filter is subtree-wide)
  const folderSubtree = useMemo(() => {
    if (!selectedFolder) return null
    const ids = new Set<string>([selectedFolder])
    let grew = true
    while (grew) {
      grew = false
      for (const f of folders) {
        if (f.parent_id && ids.has(f.parent_id) && !ids.has(f.folder_id)) {
          ids.add(f.folder_id); grew = true
        }
      }
    }
    return ids
  }, [selectedFolder, folders])

  const toggleFolder = (id: string) => {
    setExpandedFolders(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }

  const [folderEdit, setFolderEdit] = useState<{
    mode: 'create' | 'rename'; parentId: string | null
    folderId?: string; name: string
  } | null>(null)

  const commitFolderEdit = async () => {
    const fe = folderEdit
    if (!fe) return
    const name = fe.name.trim()
    setFolderEdit(null)
    if (!name) return
    if (fe.mode === 'create') {
      const res = await shelfNotes.createFolder(name,
        fe.parentId ?? undefined)
      if (res.ok) {
        if (fe.parentId) setExpandedFolders(prev =>
          new Set(prev).add(fe.parentId!))
        await loadFolders()
      } else {
        setActionErr(errText(res.kind, 'Could not create folder.', res.message))
      }
    } else if (fe.folderId) {
      const res = await shelfNotes.updateFolder(fe.folderId, name)
      if (res.ok) await loadFolders()
      else setActionErr(errText(res.kind, 'Could not rename folder.', res.message))
    }
  }

  const doCreateFolder = (parentId: string | null) => {
    setFolderEdit({ mode: 'create', parentId, name: '' })
  }

  const doRenameFolder = (f: ShelfFolder) => {
    setFolderEdit({ mode: 'rename', parentId: null,
      folderId: f.folder_id, name: f.name })
  }

  const doDeleteFolder = (f: ShelfFolder) => {
    a.requestConfirm({
      title: `Delete folder “${f.name}”?`,
      detail: 'Notes inside move back to the root level — nothing is deleted.',
      confirmLabel: 'Delete folder',
      destructive: true,
      run: () => {
        void run(`folder-del-${f.folder_id}`, () => shelfNotes.deleteFolder(
          f.folder_id), 'Folder deleted — its notes moved to root.')
          .then(ok => {
            if (ok) {
              if (selectedFolder === f.folder_id) setSelectedFolder(null)
              void loadFolders()
            }
          })
      },
    })
  }

  const moveNote = async (note: ShelfNote, folderId: string | null,
                          sortOrder?: number) => {
    const res = await shelfNotes.moveNoteToFolder(note.note_id, folderId,
      sortOrder ?? note.sort_order ?? 0)
    if (res.ok) {
      await load()
      await loadAllNotes()
      if (selected?.note_id === note.note_id) await refreshDetail(note.note_id)
    } else {
      setActionErr(errText(res.kind, 'Could not move the note.', res.message))
    }
  }

  const moveShowAllNoteToFolder = async (note: ShelfNote, folderId: string | null) => {
    if ((note.folder_id ?? null) === folderId || movingFolderNoteId) return
    const previousFolderId = note.folder_id ?? null
    const updateFolder = (item: ShelfNote, nextFolder: string | null) =>
      item.note_id === note.note_id ? { ...item, folder_id: nextFolder, sort_order: 0 } : item
    setMovingFolderNoteId(note.note_id)
    setNotice(null)
    setActionErr(null)
    setNotes(current => current?.map(item => updateFolder(item, folderId)) ?? current)
    setAllNotes(current => current?.map(item => updateFolder(item, folderId)) ?? current)
    setShowAllPreviewNote(current => current?.note_id === note.note_id
      ? { ...current, folder_id: folderId, sort_order: 0 } : current)
    setSelected(current => current?.note_id === note.note_id
      ? { ...current, folder_id: folderId, sort_order: 0 } : current)
    const result = await shelfNotes.moveNoteToFolder(note.note_id, folderId, 0)
    setMovingFolderNoteId(null)
    if (!result.ok) {
      setNotes(current => current?.map(item => updateFolder(item, previousFolderId)) ?? current)
      setAllNotes(current => current?.map(item => updateFolder(item, previousFolderId)) ?? current)
      setShowAllPreviewNote(current => current?.note_id === note.note_id
        ? { ...current, folder_id: previousFolderId } : current)
      setSelected(current => current?.note_id === note.note_id
        ? { ...current, folder_id: previousFolderId } : current)
      setActionErr(errText(result.kind, 'Could not move the note.', result.message))
      return
    }
    setShowAllPreviewNote(current => current?.note_id === note.note_id
      ? { ...current, ...result.value, body: current.body } : current)
    setSelected(current => current?.note_id === note.note_id
      ? { ...current, ...result.value, body: current.body } : current)
    setNotice(folderId
      ? `Moved “${note.title}” to ${folders.find(folder => folder.folder_id === folderId)?.name ?? 'folder'}.`
      : `Moved “${note.title}” to No folder.`)
    await Promise.all([load(), loadAllNotes()])
  }

  const moveSelectedShowAllNotes = async (folderId: string | null) => {
    if (!showAllNotesSelection.size || movingFolderNoteId) return
    setBusy('show-all-folder-move')
    let failures = 0
    for (const id of showAllNotesSelection) {
      const result = await shelfNotes.moveNoteToFolder(id, folderId, 0)
      if (!result.ok) failures++
    }
    setBusy(null)
    setShowAllNotesSelection(new Set())
    await Promise.all([load(), loadAllNotes()])
    if (failures) setActionErr(`Could not move ${failures} selected note(s).`)
    else setNotice(`Moved selected notes to ${folderId ? folders.find(folder => folder.folder_id === folderId)?.name ?? 'folder' : 'No folder'}.`)
  }

  // manual ordering: swap sort_order with the adjacent note in view
  const reorder = async (note: ShelfNote, dir: -1 | 1) => {
    const idx = visible.findIndex(n => n.note_id === note.note_id)
    const other = visible[idx + dir]
    if (!other || !selectedFolder) return
    const aOrder = note.sort_order ?? idx
    const bOrder = other.sort_order ?? (idx + dir)
    setBusy('reorder')
    const r1 = await shelfNotes.moveNoteToFolder(note.note_id,
      selectedFolder, bOrder)
    const r2 = r1.ok ? await shelfNotes.moveNoteToFolder(other.note_id,
      selectedFolder, aOrder) : r1
    setBusy(null)
    if (r2.ok) await load()
    else setActionErr(errText(r2.kind, 'Could not reorder notes.', r2.message))
  }

  // -- search presets ---------------------------------------------------------

  const currentPreset = (): SearchPreset => ({
    name: '', search: searchQuery, tags: filterTags.join(', '),
    tagsMode, dateFrom, dateTo, sort: sortBy, status: statusFilter,
  })

  const applyPreset = (p: SearchPreset) => {
    setSearchQuery(p.search)
    setFilterTags(p.tags.split(',').map(t => t.trim()).filter(Boolean))
    setTagsMode(p.tagsMode)
    setDateFrom(p.dateFrom)
    setDateTo(p.dateTo)
    setSortBy(p.sort)
    setStatusFilter(p.status)
  }

  const savePresetAs = (name: string) => {
    const next = [...presets.filter(p => p.name !== name),
      { ...currentPreset(), name }]
    setPresets(next); savePresets(next)
  }

  const savePreset = () => {
    setPromptDlg({
      title: 'Preset name:', submitLabel: 'Save preset',
      onSubmit: v => savePresetAs(v.trim()) })
  }

  const deletePreset = (name: string) => {
    const next = presets.filter(p => p.name !== name)
    setPresets(next); savePresets(next)
  }

  // -- graph ------------------------------------------------------------------

  useEffect(() => {
    if (!showGraph || graph) return
    void shelfNotes.getGraph().then(res => {
      if (res.ok) setGraph(res.value)
      else setActionErr(errText(res.kind, 'Could not load the note graph.', res.message))
    })
  }, [showGraph, graph])

  const flatFolders = useMemo(() => {
    const depth = (f: ShelfFolder): number => {
      let d = 0, cur = f
      const byId = new Map(folders.map(x => [x.folder_id, x]))
      while (cur.parent_id && byId.has(cur.parent_id) && d < 20) {
        cur = byId.get(cur.parent_id)!; d++
      }
      return d
    }
    return [...folders].sort((x, y) =>
      depth(x) - depth(y) || x.name.localeCompare(y.name))
  }, [folders])

  const visible = useMemo(() => {
    const filtered = notes ?? []
    const scoped = folderSubtree
      ? filtered.filter(n => n.folder_id && folderSubtree.has(n.folder_id))
      : filtered
    if (sortBy === 'manual' && selectedFolder) {
      return [...scoped].sort((x, y) =>
        (x.sort_order ?? 0) - (y.sort_order ?? 0) ||
        y.updated_at - x.updated_at)
    }
    return scoped
  }, [notes, folderSubtree, selectedFolder, sortBy])
  const archivedCount = useMemo(() =>
    (notes ?? []).filter(n => n.status === 'archived').length, [notes])
  const activeFilterCount = Number(filterTags.length > 0) + Number(tagsMode === 'and') +
    Number(!!statusFilter) + Number(!!dateFrom) + Number(!!dateTo) +
    Number(includeArchived) + Number(sortBy !== 'updated')

  const toggleCollectionNote = (noteId: string) => setCollectionSelection(current => {
    const next = new Set(current)
    if (next.has(noteId)) next.delete(noteId); else next.add(noteId)
    return next
  })
  const collectionNotes = allNotes ?? notes ?? []
  const showAllVisible = collectionNotes.filter(note => {
    const query = showAllNotesQuery.trim().toLocaleLowerCase()
    const matchesQuery = !query || note.title.toLocaleLowerCase().includes(query)
      || (note.body ?? '').replace(/<[^>]*>/g, ' ').toLocaleLowerCase().includes(query)
    const matchesFolder = showAllFolderFilter === '__root__'
      ? !note.folder_id : !showAllFolderFilter || note.folder_id === showAllFolderFilter
    return matchesQuery && matchesFolder && (!showAllStatusFilter || note.status === showAllStatusFilter)
  }).sort((left, right) => showAllSort === 'title'
    ? left.title.localeCompare(right.title)
    : showAllSort === 'created'
      ? right.created_at - left.created_at
      : right.updated_at - left.updated_at)
  const renderCollectionFolder = (folder: ShelfFolder, depth = 0): ReactNode => {
    const isOpen = collectionExpandedFolders.has(folder.folder_id)
    const folderNotes = collectionNotes.filter(note => note.folder_id === folder.folder_id)
    const childFolders = childrenOf.get(folder.folder_id) ?? []
    return <div className="shelf-collection-folder" key={folder.folder_id}>
      <button type="button" className="shelf-collection-folder-toggle"
        style={{ paddingLeft: 8 + depth * 16 }}
        aria-expanded={isOpen}
        onClick={() => setCollectionExpandedFolders(current => {
          const next = new Set(current)
          if (next.has(folder.folder_id)) next.delete(folder.folder_id); else next.add(folder.folder_id)
          return next
        })}>{isOpen ? '▾' : '▸'} {folder.name}</button>
      {isOpen && <div className="shelf-collection-folder-contents">
        {folderNotes.map(note => <div className={`shelf-collection-choice${collectionPreviewNoteId === note.note_id ? ' is-previewed' : ''}`} key={note.note_id}>
          <input type="checkbox" checked={collectionSelection.has(note.note_id)}
            onChange={() => toggleCollectionNote(note.note_id)} />
          <button type="button" className="shelf-collection-choice-preview" onClick={() => setCollectionPreviewNoteId(note.note_id)}
            aria-label={`Preview ${note.title}`} aria-pressed={collectionPreviewNoteId === note.note_id}>
            <strong>{note.title}</strong><small>{note.body?.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').slice(0, 100) || note.status}</small>
          </button>
        </div>)}
        {childFolders.map(child => renderCollectionFolder(child, depth + 1))}
      </div>}
    </div>
  }

  return <div className={`page sources-page${editorExpanded ? ' shelf-editor-workspace-mode' : ''}`}>
    <section className="shelf-welcome-banner" aria-label="Rama Shelf introduction">
      <div className="shelf-welcome-heading">
        <h1><span aria-hidden="true">✦</span> Rama’s Shelf</h1>
        <p>Knowledge, notes, Personal context, Insights and You.</p>
      </div>
      <div className="shelf-welcome-quotes">
        <blockquote>“The self is infinite. And Rama affirms. And so we bring to you Rama’s Shelf, so you are allowed enough space for your Self.”</blockquote>
        <blockquote>“Knowledge is the purest Grace.”</blockquote>
        <cite>— Ran Northiam</cite>
      </div>
      <div className="shelf-welcome-actions">
        <div className="shelf-welcome-action-buttons">
        <input ref={importRef} type="file" accept=".md,text/markdown" multiple
          style={{ display: 'none' }}
          onChange={e => { void importFiles(e.target.files); e.target.value = '' }} />
        <button className="btn" disabled={busy === 'import'}
          onClick={() => importRef.current?.click()}
          title="Import Markdown / Obsidian-export .md files">
          {busy === 'import' ? 'Importing…' : 'Import'}</button>
        <button className="btn" onClick={() => void bulkExport()}
          title="Download all notes as a JSON file">Export all as JSON</button>
        <button className="btn" onClick={() => void load()}
          disabled={busy === 'refresh'}>
          {busy === 'refresh' ? 'Refreshing…' : <><span aria-hidden="true">↻</span> Refresh</>}
        </button>
        </div>
      </div>
    </section>

    {queued > 0 && <div className="notice" role="status">
      Offline — {queued} change(s) queued, will sync when you reconnect.
      {' '}<button className="text-button" onClick={() => void flushOutbox()
        .then(n => { setQueued(n); if (n === 0) void load() })}>Sync now</button>
    </div>}
    {listErr && <div className="notice error" role="alert">
      {listErr.msg}{' '}
      <button className="text-button" onClick={() => void load()}>Retry</button>
    </div>}
    {notice && <div className="notice" role="status">{notice}</div>}
    {actionErr && <div className="notice error" role="alert">
      {actionErr}
      {conflict && selected &&
        <>{' '}<button className="text-button"
          onClick={() => void refreshDetail(selected.note_id)}>
          Reload latest</button></>}
    </div>}

    <div className="src-tabs shelf-view-tabs" role="tablist" aria-label="Shelf views">
      <button role="tab" aria-selected={view === 'notes'}
        className={view === 'notes' ? 'active' : ''}
        onClick={() => setView('notes')}>Knowledge notes</button>
      <button role="tab" aria-selected={view === 'context'}
        className={view === 'context' ? 'active' : ''}
        onClick={() => setView('context')}>Personal context</button>
      <button role="tab" aria-selected={view === 'insights'}
        className={view === 'insights' ? 'active' : ''}
        onClick={() => setView('insights')}>Insights</button>
    </div>

    {view === 'insights' && (
      <section className="sources-grid" style={{ gridTemplateColumns: '1fr' }}>
        <div className="sources-detail-panel">
          <h2 className="panel-title-sm">Shelf statistics</h2>
          {!stats && <p className="muted">Loading…</p>}
          {stats && <>
            <dl className="src-meta">
              <dt>Total notes</dt><dd>{stats.total}</dd>
              <dt>Drafts</dt><dd>{stats.by_status.draft ?? 0}</dd>
              <dt>Published</dt><dd>{stats.by_status.published ?? 0}</dd>
              <dt>Archived</dt><dd>{stats.by_status.archived ?? 0}</dd>
              <dt>Revisions</dt><dd>{stats.revisions_total}</dd>
              <dt>Promoted</dt><dd>{stats.promoted_active}</dd>
            </dl>
            <h3 className="panel-title-sm">Top tags</h3>
            {stats.top_tags.length === 0
              ? <p className="muted">No tags yet.</p>
              : <ul className="src-snap-list">
                  {stats.top_tags.map(t => <li key={t.tag}>
                    <TagChips tags={[t.tag]} />
                    <span className="muted"> × {t.count}</span>
                  </li>)}
                </ul>}
            <h3 className="panel-title-sm">Created — last 30 days</h3>
            <div className="shelf-activity">
              {stats.created_last_30d.map(d => {
                const max = Math.max(1, ...stats.created_last_30d.map(x => x.count))
                return <div key={d.day} className="shelf-activity-bar"
                  title={`${d.day}: ${d.count} note(s)`}>
                  <div style={{ height: `${Math.max(4, (d.count / max) * 100)}%` }} />
                </div>
              })}
            </div>
            <p className="muted" style={{ fontSize: 12 }}>
              {stats.created_last_30d.reduce((s, d) => s + d.count, 0)}
              {' '}notes created in the last 30 days.
            </p>
          </>}
        </div>
      </section>
    )}

    {view === 'context' ? <PersonalContextPanel /> : view === 'notes' ? <section className="sources-grid shelf-workspace">

      <div className="shelf-search-filter">
        <div className="shelf-search-row">
        <input
          className="input"
          placeholder="Search title or body…  (⌘F)"
          ref={searchRef}
          value={searchQuery}
          onChange={e => setSearchQuery(e.target.value)}
          aria-label="Search notes"
        />
        <button type="button" className="icon-btn shelf-filter-toggle"
          aria-label={`${filtersOpen ? 'Hide' : 'Show'} search filters${activeFilterCount ? ` (${activeFilterCount} active)` : ''}`}
          aria-expanded={filtersOpen} title={filtersOpen ? 'Hide search filters' : 'Show search filters'}
          onClick={() => setFiltersOpen(open => !open)}>
          {activeFilterCount > 0 && <span className="shelf-filter-count">{activeFilterCount}</span>}
          <Icon name="chevron-down" size={16} className={filtersOpen ? 'is-open' : ''} />
        </button>
        </div>
        {filtersOpen && <div className="shelf-filters shelf-filter-options">
        <div className="shelf-tag-filters" style={{ marginTop: 8 }}>
          <select
            className="input"
            value={tagsMode}
            onChange={e => setTagsMode(e.target.value as 'and' | 'or')}
            style={{ width: 'auto', marginRight: 8 }}
            aria-label="Tag match mode"
          >
            <option value="or">Any tag (OR)</option>
            <option value="and">All tags (AND)</option>
          </select>
          <input
            className="input"
            placeholder="Filter by tags (comma separated)"
            value={filterTags.join(', ')}
            onChange={e => setFilterTags(e.target.value.split(',').map(t => t.trim()).filter(Boolean))}
            aria-label="Filter tags"
            style={{ flex: 1 }}
          />
        </div>
        <div className="shelf-tag-filters" style={{ marginTop: 8 }}>
          <select className="input" value={statusFilter}
            onChange={e => setStatusFilter(e.target.value)}
            style={{ width: 'auto', marginRight: 8 }}
            aria-label="Status filter">
            <option value="">Any status</option>
            <option value="draft">Draft</option>
            <option value="published">Published</option>
            <option value="archived">Archived</option>
          </select>
          <select className="input" value={sortBy}
            onChange={e => setSortBy(e.target.value as SortMode)}
            style={{ width: 'auto' }}
            aria-label="Sort notes">
            <option value="updated">Sort: recently updated</option>
            <option value="created">Sort: recently created</option>
            <option value="title">Sort: title A–Z</option>
            <option value="manual">Sort: manual order</option>
          </select>
        </div>
        <div className="shelf-tag-filters" style={{ marginTop: 8 }}>
          <label className="muted" style={{ fontSize: 12 }}>
            From{' '}
            <input type="date" className="input" value={dateFrom}
              onChange={e => setDateFrom(e.target.value)}
              aria-label="Created after" style={{ width: 'auto' }} />
          </label>
          <label className="muted" style={{ fontSize: 12, marginLeft: 8 }}>
            To{' '}
            <input type="date" className="input" value={dateTo}
              onChange={e => setDateTo(e.target.value)}
              aria-label="Created before" style={{ width: 'auto' }} />
          </label>
        </div>
        <label className="src-vis-row" style={{ marginTop: 8 }}>
          <input type="checkbox" checked={includeArchived}
            onChange={e => setIncludeArchived(e.target.checked)} />
          {' '}Include archived{archivedCount ? ` (${archivedCount})` : ''}
        </label>
        {presets.length > 0 &&
          <div className="shelf-tag-filters" style={{ marginTop: 8 }}>
            <select className="input" value=""
              onChange={e => {
                const p = presets.find(x => x.name === e.target.value)
                if (p) applyPreset(p)
              }}
              style={{ flex: 1 }} aria-label="Search presets">
              <option value="">Saved searches…</option>
              {presets.map(p => <option key={p.name} value={p.name}>
                {p.name}</option>)}
            </select>
            <button type="button" className="text-button"
              onClick={savePreset}>Save current</button>
            <button type="button" className="text-button"
              onClick={() => {
                const p = presets[presets.length - 1]
                if (p) deletePreset(p.name)
              }}>Delete last</button>
          </div>}
        {presets.length === 0 &&
          <button type="button" className="text-button"
            style={{ marginTop: 8 }} onClick={savePreset}>
            ☆ Save current search as preset</button>}
        </div>}
      </div>
      <div className="shelf-layout-items">
        <div className="sources-list-panel shelf-folders">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
            <h3 className="panel-title-sm" style={{ margin: 0 }}>Folders</h3>
            <button type="button" className="text-button" onClick={() => void doCreateFolder(null)}>+ New folder</button>
          </div>
          <ul className="src-list" style={{ marginBottom: 8 }}>
            <li>
              <button type="button"
                className={`src-item ${selectedFolder === null ? 'active' : ''}`}
                onClick={() => setSelectedFolder(null)}>
                <span className="src-item-name">All Notes</span>
              </button>
            </li>
            {folderEdit?.mode === 'create' && (
              <li className="shelf-folder-new">
                <input className="input" autoFocus
                  placeholder="Folder name…"
                  value={folderEdit.name}
                  onChange={e => setFolderEdit(fe =>
                    fe ? { ...fe, name: e.target.value } : fe)}
                  onKeyDown={e => {
                    if (e.key === 'Enter') { e.preventDefault(); void commitFolderEdit() }
                    if (e.key === 'Escape') setFolderEdit(null)
                  }}
                  onBlur={() => void commitFolderEdit()}
                  aria-label="New folder name" />
              </li>
            )}
            {rootFolders.map(f => (
              <FolderNode key={f.folder_id} folder={f}
                childrenOf={childrenOf} depth={0} selectedId={selectedFolder}
                expanded={expandedFolders} busy={!!busy}
                onToggle={toggleFolder} onSelect={setSelectedFolder}
                onNewSub={f2 => doCreateFolder(f2.folder_id)}
                onRename={doRenameFolder} onDelete={doDeleteFolder}
                editing={folderEdit?.mode === 'rename' &&
                  folderEdit.folderId === f.folder_id}
                editValue={folderEdit?.name}
                onEditValue={v => setFolderEdit(fe =>
                  fe ? { ...fe, name: v } : fe)}
                onEditCommit={() => void commitFolderEdit()}
                onEditCancel={() => setFolderEdit(null)} />
            ))}
          </ul>
        </div>

        <div className="sources-list-panel shelf-notes-pane">
          <div className="shelf-notes-pane-header">
            <h3 className="panel-title-sm">Notes</h3>
            <div className="shelf-notes-header-actions">
              <button type="button" className="text-button"
                onClick={() => titleRef.current?.focus()}>New note</button>
              <button type="button" className="text-button"
                onClick={() => { setShowAllNotesSelection(new Set()); setShowAllNotesQuery(''); setShowAllPreviewNoteId(collectionNotes[0]?.note_id ?? null); setShowAllNotesOpen(true) }}>Show all</button>
            </div>
          </div>
    {notes === null && !listErr && <p className="muted">Loading notes…</p>}
    {notes !== null && visible.length === 0 && !listErr &&
      <div className="empty-inline"><strong>No notes yet.</strong>
        <span>Create a draft above — nothing is published until you say so.</span></div>}

    {checked.size > 0 && (
      <div className="shelf-bulkbar">
        <strong>{checked.size} selected</strong>
        <button type="button" className="text-button" disabled={!!busy}
          onClick={() => setPromptDlg({
            title: 'Tags to add (comma separated)',
            submitLabel: 'Add tags',
            onSubmit: v => void applyBulkTags(v) })}>+ tags</button>
        <select className="input" value="" disabled={!!busy}
          onChange={e => { if (e.target.value) void bulkSetStatus(e.target.value as ShelfNoteStatus) }}
          aria-label="Bulk set status" style={{ width: 'auto' }}>
          <option value="">Set status…</option>
          <option value="draft">draft</option>
          <option value="published">published</option>
          <option value="archived">archived</option>
        </select>
        <select className="input" value="" disabled={!!busy}
          onChange={e => { if (e.target.value !== '') void bulkMoveFolder(e.target.value === '__root__' ? '' : e.target.value) }}
          aria-label="Bulk move to folder" style={{ width: 'auto' }}>
          <option value="">Move to…</option>
          <option value="__root__">No folder</option>
          {flatFolders.map(f =>
            <option key={f.folder_id} value={f.folder_id}>
              {'— '.repeat(folderDepth(f, folders))}{f.name}
            </option>)}
        </select>
        <button type="button" className="text-button" disabled={!!busy}
          onClick={bulkDelete}>Delete</button>
        <button type="button" className="text-button"
          onClick={() => setChecked(new Set())}>Clear</button>
      </div>
    )}

    <ul className="src-list shelf-notes-list">
      {visible.map((n, idx) => <li key={n.note_id}>
        <div style={{ display: 'flex', alignItems: 'stretch' }}>
          <input type="checkbox" checked={checked.has(n.note_id)}
            onChange={() => toggleChecked(n.note_id)}
            aria-label={`Select ${n.title}`}
            style={{ alignSelf: 'center', margin: '0 6px' }} />
          {sortBy === 'manual' && selectedFolder && (
            <span style={{ display: 'flex', flexDirection: 'column' }}>
              <button type="button" className="text-button"
                disabled={busy === 'reorder' || idx === 0}
                onClick={() => void reorder(n, -1)}
                aria-label="Move up" style={{ padding: '0 4px', lineHeight: 1 }}>▲</button>
              <button type="button" className="text-button"
                disabled={busy === 'reorder' || idx === visible.length - 1}
                onClick={() => void reorder(n, 1)}
                aria-label="Move down" style={{ padding: '0 4px', lineHeight: 1 }}>▼</button>
            </span>)}
          <button type="button"
            className={`src-item ${selected?.note_id === n.note_id ? 'active' : ''}`}
            style={{ flex: 1 }}
            onClick={() => void select(n)}>
            <span className="src-item-name">
              {n.icon ? <span className="shelf-note-icon">{n.icon}</span> : null}
              {n.title}</span>
            <span className="src-item-meta">
              {n.scope} · rev {n.current_revision}
              {n.promotion?.status === 'active' ? ' · promoted' : ''}
            </span>
            <TagChips tags={n.tags} />
            <span className="src-item-status">{statusBadge(n.status)}</span>
          </button>
        </div>
      </li>)}
    </ul>
        </div>

      </div>

      <div className="sources-list-panel shelf-create-note-panel">
        <div className="shelf-notes-pane-header">
          <h2 className="panel-title-sm">New note</h2>
        </div>
        <form className="src-register shelf-create-note-form"
          onSubmit={e => { e.preventDefault(); void doCreate() }}>
          <button className="btn primary" type="submit"
            disabled={busy === 'create'} style={{ marginBottom: 8 }}>
            {busy === 'create' ? 'Saving…' : 'Save draft'}</button>
          <div style={{ display: 'flex', gap: 8 }}>
            <input className="input" placeholder="Optional title — defaults to first line"
              ref={titleRef}
              value={newTitle} onChange={e => setNewTitle(e.target.value)}
              aria-label="Note title" maxLength={500} style={{ flex: 1 }} />
            <input className="input" placeholder="icon" maxLength={8}
              value={newIcon} onChange={e => setNewIcon(e.target.value)}
              aria-label="Note icon" title="Note icon (emoji)"
              style={{ width: 56 }} />
          </div>
          <select className="input" value={newTemplate}
            onChange={e => {
              setNewTemplate(e.target.value)
              const t = NOTE_TEMPLATES.find(x => x.name === e.target.value)
              if (t) {
                setNewBodyHtml(t.body)
                setNewBodyText(bodyTextLines(t.body))
                setNewTags(t.tags)
              }
            }}
            aria-label="Template" style={{ marginTop: 8 }}>
            <option value="">Template: blank</option>
            {NOTE_TEMPLATES.slice(1).map(t =>
              <option key={t.name} value={t.name}>{t.name}</option>)}
          </select>
          <RichTextEditor
            collapsibleToolbar
            content={newBodyHtml}
            onChange={(html, text) => { setNewBodyHtml(html); setNewBodyText(text) }}
            onWikiLink={t => void openNoteByTitle(t)}
            placeholder="Write your note here..."
          />
          <input className="input" placeholder="Tags (comma separated)"
            value={newTags} onChange={e => setNewTags(e.target.value)}
            aria-label="Note tags" style={{ marginTop: 8 }} />
          {flatFolders.length > 0 &&
            <select className="input" value={newFolderId}
              onChange={e => setNewFolderId(e.target.value)}
              aria-label="Folder" style={{ marginTop: 8 }}>
              <option value="">No folder</option>
              {flatFolders.map(f =>
                <option key={f.folder_id} value={f.folder_id}>
                  {'— '.repeat(folderDepth(f, folders))}{f.name}
                </option>)}
            </select>}
        </form>
      </div>

      <div className="sources-list-panel shelf-collections-panel">
        <div className="shelf-collections-create">
          <div>
            <span className="eyebrow">Organize your notes</span>
            <h2 className="panel-title-sm" id="shelf-collections-title">My collections</h2>
            <p className="muted">Group notes into focused workspaces and open a collection to move between its notes.</p>
          </div>
          <button type="button" className="btn shelf-new-collection-trigger"
            onClick={() => { setCollectionDialogMode('create'); setEditingCollectionId(null); setCollectionName(''); setCollectionSelection(new Set()); setCollectionPreviewNoteId(null); setCollectionDialogOpen(true) }}>
            + New collection
          </button>
        </div>
        <section className="shelf-collections-section" aria-label="Saved collections">
          <h3 className="panel-title-sm">Collections</h3>
          {collections.length === 0
            ? <p className="muted shelf-collections-empty">Collections you create will appear here.</p>
            : <div className="shelf-collections-list">{collections.map(collection => <article className="shelf-collection-card" key={collection.collection_id}>
              <header><h4>{collection.name}</h4>
                <button type="button" className="text-button shelf-collection-open-button"
                  disabled={collection.notes.length === 0}
                  onClick={() => void openCollection(collection)}
                  aria-label={`Open ${collection.name} in Editor`}>
                  Open in Editor <Icon name="arrow-right" size={14} />
                </button>
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger asChild>
                    <button type="button" className="shelf-folder-menu-trigger shelf-collection-menu-trigger"
                      aria-label={`Options for ${collection.name}`} title="Collection options">
                      <Icon name="more" size={17} />
                    </button>
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content className="menu-pop shelf-folder-menu shelf-collection-menu" align="end" sideOffset={5}
                      aria-label={`${collection.name} options`}>
                      <DropdownMenu.Item onSelect={() => openCollectionDialog(collection, 'rename')}>
                        <Icon name="edit" size={15} /><span>Rename</span>
                      </DropdownMenu.Item>
                      <DropdownMenu.Separator className="menu-sep" />
                      <DropdownMenu.Item onSelect={() => openCollectionDialog(collection, 'edit')}>
                        <Icon name="edit" size={15} /><span>Make changes to collection</span>
                      </DropdownMenu.Item>
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>
              </header>
              <div className="shelf-collection-card-notes">
                {collection.notes.length === 0 && <p className="muted">No notes remain in this collection.</p>}
                {collection.notes.map(note => <button type="button" className="shelf-collection-note-card"
                  key={note.note_id} onClick={() => void openNoteId(note.note_id)}>
                  <strong>{note.icon ? `${note.icon} ` : ''}{note.title}</strong>
                  <span>{note.body?.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').slice(0, 120) || note.status}</span>
                </button>)}
              </div>
            </article>)}</div>}
        </section>
      </div>

      {showAllNotesOpen && createPortal(<div className="shelf-collection-dialog-backdrop shelf-all-notes-backdrop" role="presentation"
        onMouseDown={event => { if (event.target === event.currentTarget) setShowAllNotesOpen(false) }}>
        <section className="shelf-collection-dialog shelf-all-notes-dialog" role="dialog" aria-modal="true" aria-labelledby="shelf-all-notes-title">
          <header><div><span className="eyebrow">Shelf</span><h2 id="shelf-all-notes-title">All notes</h2></div>
            <button type="button" className="icon-btn" aria-label="Close" onClick={() => setShowAllNotesOpen(false)}>×</button></header>
          <div className="shelf-all-notes-controls">
            <input className="input" type="search" value={showAllNotesQuery}
              onChange={event => setShowAllNotesQuery(event.target.value)}
              placeholder="Search all notes…" aria-label="Search all notes" />
            <select className="input" value={showAllFolderFilter} onChange={event => setShowAllFolderFilter(event.target.value)} aria-label="Filter notes by folder">
              <option value="">All folders</option><option value="__root__">No folder</option>
              {flatFolders.map(folder => <option key={folder.folder_id} value={folder.folder_id}>{'— '.repeat(folderDepth(folder, folders))}{folder.name}</option>)}
            </select>
            <select className="input" value={showAllStatusFilter} onChange={event => setShowAllStatusFilter(event.target.value)} aria-label="Filter notes by status">
              <option value="">All statuses</option><option value="draft">Draft</option><option value="published">Published</option><option value="archived">Archived</option>
            </select>
            <select className="input" value={showAllSort} onChange={event => setShowAllSort(event.target.value as typeof showAllSort)} aria-label="Sort notes">
              <option value="updated">Recently updated</option><option value="created">Recently created</option><option value="title">Title</option>
            </select>
            <button type="button" className="btn" onClick={() => setShowAllNotesSelection(new Set(showAllVisible.map(note => note.note_id)))}>Select all shown</button>
            <button type="button" className="btn" onClick={() => setShowAllNotesSelection(new Set())}>Clear selection</button>
            <select className="input" value="" disabled={!showAllNotesSelection.size || !!busy}
              onChange={event => { if (event.target.value) void moveSelectedShowAllNotes(event.target.value === '__root__' ? null : event.target.value) }}
              aria-label="Move selected notes to folder">
              <option value="">Move selected to…</option><option value="__root__">No folder</option>
              {flatFolders.map(folder => <option key={folder.folder_id} value={folder.folder_id}>{'— '.repeat(folderDepth(folder, folders))}{folder.name}</option>)}
            </select>
            <button type="button" className="btn danger" disabled={!showAllNotesSelection.size || !!busy}
              onClick={() => a.requestConfirm({
                title: `Delete ${showAllNotesSelection.size} note(s)?`,
                detail: 'This permanently removes the notes and all revisions.',
                confirmLabel: 'Delete notes', destructive: true,
                run: async () => {
                  setBusy('bulk-delete')
                  for (const id of showAllNotesSelection) await shelfNotes.remove(id)
                  setBusy(null); setShowAllNotesSelection(new Set()); setShowAllNotesOpen(false)
                  if (selected && showAllNotesSelection.has(selected.note_id)) { setSelected(null); setEdit(null); setIsDirty(false) }
                  await load()
                  await Promise.all([loadAllNotes(), loadCollections()])
                },
              })}>Delete selected</button>
          </div>
          <div className="shelf-all-notes-workspace">
            <div className="shelf-all-notes-list">
              {showAllVisible.map(note => <div className={`shelf-all-note-row${showAllPreviewNoteId === note.note_id ? ' is-active' : ''}`} key={note.note_id}>
                <input type="checkbox" checked={showAllNotesSelection.has(note.note_id)}
                  onChange={() => setShowAllNotesSelection(current => {
                    const next = new Set(current)
                    if (next.has(note.note_id)) next.delete(note.note_id); else next.add(note.note_id)
                    return next
                  })} aria-label={`Select ${note.title}`} />
                <button type="button" className="shelf-all-note-select"
                  onClick={() => setShowAllPreviewNoteId(note.note_id)} aria-pressed={showAllPreviewNoteId === note.note_id}>
                  <strong>{note.title}</strong><span>{note.scope} · {note.status} · rev {note.current_revision}</span>
                  <small>{note.body?.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').slice(0, 180) || 'Click to preview this note.'}</small>
                </button>
                <ShelfFolderPicker noteTitle={note.title} folderId={note.folder_id} folders={flatFolders}
                  disabled={movingFolderNoteId === note.note_id || !!busy}
                  onMove={folderId => void moveShowAllNoteToFolder(note, folderId)} />
                {movingFolderNoteId === note.note_id && <span className="shelf-note-folder-saving" role="status">Saving…</span>}
              </div>)}
              {showAllVisible.length === 0 && <p className="muted">No notes match this search.</p>}
            </div>
            <aside className="shelf-all-notes-preview" aria-label="Note preview">
              {(() => {
                const note = collectionNotes.find(item => item.note_id === showAllPreviewNoteId)
                const fullNote = showAllPreviewNote?.note_id === showAllPreviewNoteId ? showAllPreviewNote : null
                return note ? <>
                  <header><strong>{note.title}</strong><span>{note.status}</span></header>
                  {fullNote ? <RichTextEditor key={`show-all-preview-${note.note_id}`} canvasOnly readOnly defaultPreview
                    content={fullNote.body ?? ''} onChange={() => undefined} editorLabel={`Preview of ${note.title}`} />
                    : <div className="shelf-collection-preview-empty"><strong>Loading preview…</strong><span className="muted">Fetching the full note.</span></div>}
                </> : <div className="shelf-collection-preview-empty">
                  <strong>Select a note.</strong><span className="muted">Click a note title to preview it here.</span>
                </div>
              })()}
            </aside>
          </div>
          <footer className="shelf-all-notes-footer"><span className="muted">{showAllNotesSelection.size} selected · {showAllVisible.length} shown of {collectionNotes.length}</span>
            <div className="shelf-all-notes-footer-actions">
              <button type="button" className="btn primary" disabled={!showAllPreviewNoteId || !showAllPreviewNote}
                onClick={async () => {
                  if (!showAllPreviewNoteId) return
                  await openNoteId(showAllPreviewNoteId)
                  setShowAllNotesOpen(false)
                  setEditorExpanded(true)
                }}>
                Open in Editor <Icon name="arrow-right" size={14} />
              </button>
              <button type="button" className="btn" onClick={() => setShowAllNotesOpen(false)}>Done</button>
            </div>
          </footer>
        </section>
      </div>, document.body)}

      {collectionDialogOpen && <div className="shelf-collection-dialog-backdrop" role="presentation"
        onMouseDown={event => { if (event.target === event.currentTarget) setCollectionDialogOpen(false) }}>
        <section className="shelf-collection-dialog" role="dialog" aria-modal="true" aria-labelledby="shelf-collection-dialog-title">
          <header><div><span className="eyebrow">Shelf</span><h2 id="shelf-collection-dialog-title">
            {collectionDialogMode === 'create' ? 'New collection' : collectionDialogMode === 'rename' ? 'Rename collection' : 'Make changes to collection'}
          </h2></div>
            <button type="button" className="icon-btn" aria-label="Close" onClick={() => setCollectionDialogOpen(false)}>×</button></header>
          <label className="shelf-collection-name">Collection name
            <input className="input" autoFocus maxLength={200} value={collectionName}
              onChange={event => setCollectionName(event.target.value)} placeholder="Name this collection" />
          </label>
          {collectionDialogMode !== 'rename' && <div className="shelf-collection-browser">
            {rootFolders.map(folder => renderCollectionFolder(folder))}
            <div className="shelf-collection-folder">
              <strong className="shelf-collection-root-label">Uncategorized notes</strong>
              {collectionNotes.filter(note => !note.folder_id).map(note => <div className={`shelf-collection-choice${collectionPreviewNoteId === note.note_id ? ' is-previewed' : ''}`} key={note.note_id}>
                <input type="checkbox" checked={collectionSelection.has(note.note_id)}
                  onChange={() => toggleCollectionNote(note.note_id)} />
                <button type="button" className="shelf-collection-choice-preview" onClick={() => setCollectionPreviewNoteId(note.note_id)}
                  aria-label={`Preview ${note.title}`} aria-pressed={collectionPreviewNoteId === note.note_id}>
                  <strong>{note.title}</strong><small>{note.body?.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').slice(0, 100) || note.status}</small>
                </button>
              </div>)}
            </div>
            {collectionNotes.length === 0 && <p className="muted">No notes are available to add.</p>}
          </div>}
          {collectionDialogMode !== 'rename' && <aside className="shelf-collection-selection-preview" aria-label="Selected note preview">
            {(() => {
              const note = collectionNotes.find(item => item.note_id === collectionPreviewNoteId)
              const fullNote = collectionPreviewNote?.note_id === collectionPreviewNoteId
                ? collectionPreviewNote : null
              return note && fullNote ? <>
                <header><strong>{note.title}</strong><span className="muted">Preview</span></header>
                <RichTextEditor key={`collection-preview-${note.note_id}`} canvasOnly
                  readOnly defaultPreview content={fullNote.body ?? ''} onChange={() => undefined}
                  editorLabel={`Preview of ${note.title}`} />
              </> : note ? <div className="shelf-collection-preview-empty">
                <strong>Loading preview…</strong>
                <span className="muted">Fetching the full note content.</span>
              </div> : <div className="shelf-collection-preview-empty">
                <strong>Choose a note to preview it.</strong>
                <span className="muted">Click a note’s title or text. Use its checkbox to add or remove it from the collection.</span>
              </div>
            })()}
          </aside>}
          <footer>{collectionDialogMode !== 'rename' && <span className="muted">{collectionSelection.size} note(s) selected</span>}
            <button type="button" className="btn primary"
              disabled={!collectionName.trim() || (collectionDialogMode === 'create' && collectionSelection.size === 0) || busy === 'collection-create' || busy === 'collection-update'}
              onClick={() => void saveCollectionChanges()}>
              {busy === 'collection-create' ? 'Creating…' : busy === 'collection-update' ? 'Saving…' : collectionDialogMode === 'create' ? 'Create Collection' : collectionDialogMode === 'rename' ? 'Save name' : 'Save changes'}
            </button>
          </footer>
        </section>
      </div>}

      <div className={`sources-detail-panel${editorExpanded ? ' shelf-detail-expanded' : ''}`}>
        {!selected && <div className="empty-inline"><strong>Select a note.</strong>
          <span>Edit, transition, review revisions and manage promotion here.</span></div>}
        {selected && edit && <>
          <div className="src-detail-head shelf-edit-heading">
            <h2 className="panel-title-sm">{selected.title}</h2>
            {statusBadge(selected.status)}
          </div>
          {selected.status === 'archived'
            ? <>
                <p className="muted">Archived notes are read-only — restore the note to edit it.</p>
                <RichTextEditor key={selected.note_id} defaultPreview readOnly
                  content={selected.body ?? ''} onChange={() => undefined} />
              </>
            : <>
              <div className="shelf-edit-fields">
                <input className="input" value={edit.title}
                  onChange={e => patchEdit({ title: e.target.value })}
                  aria-label="Edit title" style={{ flex: 1 }} />
                <input className="input" value={edit.icon} maxLength={8}
                  onChange={e => patchEdit({ icon: e.target.value })}
                  aria-label="Edit icon" title="Note icon (emoji)"
                  placeholder="icon" style={{ width: 64 }} />
              </div>
              <RichTextEditor
                key={selected.note_id} defaultPreview
                content={edit.bodyHtml}
                expanded={editorExpanded}
                onToggleExpand={() => setEditorExpanded(value => !value)}
                onSave={() => void doSave(true)}
                saving={busy === 'save' || saveStatus === 'saving'}
                onChange={(html, text) => patchEdit({ bodyHtml: html, bodyText: text })}
                onWikiLink={t => void openNoteByTitle(t)}
                contextTitle={editorContext?.kind === 'collection'
                  ? collections.find(item => item.collection_id === editorContext.id)?.name ?? 'Collection'
                  : editorContext?.id ? folders.find(folder => folder.folder_id === editorContext.id)?.name ?? 'Folder'
                    : 'Uncategorized notes'}
                contextItems={editorExpanded ? contextualNotes : undefined}
                activeContextNoteId={selected.note_id}
                onContextSelect={noteId => void selectInContext(noteId)}
                placeholder="Edit your note..."
              />
              <input className="input" value={edit.tags}
                placeholder="Tags (comma separated)"
                onChange={e => patchEdit({ tags: e.target.value })}
                aria-label="Edit tags" style={{ marginTop: 8 }} />
              <input className="input" value={edit.summary}
                placeholder="Version label (optional)"
                onChange={e => patchEdit({ summary: e.target.value })}
                aria-label="Change summary" style={{ marginTop: 8 }} />
              <div className="src-actions shelf-primary-save">
                <button className="btn primary" disabled={busy === 'save' || saveStatus === 'saving'}
                  onClick={() => void doSave(true)}>
                  {busy === 'save' ? 'Saving…' : 'Save now'}</button>
              </div>
            </>}

          <details className="shelf-note-more" open={!!aiResult || !!conflict}>
            <summary>
              <span>More note details</span>
              <Icon name="chevron-down" size={16} />
            </summary>
            <div className="shelf-note-more-content">
              {aiResult && (
                <div className="notice" style={{ marginBottom: 12, whiteSpace: 'pre-wrap' }}>
                  <strong>AI result:</strong> {aiResult}
                  <button type="button" className="text-button" style={{ marginLeft: 8 }}
                    onClick={() => setAiResult(null)}>Dismiss</button>
                </div>
              )}
              {conflict && (
                <div className="notice error" style={{ marginBottom: 12 }}>
                  <strong>Edit conflict:</strong> Someone else edited this note while you were working.
                  <button className="text-button" style={{ marginLeft: 8 }}
                    onClick={() => void refreshDetail(selected.note_id)}>
                    Reload latest & discard your changes
                  </button>
                </div>
              )}
              <div className="src-detail-head">
                <h3 className="panel-title-sm">{selected.title}</h3>
                {statusBadge(selected.status)}
              </div>
              <dl className="src-meta">
                <dt>Status</dt><dd>{selected.status}</dd>
                <dt>Revision</dt><dd>rev {selected.current_revision}</dd>
                <dt>Origin</dt><dd>{selected.origin}</dd>
                <dt>Scope</dt><dd>{selected.scope}</dd>
                <dt>Tags</dt><dd><TagChips tags={selected.tags} /></dd>
                <dt>Folder</dt><dd>
                  <select className="input" value={selected.folder_id ?? ''}
                    onChange={e => void moveNote(selected, e.target.value || null)}
                    aria-label="Move to folder" style={{ width: 'auto' }}>
                    <option value="">No folder</option>
                    {flatFolders.map(f =>
                      <option key={f.folder_id} value={f.folder_id}>
                        {'— '.repeat(folderDepth(f, folders))}{f.name}
                      </option>)}
                  </select>
                </dd>
                <dt>Updated</dt><dd>{fmtTime(selected.updated_at)}</dd>
                {selected.promotion && <>
                  <dt>Promotion</dt>
                  <dd>{selected.promotion.status}
                    {selected.promotion.stale ? ' (stale — note edited since promotion)' : ''}
                  </dd></>}
              </dl>
              <div className="src-actions" style={{ flexWrap: 'wrap' }}>
                <button className="btn" onClick={() => {
                  setShowGraph(!showGraph)
                  if (showGraph) { setGraph(null) }
                }}>
                  {showGraph ? 'Hide graph' : 'Show graph'}
                </button>
                <button className="btn" disabled={revisions === null}
                  onClick={() => {
                    const blob = new Blob([JSON.stringify({ schema: 'rama.v5.shelf-note/1',
                      exported_at: new Date().toISOString(), note: selected,
                      revisions }, null, 2)], { type: 'application/json' })
                    const url = URL.createObjectURL(blob)
                    const a = document.createElement('a'); a.href = url
                    a.download = `rama-shelf-${selected.note_id}.json`; a.click()
                    URL.revokeObjectURL(url)
                  }}>Export note + revisions</button>
                <button className="btn" onClick={exportMarkdown}
                  title="Download as Markdown">Export .md</button>
                <button className="btn" onClick={() => window.print()}
                  title="Print-friendly view">Print</button>
                {selected.status === 'draft' &&
                  <button className="btn" disabled={!!busy}
                    onClick={() => doTransition('published')}>Publish</button>}
                {selected.status === 'published' &&
                  <button className="btn" disabled={!!busy}
                    onClick={() => doTransition('draft')}>Unpublish → draft</button>}
                {selected.status !== 'archived' &&
                  <button className="btn" disabled={!!busy}
                    onClick={() => doTransition('archived')}>Archive</button>}
                {selected.status === 'archived' && <>
                  <button className="btn" disabled={!!busy}
                    onClick={() => doTransition('published')}>Restore → published</button>
                  <button className="btn" disabled={!!busy}
                    onClick={() => doTransition('draft')}>Restore → draft</button>
                </>}
                {selected.promotion?.status === 'active'
                  ? <button className="btn" disabled={!!busy}
                      onClick={doRevoke}>Revoke promotion</button>
                  : selected.status !== 'archived' &&
                    <button className="btn" disabled={!!busy}
                      onClick={doPromote}>Promote</button>}
                <button className="btn" disabled={!!busy}
                  onClick={doDelete}>Delete</button>
                <button className="btn" disabled={aiBusy}
                  onClick={() => void aiAssist('summary')}>AI summary</button>
                <button className="btn" disabled={aiBusy}
                  onClick={() => void aiAssist('tags')}>AI tags</button>
              </div>
              <div className="shelf-save-status muted" style={{ fontSize: 12 }}>
                {saveStatus === 'saving' && 'Saving…'}
                {saveStatus === 'saved' && savedAt && `Saved · ${fmtClock(savedAt)}`}
                {saveStatus === 'error' && 'Auto-save failed — use Save now to retry.'}
                {saveStatus === 'idle' &&
                  (isDirty ? 'Unsaved changes…' : `Auto-save enabled · revision ${selected.current_revision}`)}
              </div>
              <RevisionList note={selected} revisions={revisions}
                busy={!!busy} onRestore={doRestore} />

              <NoteCollabPanel
                note={selected}
                canWrite={selected.owner_id === null ||
                  selected.owner_id === st.user?.user_id}
                onChanged={() => void refreshDetail(selected.note_id)}
                onError={setActionErr} />

              {(references && references.length > 0 || backlinks && backlinks.length > 0) && (
                <div style={{ marginTop: 16 }}>
                  <h3 className="panel-title-sm">References</h3>
                  {references && references.length > 0 && (
                    <div style={{ marginBottom: 12 }}>
                      <p className="muted" style={{ fontSize: 12, marginBottom: 4 }}>Links to {references.length} note(s):</p>
                      <ul className="src-snap-list">
                        {references.map(ref => (
                          <li key={ref.note_id}>
                            <button type="button" className="text-button" onClick={() => void openNoteId(ref.note_id)}>
                              {ref.title} ({ref.status})
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {backlinks && backlinks.length > 0 && (
                    <div>
                      <p className="muted" style={{ fontSize: 12, marginBottom: 4 }}>Referenced by {backlinks.length} note(s):</p>
                      <ul className="src-snap-list">
                        {backlinks.map(ref => (
                          <li key={ref.note_id}>
                            <button type="button" className="text-button" onClick={() => void openNoteId(ref.note_id)}>
                              {ref.title} ({ref.status})
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {showGraph && (
                <div style={{ marginTop: 16 }}>
                  <h3 className="panel-title-sm">Note Graph</h3>
                  {!graph && <p className="muted">Loading graph…</p>}
                  {graph && (graph.nodes.length === 0
                    ? <p className="muted">No notes yet — the graph appears once
                        notes exist. Use [[note-title]] to link notes.</p>
                    : <Suspense fallback={<p className="muted">Loading graph renderer…</p>}><CytoscapeGraph
                        nodes={graph.nodes.map(n => ({
                          id: n.id, label: n.title, group: n.status }))}
                        edges={graph.edges.map(e => ({
                          source: e.from, target: e.to, label: e.type }))}
                        onNodeClick={id => void openNoteId(id)} /></Suspense>)}
                  <p className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                    Click a node to open the note. Edges are [[wiki-links]].
                  </p>
                </div>
              )}
            </div>
          </details>

        </>}
      </div>
    </section> : null}

    {promptDlg && (
      <PromptDialog
        title={promptDlg.title}
        initialValue={promptDlg.initial}
        submitLabel={promptDlg.submitLabel}
        onSubmit={promptDlg.onSubmit}
        onClose={() => setPromptDlg(null)} />
    )}
  </div>
}

function folderDepth(f: ShelfFolder, all: ShelfFolder[]): number {
  const byId = new Map(all.map(x => [x.folder_id, x]))
  let d = 0, cur = f
  while (cur.parent_id && byId.has(cur.parent_id) && d < 20) {
    cur = byId.get(cur.parent_id)!
    d++
  }
  return d
}

function ShelfFolderPicker({ noteTitle, folderId, folders, disabled, onMove }: {
  noteTitle: string
  folderId: string | null | undefined
  folders: ShelfFolder[]
  disabled?: boolean
  onMove: (folderId: string | null) => void
}) {
  const selectedFolder = folders.find(folder => folder.folder_id === folderId)
  return <DropdownMenu.Root>
    <DropdownMenu.Trigger asChild>
      <button type="button" className="shelf-note-folder-pill" aria-label={`Folder for ${noteTitle}`} disabled={disabled}>
        <span>{selectedFolder?.name ?? 'No folder'}</span><Icon name="chevron-down" size={14} />
      </button>
    </DropdownMenu.Trigger>
    <DropdownMenu.Portal>
      <DropdownMenu.Content className="shelf-folder-picker-content" align="start" sideOffset={5}>
        <DropdownMenu.RadioGroup value={folderId ?? '__root__'} onValueChange={value => onMove(value === '__root__' ? null : value)}>
          <DropdownMenu.RadioItem className="shelf-folder-picker-item" value="__root__">No folder</DropdownMenu.RadioItem>
          {folders.map(folder => <DropdownMenu.RadioItem className="shelf-folder-picker-item" key={folder.folder_id} value={folder.folder_id}>
            {'— '.repeat(folderDepth(folder, folders))}{folder.name}
          </DropdownMenu.RadioItem>)}
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu.Portal>
  </DropdownMenu.Root>
}

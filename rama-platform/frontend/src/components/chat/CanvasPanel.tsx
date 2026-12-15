import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent as ReactFormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  useSyncExternalStore,
} from 'react'
import { createPortal } from 'react-dom'
import { useVirtualizer } from '@tanstack/react-virtual'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import type { Artifact } from '../../types'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import {
  MAX_WIDTH,
  MIN_WIDTH,
  diffLines, diffHunks, applyHunkSelection,
  diffStats,
  exportPayload,
  isArtifactPinnedToWorkspace,
  normalizeThreadId,
  parseFence,
  selectActiveThreadItems,
  selectThreadItems,
  syncState,
  unwrapFence,
  versionOf,
  type CanvasItem,
  type CanvasMode,
} from '../../lib/chat/canvas'
import { copyText } from '../../lib/chat/clipboard'
import { announce } from '../../lib/chat/announcer'
import { useFocusTrap } from '../../lib/useFocusTrap'
import { clockTime } from '../../lib/chat/time'
import { useCanvasHost } from '../../lib/chat/canvas-host'
import { createDraftStorage, useLocalDrafts } from '../../hooks/useLocalDrafts'
import Icon, { type IconName } from '../common/Icon'
import RichTextEditor from '../shelf/RichTextEditor'
import { useCanvasWorkspace } from '../../hooks/useCanvasWorkspace'
import { useDiffLines } from '../../lib/chat/useDiffLines'
import { api } from '../../lib/api/client'
import {
  saveShelfNoteRevision,
  shelfNotes,
  type ShelfFolder,
  type ShelfNote,
} from '../../lib/shelf/notes'
import { markdownToHtml } from '../../lib/shelf/markdown'
import { buildImageMarkdownArchive } from '../../lib/images/inlineImages'
import { resolveContextRefs } from '../../lib/chat/contextRefs'
import { downloadBytes, exportImage } from '../../lib/export/exporters'
import { runExport, type ExportOutcome, type ExportProgress } from '../../lib/export/exportJob'
import { DEFAULT_PRESET_ID, PRESETS } from '../../lib/export/presets'
import type { LocalExportFormat } from '../../lib/export/build'
import { requestPandocExport, PandocUnavailableError, type PandocTarget } from '../../lib/export/pandoc'
import { appendToDocument, chartMarkdown, subscribeDocumentInsert } from '../../lib/export/fromSelection'
import { buildExportArtifact, type ExportRecord } from '../../lib/artifacts/exportArtifact'
import { documentRasterizer } from './exportRasterizer'
import ExportPreflight from './ExportPreflight'
import './export-preflight.css'
import { activeJobs, cancelJob, clearFinishedJobs, enqueueJob, listJobs, subscribeJobs } from '../../lib/artifacts/jobQueue'
import {
  ArtifactPreview, artifactIconFor, artifactKindLabel,
  artifactLanguageFor, prefetchArtifact,
} from './artifactRegistry'
import { AdvancedDiff, CodeEditorField, MathPreview } from './artifact-renderers'
import ErrorBoundary from './ErrorBoundary'
import './fences'
import './canvas.css'

const COMPACT_BELOW = 520
const DRAFT_DEBOUNCE_MS = 600
const LIBRARY_WIDTH_KEY = 'rama.canvas.savedArtifactsWidth'
const MIN_LIBRARY_WIDTH = 140
const MAX_LIBRARY_WIDTH = 420
const clampLibraryWidth = (width: number) => Math.min(MAX_LIBRARY_WIDTH, Math.max(MIN_LIBRARY_WIDTH, width))
const WORKSPACE_WIDTH_KEY = 'rama.canvas.workspaceWidth'
const MIN_WORKSPACE_WIDTH = 128
const MAX_WORKSPACE_WIDTH = 360
const MIN_CENTER_WIDTH = 220
const clampWorkspaceWidth = (width: number) =>
  Math.min(MAX_WORKSPACE_WIDTH, Math.max(MIN_WORKSPACE_WIDTH, width))

function readLibraryWidth(): number {
  try {
    const saved = Number(window.localStorage.getItem(LIBRARY_WIDTH_KEY))
    return Number.isFinite(saved) && saved > 0 ? clampLibraryWidth(saved) : 230
  } catch {
    return 230
  }
}

function readWorkspaceWidth(): number {
  try {
    const saved = Number(window.localStorage.getItem(WORKSPACE_WIDTH_KEY))
    return Number.isFinite(saved) && saved > 0 ? clampWorkspaceWidth(saved) : 190
  } catch {
    return 190
  }
}

const MODES: { id: CanvasMode; label: string; icon: IconName }[] = [
  { id: 'preview', label: 'Preview', icon: 'panel' },
  { id: 'edit', label: 'Edit', icon: 'edit' },
  { id: 'versions', label: 'Versions', icon: 'refresh' },
  { id: 'compare', label: 'Compare', icon: 'branch' },
]

interface ShelfNoteDialogState {
  title: string
  tags: string
  folderId: string
  folders: ShelfFolder[]
  tagOptions: string[]
  loading: boolean
  saving: boolean
  error: string | null
}

function SaveToShelfDialog({
  state,
  onChange,
  onSubmit,
  onClose,
}: {
  state: ShelfNoteDialogState
  onChange: (patch: Partial<ShelfNoteDialogState>) => void
  onSubmit: (event: ReactFormEvent<HTMLFormElement>) => void
  onClose: () => void
}) {
  const ref = useFocusTrap<HTMLDivElement>({ onEscape: onClose })
  const folderById = new Map(state.folders.map(folder => [folder.folder_id, folder]))
  const folderLabel = (folder: ShelfFolder) => {
    let depth = 0
    let parentId = folder.parent_id
    const seen = new Set<string>([folder.folder_id])
    while (parentId && !seen.has(parentId)) {
      seen.add(parentId)
      const parent = folderById.get(parentId)
      if (!parent) break
      depth += 1
      parentId = parent.parent_id
    }
    return `${'— '.repeat(depth)}${folder.name}`
  }
  const addTag = (tag: string) => {
    const tags = state.tags.split(',').map(value => value.trim()).filter(Boolean)
    if (!tags.some(value => value.toLowerCase() === tag.toLowerCase())) tags.push(tag)
    onChange({ tags: tags.join(', ') })
  }

  return createPortal(
    <div
      className="dialog-overlay"
      role="presentation"
      onMouseDown={event => { if (event.target === event.currentTarget && !state.saving) onClose() }}
    >
      <div
        ref={ref}
        className="dialog-card cv-shelf-note-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="cv-shelf-note-title"
      >
        <header className="dialog-head">
          <h2 id="cv-shelf-note-title">Save to Shelf as a note</h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close" disabled={state.saving}>
            <Icon name="close" />
          </button>
        </header>
        <form className="cv-shelf-note-form" onSubmit={onSubmit}>
          <label>
            Note title
            <input
              className="input"
              value={state.title}
              onChange={event => onChange({ title: event.target.value })}
              maxLength={500}
              autoFocus
              required
              aria-label="Note title"
            />
          </label>
          <label>
            Tags
            <input
              className="input"
              value={state.tags}
              onChange={event => onChange({ tags: event.target.value })}
              list="cv-shelf-note-tag-options"
              placeholder="Add tags separated by commas"
              aria-label="Note tags"
            />
            <datalist id="cv-shelf-note-tag-options">
              {state.tagOptions.map(tag => <option key={tag} value={tag} />)}
            </datalist>
          </label>
          {state.tagOptions.length > 0 && (
            <div className="cv-shelf-note-tag-suggestions" aria-label="Suggested tags">
              {state.tagOptions.slice(0, 12).map(tag => (
                <button key={tag} type="button" onClick={() => addTag(tag)}>{tag}</button>
              ))}
            </div>
          )}
          <label>
            Folder
            <select
              className="input"
              value={state.folderId}
              onChange={event => onChange({ folderId: event.target.value })}
              aria-label="Destination folder"
            >
              <option value="">Shelf root (no folder)</option>
              {state.folders.map(folder => (
                <option key={folder.folder_id} value={folder.folder_id}>{folderLabel(folder)}</option>
              ))}
            </select>
          </label>
          {state.loading && <p className="cv-shelf-note-hint" role="status">Loading Shelf folders and tags…</p>}
          {state.error && <p className="cv-shelf-note-error" role="alert">{state.error}</p>}
          <div className="cv-shelf-note-actions">
            <button type="button" className="btn" onClick={onClose} disabled={state.saving}>Cancel</button>
            <button type="submit" className="btn primary" disabled={state.saving || !state.title.trim()}>
              {state.saving ? 'Saving…' : 'Save note'}
            </button>
          </div>
        </form>
      </div>
    </div>,
    document.body,
  )
}

function isEditableTarget(target: EventTarget | null): boolean {
  return target instanceof HTMLElement &&
    target.closest('.cm-editor, textarea, input, select, [contenteditable="true"], .tiptap') !== null
}

function VersionList({
  item,
  selected,
  onSelect,
}: {
  item: CanvasItem
  selected: number | null
  onSelect: (version: number) => void
}) {
  const versions = versionOf(item)

  return (
    <div className="cv-version-list">
      {versions.slice().reverse().map(version => (
        <button
          key={version.n}
          type="button"
          className={`cv-version${selected === version.n ? ' is-selected' : ''}`}
          onClick={() => onSelect(version.n)}
          aria-pressed={selected === version.n}
        >
          <span className="cv-version-icon">
            <Icon name={version.label === 'Current' ? 'check' : 'refresh'} size={16} />
          </span>
          <span className="cv-version-copy">
            <strong>{version.label}</strong>
            <small>{clockTime(version.savedAt)}</small>
          </span>
          {version.label === 'Current' && <span className="cv-current">Current</span>}
        </button>
      ))}
    </div>
  )
}

function CompareView({ before, after, language }: { before: string; after: string; language?: string }) {
  const lines = useDiffLines(before, after)
  const stats = useMemo(() => diffStats(lines), [lines])

  if (language && language !== 'text' && language !== 'markdown' && language !== 'md') {
    return <div className="cv-diff-monaco"><AdvancedDiff before={before} after={after} language={language} /></div>
  }

  return (
    <div className="cv-diff">
      <div className="cv-diff-summary">
        <span className="cv-added">+{stats.added} added</span>
        <span className="cv-removed">−{stats.removed} removed</span>
        <span>{stats.unchanged} unchanged</span>
      </div>
      <div className="cv-diff-lines" role="list" aria-label="Version differences">
        {lines.map((line, index) => (
          <div
            key={`${line.type}-${index}`}
            role="group"
            className={`cv-diff-line ${line.type}`}
          >
            <span className="cv-diff-sign" aria-hidden="true">
              {line.type === 'add' ? '+' : line.type === 'remove' ? '−' : ' '}
            </span>
            <span className="cv-diff-number">{line.oldLine ?? ''}</span>
            <span className="cv-diff-number">{line.newLine ?? ''}</span>
            <code>{line.text || ' '}</code>
          </div>
        ))}
      </div>
    </div>
  )
}

const STARTER_TEMPLATES: { label: string; icon: IconName; prompt: string }[] = [
  { label: 'Pitch deck', icon: 'star', prompt: 'Create a pitch deck artifact: problem, solution, market, traction, ask. Use a document artifact with clear sections.' },
  { label: 'Lesson plan', icon: 'edit', prompt: 'Create a lesson plan artifact: objectives, agenda, activities, assessment, homework.' },
  { label: 'Landing page', icon: 'link', prompt: 'Create a landing page as an HTML artifact: hero, features, social proof, CTA. Single self-contained HTML file.' },
  { label: 'Flowchart', icon: 'branch', prompt: 'Create a Mermaid flowchart artifact for the process I describe next.' },
  { label: 'Data table', icon: 'bookmark', prompt: 'Create a dataset artifact: a markdown table with realistic sample data I can pivot.' },
]

export default function CanvasPanel({ onClose }: { onClose?: () => void }) {
  const app = useAppActions()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId, artifacts: s.artifacts, dark: s.dark, messages: s.messages }))
  
  const host = useCanvasHost()
  const dark = !!st.dark
  const activeThreadId = normalizeThreadId(st.activeThreadId) || null
  const workspace = useCanvasWorkspace(activeThreadId)
  const { selectedId, setSelectedId, mode, setMode, width, setWidth } = workspace

  const [shelfNoteItems, setShelfNoteItems] = useState<ShelfNote[]>([])
  const items = useMemo(
    () => selectThreadItems(st.artifacts, null).filter(item => !item.archived && !item.spec?.sourceShelfNoteId),
    [st.artifacts],
  )
  const allActiveItems = useMemo(
    () => selectActiveThreadItems(st.artifacts, activeThreadId),
    [st.artifacts, activeThreadId],
  )
  const activeItems = useMemo(
    () => allActiveItems.filter(item => !item.spec?.sourceShelfNoteId),
    [allActiveItems],
  )
  const legacyShelfNoteIds = useMemo(
    () => [...new Set(allActiveItems
      .map(item => item.spec?.sourceShelfNoteId)
      .filter((id): id is string => typeof id === 'string'))],
    [allActiveItems],
  )
  const workspaceShelfNoteIds = useMemo(
    () => [...new Set([...workspace.state.pinnedShelfNoteIds, ...legacyShelfNoteIds])],
    [workspace.state.pinnedShelfNoteIds, legacyShelfNoteIds],
  )
  const workspaceShelfNoteIdSet = useMemo(
    () => new Set(workspaceShelfNoteIds),
    [workspaceShelfNoteIds],
  )
  const workspaceShelfNotes = useMemo(
    () => workspaceShelfNoteIds
      .map(id => shelfNoteItems.find(note => note.note_id === id))
      .filter((note): note is ShelfNote => note !== undefined),
    [workspaceShelfNoteIds, shelfNoteItems],
  )

  // Unsaved working copies by artifact id. They survive switching artifacts
  // and reloads (autosaved per device), so no edit is discarded silently.
  const draftStorage = useMemo(() => createDraftStorage('rama.canvasDraft.v1.'), [])
  const {
    drafts, update: updateDraft, discard: discardDraft,
    flush: flushDraft, read: readDraft, restore: restoreDraft,
  } = useLocalDrafts(draftStorage, DRAFT_DEBOUNCE_MS)
  const [compareVersion, setCompareVersion] = useState<number | null>(null)
  const [createMenuOpen, setCreateMenuOpen] = useState(false)
  const [exportPresetId, setExportPresetId] = useState(DEFAULT_PRESET_ID)
  const [exportProgress, setExportProgress] = useState<ExportProgress | null>(null)
  const [pendingExport, setPendingExport] = useState<{ outcome: ExportOutcome; source: Artifact; format: string } | null>(null)
  const exportController = useRef<AbortController | null>(null)
  const [editBusy, setEditBusy] = useState(false)
  // AI edit awaiting review: { artifactId, content, summary } — applied only on Accept.
  const [pendingEdit, setPendingEdit] = useState<{ artifactId: string; content: string; summary: string } | null>(null)
  const [rejectedHunks, setRejectedHunks] = useState<Set<number>>(new Set())
  const [customEditOpen, setCustomEditOpen] = useState(false)
  const [customEditText, setCustomEditText] = useState('')
  const [versionLabel, setVersionLabel] = useState('')
  const [titleEditing, setTitleEditing] = useState(false)
  const [titleDraft, setTitleDraft] = useState('')
  const jobs = useSyncExternalStore(subscribeJobs, listJobs)
  const [openLibraryMenuId, setOpenLibraryMenuId] = useState<string | null>(null)
  const [activeWorkspaceMenuId, setActiveWorkspaceMenuId] = useState<string | null>(null)
  const [shelfNoteDialog, setShelfNoteDialog] = useState<ShelfNoteDialogState | null>(null)
  const [libraryExpanded, setLibraryExpanded] = useState(false)
  const [shelfNotesExpanded, setShelfNotesExpanded] = useState(false)
  const [shelfFolders, setShelfFolders] = useState<ShelfFolder[]>([])
  const [shelfCanvasNote, setShelfCanvasNote] = useState<ShelfNote | null>(null)
  const [shelfCanvasDraft, setShelfCanvasDraft] = useState<{ title: string; body: string; versionLabel: string } | null>(null)
  const [shelfCanvasEditing, setShelfCanvasEditing] = useState(false)
  const [shelfCanvasSaving, setShelfCanvasSaving] = useState(false)
  const [shelfCanvasConflict, setShelfCanvasConflict] = useState(false)
  const [shelfCanvasLoading, setShelfCanvasLoading] = useState(false)
  const [shelfCanvasError, setShelfCanvasError] = useState<string | null>(null)
  const [workspaceNoteLoadError, setWorkspaceNoteLoadError] = useState<string | null>(null)
  const [shelfNotesLoading, setShelfNotesLoading] = useState(false)
  const [shelfNotesError, setShelfNotesError] = useState<string | null>(null)
  const [libraryWidth, setLibraryWidth] = useState(readLibraryWidth)
  const [workspaceWidth, setWorkspaceWidth] = useState(readWorkspaceWidth)
  const [panelWidth, setPanelWidth] = useState(width)
  const [maxPanelWidth, setMaxPanelWidth] = useState(MAX_WIDTH)
  const [resizing, setResizing] = useState(false)

  const panelRef = useRef<HTMLElement>(null)
  const libraryRef = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{ startX: number; startWidth: number } | null>(null)
  const libraryDragRef = useRef<{ startX: number; startWidth: number } | null>(null)
  const workspaceDragRef = useRef<{ startX: number; startWidth: number } | null>(null)
  const renameTargetRef = useRef<string | null>(null)
  const shelfLoadSequence = useRef(0)
  const shelfCanvasRequestSequence = useRef(0)
  const isOverlay = maxPanelWidth < MIN_WIDTH
  const renderedWidth = isOverlay ? width : Math.min(width, maxPanelWidth)
  const workspaceAvailableWidth = panelWidth || renderedWidth
  const expandedLibraryWidth = libraryExpanded || shelfNotesExpanded
    ? Math.min(libraryWidth, workspaceAvailableWidth * 0.32)
    : 0
  const maxWorkspaceWidth = Math.max(
    MIN_WORKSPACE_WIDTH,
    Math.min(
      MAX_WORKSPACE_WIDTH,
      workspaceAvailableWidth - expandedLibraryWidth - MIN_CENTER_WIDTH,
    ),
  )
  const renderedWorkspaceWidth = Math.min(workspaceWidth, maxWorkspaceWidth)

  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => libraryRef.current,
    estimateSize: () => 52,
    overscan: 8,
  })

  useEffect(() => {
    const loadedIds = new Set(shelfNoteItems.map(note => note.note_id))
    const missingIds = workspaceShelfNoteIds.filter(id => !loadedIds.has(id))
    if (!missingIds.length) {
      setWorkspaceNoteLoadError(null)
      return
    }

    let cancelled = false
    void Promise.all(missingIds.map(id => shelfNotes.get(id)))
      .then(results => {
        if (cancelled) return
        const found = results.flatMap(result => result.ok ? [result.value] : [])
        const failures = results.flatMap((result, index) =>
          result.ok ? [] : [`${missingIds[index]}${result.message ? `: ${result.message}` : ''}`],
        )
        if (found.length) {
          setShelfNoteItems(current => [
            ...found.filter(note => !current.some(existing => existing.note_id === note.note_id)),
            ...current,
          ])
        }
        setWorkspaceNoteLoadError(failures.length
          ? `Could not load pinned Shelf notes: ${failures.join('; ')}`
          : null)
      })
      .catch(error => {
        if (cancelled) return
        setWorkspaceNoteLoadError(
          `Could not load pinned Shelf notes: ${error instanceof Error ? error.message : 'unexpected error'}`,
        )
      })
    return () => { cancelled = true }
  }, [workspaceShelfNoteIds, shelfNoteItems])

  const effectiveId = shelfCanvasNote
    ? null
    : items.some(item => item.id === selectedId)
    ? selectedId
    : activeItems[0]?.id ?? items[0]?.id ?? null
  const selected = items.find(item => item.id === effectiveId) ?? null
  const selectedPinned = isArtifactPinnedToWorkspace(selected, activeItems)
  const selectedKey = selected?.id ?? null
  const savedContent = selected?.content ?? ''
  const hasDraft = selected !== null && drafts[selected.id] !== undefined
  const working = hasDraft && selected ? drafts[selected.id] : savedContent
  const dirty = selected !== null && hasDraft && syncState(selected, working) === 'dirty'
  // Code editing shows the body only; keep the artifact's own fence language on save.
  const fenceLanguage = parseFence(savedContent)?.language
  const rewrap = (body: string) => fenceLanguage === undefined
    ? body
    : `\`\`\`${fenceLanguage}\n${body}\n\`\`\``
  const versions = selected ? versionOf(selected) : []
  const shelfFolderRows = useMemo(() => {
    const foldersByParent = new Map<string | null, ShelfFolder[]>()
    for (const folder of shelfFolders) {
      const parentId = folder.parent_id && shelfFolders.some(candidate => candidate.folder_id === folder.parent_id)
        ? folder.parent_id
        : null
      const siblings = foldersByParent.get(parentId) ?? []
      siblings.push(folder)
      foldersByParent.set(parentId, siblings)
    }
    for (const siblings of foldersByParent.values()) {
      siblings.sort((a, b) => a.name.localeCompare(b.name))
    }
    const rows: Array<{ folder: ShelfFolder; depth: number }> = []
    const visited = new Set<string>()
    const append = (folder: ShelfFolder, depth: number) => {
      if (visited.has(folder.folder_id)) return
      visited.add(folder.folder_id)
      rows.push({ folder, depth })
      for (const child of foldersByParent.get(folder.folder_id) ?? []) append(child, depth + 1)
    }
    for (const folder of foldersByParent.get(null) ?? []) append(folder, 0)
    for (const folder of shelfFolders) append(folder, 0)
    return rows
  }, [shelfFolders])
  const shelfFolderIds = useMemo(
    () => new Set(shelfFolders.map(folder => folder.folder_id)),
    [shelfFolders],
  )
  const selectedVersion = compareVersion == null
    ? null
    : versions.find(version => version.n === compareVersion) ?? null
  const compact = panelWidth > 0 && panelWidth < COMPACT_BELOW

  const latestAnswer = useMemo(
    () => [...st.messages].reverse().find(message =>
      message.role === 'assistant' &&
      (!st.activeThreadId || message.threadId === st.activeThreadId) &&
      message.content.trim().length > 0,
    ),
    [st.messages, st.activeThreadId],
  )

  // Focus moves to Canvas when it opens.
  useEffect(() => { panelRef.current?.focus({ preventScroll: true }) }, [])

  // Track the panel's real width (it can be narrower than the saved width).
  useEffect(() => {
    const el = panelRef.current
    if (!el) return
    const ro = new ResizeObserver(entries => setPanelWidth(entries[0].contentRect.width))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useLayoutEffect(() => {
    const panel = panelRef.current
    const app = panel?.closest<HTMLElement>('.app')
    const sidebar = app?.querySelector<HTMLElement>('.sidebar')
    if (!app || !sidebar) return
    const updateLimit = () => {
      const sidebarWidth = getComputedStyle(sidebar).position === 'absolute'
        ? 0
        : sidebar.offsetWidth
      setMaxPanelWidth(Math.min(MAX_WIDTH, app.clientWidth - sidebarWidth - MIN_WIDTH))
    }
    updateLimit()
    const observer = new ResizeObserver(updateLimit)
    observer.observe(app)
    observer.observe(sidebar)
    return () => observer.disconnect()
  }, [])

  // Restore an unsaved draft from a previous visit when an artifact is opened.
  useEffect(() => {
    if (!selectedKey) return
    if (drafts[selectedKey] !== undefined) return
    const stored = readDraft(selectedKey)
    const current = items.find(item => item.id === selectedKey)
    if (stored !== null && current && stored !== current.content) {
      restoreDraft(selectedKey, stored)
      announce(`Restored an unsaved draft of ${current.title}.`)
    }
    // Runs when the selected artifact changes, not on every draft edit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKey])

  useEffect(() => {
    setTitleEditing(false)
    setTitleDraft('')
  }, [selectedKey])

  useEffect(() => {
    if (renameTargetRef.current !== selectedKey || !selected) return
    renameTargetRef.current = null
    setTitleDraft(selected.title || 'Untitled artifact')
    setTitleEditing(true)
  }, [selectedKey, selected])

  useEffect(() => () => document.body.classList.remove('cv-resizing'), [])

  const changeMode = (nextMode: CanvasMode) => {
    flushDraft()
    setMode(nextMode)
  }

  const selectItem = (item: CanvasItem) => {
    if (item.id === selectedKey) return
    flushDraft()
    clearShelfNotePreview()
    setSelectedId(item.id)
    setCompareVersion(null)
  }

  const closeArtifactMenus = () => {
    setOpenLibraryMenuId(null)
    setActiveWorkspaceMenuId(null)
  }

  const clearShelfNotePreview = () => {
    shelfCanvasRequestSequence.current += 1
    setShelfCanvasNote(null)
    setShelfCanvasDraft(null)
    setShelfCanvasEditing(false)
    setShelfCanvasConflict(false)
    setShelfCanvasLoading(false)
    setShelfCanvasError(null)
  }

  const toggleShelfNotes = () => {
    if (shelfNotesExpanded) {
      shelfLoadSequence.current += 1
      setShelfNotesExpanded(false)
      return
    }
    setLibraryExpanded(false)
    setShelfNotesExpanded(true)
    setShelfNotesLoading(true)
    setShelfNotesError(null)
    const requestId = ++shelfLoadSequence.current
    void Promise.all([
      shelfNotes.list({ limit: 1000, sort: 'updated', include_archived: true }),
      shelfNotes.listFolders({ flat: true }),
    ]).then(([notesResult, foldersResult]) => {
      if (requestId !== shelfLoadSequence.current) return
      const errors: string[] = []
      if (!notesResult.ok) errors.push(`Notes could not be loaded${notesResult.message ? `: ${notesResult.message}` : '.'}`)
      if (!foldersResult.ok) errors.push(`Folders could not be loaded${foldersResult.message ? `: ${foldersResult.message}` : '.'}`)
      setShelfNoteItems(notesResult.ok ? notesResult.value.items : [])
      setShelfFolders(foldersResult.ok ? foldersResult.value : [])
      setShelfNotesError(errors.length ? errors.join(' ') : null)
      setShelfNotesLoading(false)
    }).catch(error => {
      if (requestId !== shelfLoadSequence.current) return
      setShelfNotesLoading(false)
      setShelfNotesError(`Could not load Shelf notes: ${error instanceof Error ? error.message : 'unexpected error'}`)
    })
  }

  const openSaveToShelfDialog = async () => {
    if (!selected || selected.canvasKind !== 'document') return
    setShelfNoteDialog({
      title: selected.title || 'Untitled document',
      tags: '',
      folderId: '',
      folders: [],
      tagOptions: [],
      loading: true,
      saving: false,
      error: null,
    })
    closeArtifactMenus()
    try {
      const [folderResult, notesResult] = await Promise.all([
        shelfNotes.listFolders({ flat: true }),
        shelfNotes.list({ limit: 1000, include_archived: true }),
      ])
      const loadErrors: string[] = []
      if (!folderResult.ok) loadErrors.push(`Folders could not be loaded${folderResult.message ? `: ${folderResult.message}` : '.'}`)
      if (!notesResult.ok) loadErrors.push(`Existing tag suggestions could not be loaded${notesResult.message ? `: ${notesResult.message}` : '.'}`)
      setShelfNoteDialog(current => current ? {
        ...current,
        folders: folderResult.ok ? folderResult.value : [],
        tagOptions: notesResult.ok
          ? [...new Set(notesResult.value.items.flatMap(note => note.tags ?? []))].sort((a, b) => a.localeCompare(b))
          : [],
        loading: false,
        error: loadErrors.length ? loadErrors.join(' ') : null,
      } : current)
    } catch (error) {
      setShelfNoteDialog(current => current ? {
        ...current,
        loading: false,
        error: `Could not load Shelf options: ${error instanceof Error ? error.message : 'unexpected error'}`,
      } : current)
    }
  }

  const saveDocumentToShelf = async (event: ReactFormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!selected || selected.canvasKind !== 'document' || !shelfNoteDialog) return
    const title = shelfNoteDialog.title.trim()
    if (!title) return
    const tags = [...new Set(shelfNoteDialog.tags.split(',').map(tag => tag.trim()).filter(Boolean))]
    setShelfNoteDialog(current => current ? { ...current, saving: true, error: null } : current)
    let result: Awaited<ReturnType<typeof shelfNotes.create>>
    try {
      result = await shelfNotes.create({
        title,
        body: markdownToHtml(working),
        tags,
        folder_id: shelfNoteDialog.folderId || undefined,
      })
    } catch (error) {
      setShelfNoteDialog(current => current ? {
        ...current,
        saving: false,
        error: `Could not save the note: ${error instanceof Error ? error.message : 'unexpected error'}`,
      } : current)
      return
    }
    if (!result.ok) {
      if (result.kind === 'network') {
        setShelfNoteDialog(null)
        app.showToast(`“${title}” was queued for Shelf and will sync when you're back online.`)
        return
      }
      setShelfNoteDialog(current => current ? {
        ...current,
        saving: false,
        error: `Could not save the note${result.message ? `: ${result.message}` : '.'}`,
      } : current)
      return
    }
    setShelfNoteDialog(null)
    app.showToast(`Saved “${result.value.title}” to Shelf as a note.`)
  }

  const renameLibraryItem = (item: CanvasItem) => {
    if (item.id === selectedKey) {
      beginTitleEdit()
      return
    }
    renameTargetRef.current = item.id
    selectItem(item)
  }

  const addLibraryItemToActiveCanvas = (item: CanvasItem) => {
    const addedId = app.addArtifactToActiveCanvas(item.id)
    if (!addedId) {
      announce('This artifact is no longer available.', 'assertive')
      return
    }
    flushDraft()
    clearShelfNotePreview()
    setSelectedId(addedId)
    setCompareVersion(null)
    announce(addedId === item.id
      ? `"${item.title || 'Untitled artifact'}" is already pinned to this workspace.`
      : `Pinned "${item.title || 'Untitled artifact'}" to this workspace.`)
  }

  const openShelfNoteInCanvas = async (note: ShelfNote) => {
    flushDraft()
    setShelfCanvasNote(note)
    setShelfCanvasDraft(null)
    setShelfCanvasEditing(false)
    setShelfCanvasConflict(false)
    setShelfCanvasLoading(true)
    setShelfCanvasError(null)
    setMode('preview')
    setCompareVersion(null)
    const requestId = ++shelfCanvasRequestSequence.current
    try {
      const result = await shelfNotes.get(note.note_id)
      if (requestId !== shelfCanvasRequestSequence.current) return
      if (!result.ok) {
        setShelfCanvasError(`Could not load note content${result.message ? `: ${result.message}` : '.'}`)
        return
      }
      setShelfCanvasNote(result.value)
    } catch (error) {
      if (requestId !== shelfCanvasRequestSequence.current) return
      setShelfCanvasError(`Could not load note content: ${error instanceof Error ? error.message : 'unexpected error'}`)
    } finally {
      if (requestId === shelfCanvasRequestSequence.current) setShelfCanvasLoading(false)
    }
  }

  const pinShelfNoteInWorkspace = (note: ShelfNote) => {
    workspace.setShelfNotePinned(note.note_id, true)
    setShelfNoteItems(current => current.some(item => item.note_id === note.note_id)
      ? current
      : [note, ...current])
    app.showToast(`Pinned "${note.title || 'Untitled note'}" to workspace`)
  }

  const unpinShelfNoteFromWorkspace = (note: ShelfNote) => {
    workspace.setShelfNotePinned(note.note_id, false)
    const archivedLegacyCopies = app.archiveLegacyShelfNoteCopies(note.note_id)
    if (!archivedLegacyCopies) {
      app.showToast(`Unpinned "${note.title || 'Untitled note'}" from workspace`)
    }
  }

  const startShelfNoteEdit = () => {
    if (!shelfCanvasNote || shelfCanvasNote.status === 'archived') return
    if (!shelfCanvasDraft) {
      setShelfCanvasDraft({
        title: shelfCanvasNote.title,
        body: shelfCanvasNote.body ?? '',
        versionLabel: `Canvas edit · rev ${shelfCanvasNote.current_revision + 1}`,
      })
      setShelfCanvasError(null)
      setShelfCanvasConflict(false)
    }
    setShelfCanvasEditing(true)
  }

  const cancelShelfNoteEdit = () => {
    setShelfCanvasDraft(null)
    setShelfCanvasEditing(false)
    setShelfCanvasError(null)
    setShelfCanvasConflict(false)
  }

  const saveShelfNoteEdit = async () => {
    if (!shelfCanvasNote || !shelfCanvasDraft || shelfCanvasSaving || shelfCanvasConflict) return
    setShelfCanvasSaving(true)
    setShelfCanvasError(null)
    try {
      const result = await saveShelfNoteRevision(shelfCanvasNote.note_id, {
        title: shelfCanvasDraft.title.trim() || undefined,
        body: shelfCanvasDraft.body,
        change_summary: shelfCanvasDraft.versionLabel.trim() ||
          `Canvas edit · rev ${shelfCanvasNote.current_revision + 1}`,
        expected_revision: shelfCanvasNote.current_revision,
      })
      if (!result.ok) {
        const conflict = result.kind === 'validation' && /revision/i.test(result.message)
        setShelfCanvasConflict(conflict)
        setShelfCanvasError(conflict
          ? 'This note changed elsewhere.'
          : `Could not save this note${result.message ? `: ${result.message}` : '.'}`)
        return
      }

      setShelfCanvasNote(result.value)
      setShelfNoteItems(current => current.map(note =>
        note.note_id === result.value.note_id ? result.value : note,
      ))
      setShelfCanvasDraft(null)
      setShelfCanvasEditing(false)
      setShelfCanvasConflict(false)
      app.showToast(`Saved "${result.value.title}" as revision ${result.value.current_revision}`)
    } catch (error) {
      setShelfCanvasError(`Could not save this note: ${error instanceof Error ? error.message : 'unexpected error'}`)
    } finally {
      setShelfCanvasSaving(false)
    }
  }

  const save = () => {
    if (!selected || !dirty) return
    const label = versionLabel.trim() || undefined
    host.saveVersion(selected.id, working, label)
    setVersionLabel('')
    discardDraft(selected.id)
    announce(label ? `Saved "${label}" as a new version of ${selected.title}.` : `Saved a new version of ${selected.title}.`)
    setMode('preview')
  }

  const discard = () => {
    if (!selected) return
    discardDraft(selected.id)
    announce('Discarded unsaved changes.')
  }

  const beginTitleEdit = () => {
    if (!selected) return
    setTitleDraft(selected.title || 'Untitled artifact')
    setTitleEditing(true)
  }

  const submitTitleEdit = (event: ReactFormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!selected) return
    const title = titleDraft.trim()
    if (!title) return
    if (title !== selected.title) {
      app.renameArtifact(selected.id, title)
      announce(`Renamed artifact to "${title}".`)
    }
    setTitleEditing(false)
  }

  const restoreVersion = (versionNumber: number) => {
    if (!selected) return
    const version = versionOf(selected).find(item => item.n === versionNumber)
    if (!version || version.content === selected.content) return

    host.saveVersion(selected.id, version.content)
    discardDraft(selected.id)
    setCompareVersion(null)
    setMode('preview')
    announce(`Restored ${version.label} as a new version.`)
  }

  const createFromLatestMessage = async () => {
    if (!latestAnswer) {
      announce('There is no assistant response in this conversation to add to Canvas.')
      return
    }
    await host.addLatestAnswer(latestAnswer)
    announce('Added the latest answer to Deliverables.')
  }

  const createDocument = () => {
    const id = app.createBlankDocument()
    clearShelfNotePreview()
    setSelectedId(id)
    setMode('edit')
    setCompareVersion(null)
    announce('Created a blank document. Start writing in the editor.')
  }

  const askRama = async () => {
    if (!selected) return
    const prompt = [
      `Please help me improve this Canvas artifact: "${selected.title}".`,
      '',
      working,
      '',
      'Please preserve its intent and explain any substantial changes.',
    ].join('\n')

    await host.askRama(prompt, host.projectIdFor(st.activeThreadId))
    announce('Sent the artifact to Rama for review.')
  }

  const removeArtifact = () => {
    if (!selected) return
    const { id } = selected
    const title = selected.title || 'Untitled artifact'
    closeArtifactMenus()
    host.confirm({
      title: 'Delete artifact?',
      detail: `"${title}" will be removed from Canvas and Deliverables.`,
      confirmLabel: 'Delete',
      destructive: true,
      run: () => {
        discardDraft(id)
        host.remove(id)
      },
    })
  }

  const exportFormat = selected
    ? exportPayload(selected.canvasKind, working, artifactLanguageFor(selected))
    : null

  // Latest selection and working text for the insert listener, which is subscribed once.
  const selectedRef = useRef(selected)
  const workingRef = useRef(working)
  selectedRef.current = selected
  workingRef.current = working

  useEffect(() => subscribeDocumentInsert(markdown => {
    const current = selectedRef.current
    if (!current || current.canvasKind !== 'document') {
      app.showToast('Open a document in Canvas to add content to it.')
      return
    }
    setMode('edit')
    updateDraft(current.id, appendToDocument(workingRef.current, markdown))
    announce(`Added to ${current.title}. Save to keep it.`)
  }), [app, updateDraft])

  const editDiff = useMemo(
    () => (pendingEdit && selected ? diffLines(working, pendingEdit.content) : []),
    [pendingEdit, selected, working],
  )
  const editHunks = useMemo(() => diffHunks(editDiff), [editDiff])

  const acceptEdit = () => {
    if (!pendingEdit || !selected || pendingEdit.artifactId !== selected.id) return
    const final = rejectedHunks.size
      ? applyHunkSelection(editDiff, rejectedHunks)
      : pendingEdit.content
    host.saveVersion(pendingEdit.artifactId, final)
    discardDraft(pendingEdit.artifactId)
    announce(`Applied AI edit: ${pendingEdit.summary}`)
    setPendingEdit(null)
    setRejectedHunks(new Set())
  }

  const rejectEdit = () => {
    if (!pendingEdit) return
    announce('AI edit rejected — nothing was changed.')
    setPendingEdit(null)
    setRejectedHunks(new Set())
  }

  const toggleHunk = (idx: number) => {
    setRejectedHunks(prev => {
      const next = new Set(prev)
      if (next.has(idx)) next.delete(idx)
      else next.add(idx)
      return next
    })
  }

  const jumpToSourceMessage = async () => {
    const threadId = selected?.threadId
    const messageId = selected?.messageId
    if (!threadId || !messageId) return
    onClose?.()
    app.setPref('canvasOpen', false)
    await app.openThread(threadId).catch(() => undefined)
    app.setView('chat')
    // Messages mount async after openThread resolves; poll briefly for the node.
    const find = () => document.querySelector(`[data-msg-id="${CSS.escape(messageId)}"]`)
    let tries = 0
    const poll = window.setInterval(() => {
      const el = find()
      if (el || ++tries > 40) {
        window.clearInterval(poll)
        el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
        el?.classList.add('msg-flash')
        window.setTimeout(() => el?.classList.remove('msg-flash'), 1600)
      }
    }, 100)
  }

  const runBatchVariations = () => {
    if (!selected || editBusy || !host.edit) return
    const edit = host.edit
    const artifactId = selected.id
    const content = working
    const baseTitle = selected.title || 'Untitled artifact'
    const variants = [
      { tag: 'concise', instruction: 'Rewrite this as a tight, concise version. Keep all key facts.' },
      { tag: 'detailed', instruction: 'Expand this into a fuller, more detailed version with structure.' },
      { tag: 'alternative', instruction: 'Take a different angle on this content — same topic, fresh structure.' },
    ]
    for (const v of variants) {
      enqueueJob(`Variation (${v.tag})`, async () => {
        const placeholderId = app.createPlaceholderArtifact({
          title: `${baseTitle} — ${v.tag} (generating)`, kind: 'document',
          spec: { lang: 'markdown', code: '' },
        })
        let lastPush = 0
        try {
          const result = await edit({
            artifactId, content, instruction: v.instruction,
            onPartial: (text) => {
              const now = Date.now()
              if (now - lastPush < 400) return
              lastPush = now
              app.updateArtifactProgress(placeholderId, text)
            },
          })
          app.setArtifactStatus(placeholderId, 'ready', result.content)
          announce(`Variation "${v.tag}" created as a new artifact.`)
          return { artifactId: placeholderId }
        } catch (e) {
          app.setArtifactStatus(placeholderId, 'failed', `Generation failed: ${e instanceof Error ? e.message : 'unknown error'}`)
          throw e
        }
      }, artifactId)
    }
    announce('Queued 3 variations — watch the build tray.')
    closeArtifactMenus()
  }

  const shareArtifact = async () => {
    if (!selected) return
    try {
      const share = await api.artifacts.share(selected.id)
      const url = `${window.location.origin}/share/${share.token}`
      if (await copyText(url)) {
        announce(`Share link copied — anyone with the link can view "${selected.title}".`)
      } else {
        announce('Share link created, but it could not be copied. Check clipboard permissions and try again.', 'assertive')
      }
    } catch {
      announce('Sharing is not available yet — the server may need a restart.', 'assertive')
    }
    closeArtifactMenus()
  }

  const revokeShares = async () => {
    if (!selected) return
    try {
      const shares = await api.artifacts.listShares(selected.id)
      const live = shares.filter(sh => !sh.revoked_at)
      if (!live.length) {
        announce('No active share links for this artifact.')
        closeArtifactMenus()
        return
      }
      const results = await Promise.allSettled(live.map(sh => api.artifacts.revokeShare(selected.id, sh.token)))
      const revoked = results.filter(result => result.status === 'fulfilled').length
      if (revoked === live.length) {
        announce(`Revoked ${revoked} share link${revoked === 1 ? '' : 's'}.`)
      } else {
        announce(`Revoked ${revoked} of ${live.length} share links. Some links could not be revoked.`, 'assertive')
      }
    } catch {
      announce('Could not load share links.', 'assertive')
    }
    closeArtifactMenus()
  }

  const runAiEdit = async (instruction: string) => {
    if (!selected || editBusy || !host.edit) return
    if (!host.edit) { announce('AI editing is not available on this host.', 'assertive'); return }
    const edit = host.edit
    const artifactId = selected.id
    const content = working
    // @artifact:<id> / @selection tokens expand into bounded context.
    const resolved = resolveContextRefs(instruction, {
      artifacts: st.artifacts ?? [],
      selectionId: artifactId,
    })
    const fullInstruction = resolved.context
      ? `${resolved.text}${resolved.context}`
      : instruction
    setEditBusy(true)
    closeArtifactMenus()
    // Parallel job queue: edits run alongside other work, capped at 3
    // concurrent streams, and appear in the build tray.
    enqueueJob(`AI edit: ${instruction.slice(0, 60)}`, async () => {
      const result = await edit({ artifactId, content, instruction: fullInstruction })
      setPendingEdit({ artifactId, content: result.content, summary: result.summary }); setRejectedHunks(new Set())
      announce(`AI edit ready for review: ${result.summary}`)
      return { artifactId }
    }, artifactId)
    announce('AI edit queued.')
    setEditBusy(false)
  }

  const copy = async () => {
    if (!exportFormat) return
    if (await copyText(exportFormat.body)) announce('Copied artifact content.')
    else announce('Copy failed. Select the content and copy it manually.', 'assertive')
  }

  /** Markdown for the selected item: documents as-is; charts and code as a figure or fenced block. */
  const markdownForSelected = (): string => {
    if (!selected) return ''
    if (selected.canvasKind === 'document') return working
    const body = unwrapFence(working)
    if (selected.canvasKind === 'chart') {
      try {
        const spec: unknown = JSON.parse(body)
        if (spec && typeof spec === 'object' && !Array.isArray(spec)) {
          return chartMarkdown({ caption: selected.title, spec: spec as Record<string, unknown> })
        }
      } catch {
        // Not JSON: export as a code block instead.
      }
    }
    return `\`\`\`${artifactLanguageFor(selected) ?? ''}\n${body}\n\`\`\``
  }

  const fromOutcome = (outcome: ExportOutcome) => ({
    bytes: outcome.bytes,
    mime: outcome.mime,
    filename: outcome.filename,
    preset: outcome.preset,
    pages: outcome.pages,
    fingerprint: outcome.fingerprint,
    words: outcome.preflight.words,
    figures: outcome.preflight.figures,
    warnings: outcome.preflight.warnings,
  })

  /** Downloads the file and records it in Deliverables as a derived child of the source. */
  const finishExport = (result: ReturnType<typeof fromOutcome>, source: Artifact, format: string) => {
    downloadBytes(result.bytes, result.mime, result.filename)
    const record = buildExportArtifact(source, {
      format: format as ExportRecord['format'],
      filename: result.filename,
      mime: result.mime,
      bytes: result.bytes,
      preset: result.preset,
      pages: result.pages,
      words: result.words,
      figures: result.figures,
      fingerprint: result.fingerprint,
      warnings: result.warnings,
    }, { id: `exp-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, now: new Date().toISOString() })
    app.createExportArtifact(record)
    announce(`Exported ${result.filename}. Saved to Deliverables.`)
  }

  const exportAs = async (format: LocalExportFormat | PandocTarget | 'png' | 'svg') => {
    if (!selected) return
    const title = selected.title || 'artifact'
    if (format === 'png' || format === 'svg') {
      const node = bodyRef.current?.querySelector('.cv-body') as HTMLElement | null
      if (!node) { announce('Nothing rendered to capture yet.', 'assertive'); return }
      try {
        await exportImage(node, title, format)
        announce(`Exported ${title}.${format}.`)
      } catch {
        announce(`Export as ${format.toUpperCase()} failed.`, 'assertive')
      }
      return
    }
    if (selected.canvasKind === 'document' && (format === 'markdown' || format === 'markdown-zip')) {
      try {
        const markdown = markdownForSelected()
        const archive = await buildImageMarkdownArchive(markdown, title)
        if (archive) {
          downloadBytes(archive.bytes, 'application/zip', archive.filename)
          announce(`Downloaded Markdown and ${archive.imageCount} image(s) in ${archive.filename}.`)
          return
        }
        if (format === 'markdown') {
          const safeTitle = title.normalize('NFKD').replace(/[^\p{L}\p{N}._-]+/gu, '-').replace(/^-+|-+$/g, '') || 'document'
          downloadBytes(new TextEncoder().encode(markdown), 'text/markdown;charset=utf-8', `${safeTitle}.md`)
          announce(`Downloaded ${safeTitle}.md.`)
          return
        }
      } catch (error) {
        app.showToast(error instanceof Error ? error.message : 'Markdown image export failed.')
        announce('Markdown export failed.', 'assertive')
        return
      }
    }
    const source = selected
    const controller = new AbortController()
    exportController.current?.abort()
    exportController.current = controller
    setExportProgress({ stage: 'prepare', ratio: 0, detail: 'Starting' })
    try {
      const request = {
        title,
        markdown: markdownForSelected(),
        updatedAt: source.updatedAt,
        presetId: exportPresetId,
        rasterizer: documentRasterizer(),
        signal: controller.signal,
        onProgress: setExportProgress,
      }
      if (format === 'latex-pdf' || format === 'latex' || format === 'typst') {
        const bundle = await runExport({ ...request, format: 'markdown-zip' })
        const converted = await requestPandocExport({ target: format, title, bundle: bundle.bytes, signal: controller.signal })
        finishExport({
          bytes: converted.bytes,
          mime: converted.mime,
          filename: converted.filename,
          preset: bundle.preset,
          pages: bundle.pages,
          fingerprint: bundle.fingerprint,
          words: bundle.preflight.words,
          figures: bundle.preflight.figures,
          warnings: bundle.preflight.warnings,
        }, source, format)
        return
      }
      const outcome = await runExport({ ...request, format })
      if (outcome.preflight.requiresConfirmation) setPendingExport({ outcome, source, format })
      else finishExport(fromOutcome(outcome), source, format)
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') {
        announce('Export cancelled.')
      } else if (error instanceof PandocUnavailableError) {
        app.showToast(error.message)
      } else {
        app.showToast(error instanceof Error ? error.message : 'Export failed.')
        announce('Export failed.', 'assertive')
      }
    } finally {
      setExportProgress(null)
      if (exportController.current === controller) exportController.current = null
    }
  }

  const onHandleDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    dragRef.current = { startX: event.clientX, startWidth: renderedWidth }
    setResizing(true)
    document.body.classList.add('cv-resizing')
  }

  const onHandleMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag || isOverlay) return
    const next = drag.startWidth + (drag.startX - event.clientX)
    setWidth(Math.min(maxPanelWidth, Math.max(MIN_WIDTH, next)))
  }

  const onHandleUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) return
    dragRef.current = null
    setResizing(false)
    document.body.classList.remove('cv-resizing')
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  const onPanelKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
      event.preventDefault()
      if (shelfCanvasEditing) void saveShelfNoteEdit()
      else if (mode === 'edit') save()
      return
    }
    if (event.key === 'Escape' && onClose && !isEditableTarget(event.target)) {
      onClose()
    }
  }

  const onLibraryKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.target instanceof HTMLElement && event.target.closest('button[aria-haspopup="menu"]')) return
    if (!selected || !items.length) return
    const index = items.findIndex(item => item.id === selected.id)
    let next: number
    switch (event.key) {
      case 'ArrowDown': next = Math.min(items.length - 1, index + 1); break
      case 'ArrowUp': next = Math.max(0, index - 1); break
      case 'Home': next = 0; break
      case 'End': next = items.length - 1; break
      default: return
    }
    event.preventDefault()
    const target = items[next]
    selectItem(target)
    virtualizer.scrollToIndex(next)
    requestAnimationFrame(() => document.getElementById(`cv-opt-${target.id}`)?.focus())
  }

  const onWorkspaceKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const activeArtifactIndex = activeItems.findIndex(item => item.id === selected?.id)
    const activeNoteIndex = workspaceShelfNotes.findIndex(note => note.note_id === shelfCanvasNote?.note_id)
    const index = activeArtifactIndex >= 0
      ? activeArtifactIndex
      : activeNoteIndex >= 0 ? activeItems.length + activeNoteIndex : -1
    const count = activeItems.length + workspaceShelfNotes.length
    if (!count) return
    let next: number
    switch (event.key) {
      case 'ArrowDown': next = Math.min(count - 1, Math.max(0, index + 1)); break
      case 'ArrowUp': next = Math.max(0, index - 1); break
      case 'Home': next = 0; break
      case 'End': next = count - 1; break
      default: return
    }
    event.preventDefault()
    if (next < activeItems.length) {
      const target = activeItems[next]
      selectItem(target)
      requestAnimationFrame(() => document.getElementById(`cv-workspace-opt-${target.id}`)?.focus())
    } else {
      const target = workspaceShelfNotes[next - activeItems.length]
      void openShelfNoteInCanvas(target)
      requestAnimationFrame(() => document.getElementById(`cv-workspace-note-opt-${target.note_id}`)?.focus())
    }
  }

  const onLibraryResizeStart = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    libraryDragRef.current = { startX: event.clientX, startWidth: libraryWidth }
  }

  const onLibraryResizeMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = libraryDragRef.current
    if (!drag) return
    setLibraryWidth(clampLibraryWidth(drag.startWidth + drag.startX - event.clientX))
  }

  const onLibraryResizeEnd = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!libraryDragRef.current) return
    libraryDragRef.current = null
    try { window.localStorage.setItem(LIBRARY_WIDTH_KEY, String(libraryWidth)) } catch { /* Storage may be unavailable. */ }
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  const onLibraryResizeKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight' && event.key !== 'Home' && event.key !== 'End') return
    event.preventDefault()
    const next = event.key === 'Home'
      ? MIN_LIBRARY_WIDTH
      : event.key === 'End'
        ? MAX_LIBRARY_WIDTH
        : clampLibraryWidth(libraryWidth + (event.key === 'ArrowLeft' ? 24 : -24))
    setLibraryWidth(next)
    try { window.localStorage.setItem(LIBRARY_WIDTH_KEY, String(next)) } catch { /* Storage may be unavailable. */ }
  }

  const onWorkspaceResizeStart = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    workspaceDragRef.current = { startX: event.clientX, startWidth: renderedWorkspaceWidth }
  }

  const onWorkspaceResizeMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = workspaceDragRef.current
    if (!drag) return
    setWorkspaceWidth(Math.min(
      maxWorkspaceWidth,
      clampWorkspaceWidth(drag.startWidth + event.clientX - drag.startX),
    ))
  }

  const onWorkspaceResizeEnd = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!workspaceDragRef.current) return
    workspaceDragRef.current = null
    try { window.localStorage.setItem(WORKSPACE_WIDTH_KEY, String(workspaceWidth)) } catch { /* Storage may be unavailable. */ }
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
  }

  const onWorkspaceResizeKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight' && event.key !== 'Home' && event.key !== 'End') return
    event.preventDefault()
    const next = event.key === 'Home'
      ? MIN_WORKSPACE_WIDTH
      : event.key === 'End'
        ? maxWorkspaceWidth
        : Math.min(
          maxWorkspaceWidth,
          clampWorkspaceWidth(renderedWorkspaceWidth + (event.key === 'ArrowLeft' ? -24 : 24)),
        )
    setWorkspaceWidth(next)
    try { window.localStorage.setItem(WORKSPACE_WIDTH_KEY, String(next)) } catch { /* Storage may be unavailable. */ }
  }

  const hasAssistantMessage = latestAnswer !== undefined

  const renderArtifactActions = (artifactOnly = false) => (
    <DropdownMenu.Content
      className="menu-pop cv-action-popup"
      side="bottom"
      align="end"
      sideOffset={6}
      collisionPadding={12}
      aria-label="Artifact actions"
    >
      {!artifactOnly && (
        <>
          <DropdownMenu.Label className="menu-label">View</DropdownMenu.Label>
          <DropdownMenu.RadioGroup
            className="cv-view-grid"
            aria-label="Canvas view"
            value={mode}
            onValueChange={value => {
              const nextMode = MODES.find(tab => tab.id === value)
              if (nextMode) changeMode(nextMode.id)
            }}
          >
            {MODES.map(tab => (
              <DropdownMenu.RadioItem key={tab.id} value={tab.id}>
                <Icon name={tab.icon} size={14} />
                {tab.label}
                <DropdownMenu.ItemIndicator>
                  <Icon name="check" size={14} />
                </DropdownMenu.ItemIndicator>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
          <DropdownMenu.Separator />
          <DropdownMenu.Label className="menu-label">Content</DropdownMenu.Label>
          <DropdownMenu.Item onSelect={() => void copy()}>
            <Icon name="copy" size={14} />
            Copy
          </DropdownMenu.Item>
          <DropdownMenu.Sub>
            <DropdownMenu.SubTrigger>
              <Icon name="download" size={14} />
              Export
              <span className="cv-menu-chevron" aria-hidden="true">›</span>
            </DropdownMenu.SubTrigger>
            <DropdownMenu.Portal>
              <DropdownMenu.SubContent className="menu-pop cv-action-submenu" sideOffset={6} alignOffset={-5} aria-label="Export artifact as">
                <DropdownMenu.Label className="menu-label">Layout</DropdownMenu.Label>
                <DropdownMenu.RadioGroup value={exportPresetId} onValueChange={setExportPresetId}>
                  {PRESETS.map(preset => (
                    <DropdownMenu.RadioItem key={preset.id} value={preset.id} title={preset.description} disabled={exportProgress !== null}>
                      {preset.label}
                    </DropdownMenu.RadioItem>
                  ))}
                </DropdownMenu.RadioGroup>
                <DropdownMenu.Separator />
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('docx')}><Icon name="download" size={14} /> Word (.docx)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('pdf')}><Icon name="download" size={14} /> PDF (.pdf)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('pptx')}><Icon name="download" size={14} /> Slides (.pptx)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('html')}><Icon name="download" size={14} /> Web page (.html)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('markdown')}><Icon name="download" size={14} /> Markdown (.md)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('markdown-zip')}><Icon name="download" size={14} /> Markdown bundle (.zip)</DropdownMenu.Item>
                <DropdownMenu.Separator />
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('latex-pdf')}><Icon name="download" size={14} /> LaTeX PDF (server)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('latex')}><Icon name="download" size={14} /> LaTeX source (.tex)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={exportProgress !== null} onSelect={() => void exportAs('typst')}><Icon name="download" size={14} /> Typst source (.typ)</DropdownMenu.Item>
                <DropdownMenu.Separator />
                <DropdownMenu.Item disabled={mode !== 'preview'} onSelect={() => void exportAs('png')}><Icon name="download" size={14} /> Image (PNG)</DropdownMenu.Item>
                <DropdownMenu.Item disabled={mode !== 'preview'} onSelect={() => void exportAs('svg')}><Icon name="download" size={14} /> Vector (SVG)</DropdownMenu.Item>
              </DropdownMenu.SubContent>
            </DropdownMenu.Portal>
          </DropdownMenu.Sub>
          {host.edit && (
            <DropdownMenu.Sub>
              <DropdownMenu.SubTrigger disabled={editBusy || !working.trim()}>
                <Icon name="edit" size={14} />
                {editBusy ? 'Editing…' : 'AI edit'}
                <span className="cv-menu-chevron" aria-hidden="true">›</span>
              </DropdownMenu.SubTrigger>
              <DropdownMenu.Portal>
                <DropdownMenu.SubContent className="menu-pop cv-action-submenu" sideOffset={6} alignOffset={-5} aria-label="AI edit artifact">
                  <DropdownMenu.Item onSelect={() => void runAiEdit('Make this shorter and tighter. Keep all facts.')}><Icon name="edit" size={14} /> Shorten</DropdownMenu.Item>
                  <DropdownMenu.Item onSelect={() => void runAiEdit('Fix grammar, spelling and unclear phrasing. Keep the meaning.')}><Icon name="edit" size={14} /> Fix writing</DropdownMenu.Item>
                  <DropdownMenu.Item onSelect={() => void runAiEdit('Expand with more detail and structure. Keep the existing content.')}><Icon name="edit" size={14} /> Expand</DropdownMenu.Item>
                  <DropdownMenu.Item onSelect={() => void runAiEdit('Improve structure: clearer headings, flow and scannability.')}><Icon name="edit" size={14} /> Restructure</DropdownMenu.Item>
                  <DropdownMenu.Separator />
                  <DropdownMenu.Item onSelect={() => setCustomEditOpen(true)}><Icon name="edit" size={14} /> Custom instruction…</DropdownMenu.Item>
                  <DropdownMenu.Separator />
                  <DropdownMenu.Item onSelect={runBatchVariations}><Icon name="copy" size={14} /> 3 variations (batch)</DropdownMenu.Item>
                </DropdownMenu.SubContent>
              </DropdownMenu.Portal>
            </DropdownMenu.Sub>
          )}
          <DropdownMenu.Item onSelect={() => void askRama()}>
            <Icon name="chat" size={14} />
            Ask Rama
          </DropdownMenu.Item>
          <DropdownMenu.Separator />
        </>
      )}
      <DropdownMenu.Label className="menu-label">Artifact</DropdownMenu.Label>
      {selected?.canvasKind === 'document' && (
        <DropdownMenu.Item onSelect={() => void openSaveToShelfDialog()}>
          <Icon name="bookmark" size={14} />
          Save to Shelf as a note
        </DropdownMenu.Item>
      )}
      <DropdownMenu.Item
        disabled={!selected}
        onSelect={() => {
          if (!selected) return
          if (selectedPinned) app.unpinArtifactFromActiveCanvas(selected.id)
          else addLibraryItemToActiveCanvas(selected)
        }}
      >
        <Icon name={selectedPinned ? 'close' : 'plus'} size={14} />
        {selectedPinned ? 'Unpin from workspace' : 'Pin to workspace'}
      </DropdownMenu.Item>
      <DropdownMenu.Item onSelect={() => { if (selected) renameLibraryItem(selected) }}>
        <Icon name="edit" size={14} />
        Rename
      </DropdownMenu.Item>
      <DropdownMenu.Item onSelect={() => { if (selected) { host.branch(selected.id); announce('Branched as a new artifact.'); closeArtifactMenus() } }}>
        <Icon name="branch" size={14} />
        Branch as new artifact
      </DropdownMenu.Item>
      <DropdownMenu.Separator />
      <DropdownMenu.Label className="menu-label">Sharing</DropdownMenu.Label>
      <DropdownMenu.Item onSelect={() => void shareArtifact()}>
        <Icon name="link" size={14} />
        Copy share link
      </DropdownMenu.Item>
      <DropdownMenu.Item onSelect={() => void revokeShares()}>
        <Icon name="trash" size={14} />
        Revoke share links
      </DropdownMenu.Item>
      <DropdownMenu.Separator />
      <DropdownMenu.Label className="menu-label">Danger zone</DropdownMenu.Label>
      <DropdownMenu.Item className="danger" onSelect={removeArtifact}>
        <Icon name="trash" size={14} />
        Delete artifact
      </DropdownMenu.Item>
    </DropdownMenu.Content>
  )

  const librarySelect = (
    <select
      className="cv-switcher-select"
      aria-label="Choose artifact"
      value={selected && activeItems.some(item => item.id === selected.id) ? selected.id : ''}
      onChange={event => {
        const item = activeItems.find(candidate => candidate.id === event.target.value)
        if (item) selectItem(item)
      }}
    >
      {activeItems.map(item => (
        <option key={item.id} value={item.id}>
          {item.title || 'Untitled artifact'} · {artifactKindLabel(item)}
        </option>
      ))}
    </select>
  )

  const renderShelfNoteRow = (note: ShelfNote, depth = 0) => {
    const pinned = workspaceShelfNoteIdSet.has(note.note_id)
    return (
      <div
        key={note.note_id}
        className="cv-artifact-row cv-shelf-note-entry"
        role="group"
        style={{ marginLeft: 8 + depth * 14 }}
      >
        <button
          type="button"
          className="cv-artifact-select"
          aria-pressed={shelfCanvasNote?.note_id === note.note_id}
          onClick={() => void openShelfNoteInCanvas(note)}
          title={note.title || 'Untitled note'}
        >
          <span className="cv-item-icon"><Icon name="bookmark" size={15} /></span>
          <span className="cv-item-copy">
            <strong>{note.title || 'Untitled note'}</strong>
            <small>{note.status}{note.tags?.length ? ` · ${note.tags.join(', ')}` : ''}</small>
          </span>
          {shelfCanvasNote?.note_id === note.note_id && <span className="cv-item-active-dot" />}
        </button>
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <button
              type="button"
              className="cv-library-item-menu"
              aria-label={`Options for ${note.title || 'Untitled note'}`}
              title="Shelf note options"
            >
              <Icon name="more" size={15} />
            </button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content
              className="menu-pop cv-action-popup"
              side="bottom"
              align="end"
              sideOffset={6}
              collisionPadding={12}
              aria-label={`Shelf note actions for ${note.title || 'Untitled note'}`}
            >
              <DropdownMenu.Item onSelect={() => void openShelfNoteInCanvas(note)}>
                <Icon name="panel" size={14} />
                Open in Canvas
              </DropdownMenu.Item>
              <DropdownMenu.Item onSelect={() => {
                if (pinned) unpinShelfNoteFromWorkspace(note)
                else pinShelfNoteInWorkspace(note)
              }}>
                <Icon name={pinned ? 'close' : 'plus'} size={14} />
                {pinned ? 'Unpin from workspace' : 'Pin to workspace'}
              </DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      </div>
    )
  }

  const shelfCanvasDirty = Boolean(
    shelfCanvasNote &&
    shelfCanvasDraft &&
    (
      shelfCanvasDraft.title !== shelfCanvasNote.title ||
      shelfCanvasDraft.body !== (shelfCanvasNote.body ?? '') ||
      shelfCanvasDraft.versionLabel !== `Canvas edit · rev ${shelfCanvasNote.current_revision + 1}`
    ),
  )
  const shelfCanvasFooterNote = shelfCanvasNote

  return (
    <aside
      ref={panelRef}
      tabIndex={-1}
      className={`cv-panel${isOverlay ? ' is-overlay' : ''}`}
      style={{ width: `min(${renderedWidth}px, 92vw)` }}
      aria-label="Canvas workspace"
      onKeyDown={onPanelKeyDown}
    >
      <div
        className={`cv-resize-handle${resizing ? ' is-active' : ''}`}
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize Canvas"
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={isOverlay ? MAX_WIDTH : maxPanelWidth}
        aria-valuenow={renderedWidth}
        tabIndex={0}
        onPointerDown={onHandleDown}
        onPointerMove={onHandleMove}
        onPointerUp={onHandleUp}
        onPointerCancel={onHandleUp}
        onKeyDown={event => {
          if (event.key === 'ArrowLeft' && !isOverlay) setWidth(Math.min(maxPanelWidth, renderedWidth + 24))
          if (event.key === 'ArrowRight' && !isOverlay) setWidth(Math.max(MIN_WIDTH, renderedWidth - 24))
        }}
      />

      <header className={`cv-header${compact ? ' is-compact' : ''}`}>
        <div className="cv-heading">
          <span className="cv-mark"><Icon name="panel" size={17} /></span>
          <div>
            <strong>Canvas</strong>
            <small>{items.length} saved artifact{items.length === 1 ? '' : 's'}</small>
          </div>
        </div>
        {compact && activeItems.length > 0 && (
          <div className="cv-header-switcher">{librarySelect}</div>
        )}
        <div className="cv-header-actions">
          <button
            type="button"
            className="cv-icon-button"
            onClick={() => {
              shelfLoadSequence.current += 1
              setShelfNotesExpanded(false)
              setLibraryExpanded(value => !value)
            }}
            aria-label={libraryExpanded ? 'Hide saved artifacts' : 'Show saved artifacts'}
            aria-expanded={libraryExpanded}
            aria-controls={libraryExpanded ? 'cv-saved-library-list' : undefined}
            title={libraryExpanded ? 'Hide saved artifacts' : 'Show saved artifacts'}
          >
            <Icon name="shelf" size={16} />
          </button>
          <button
            type="button"
            className="cv-icon-button"
            onClick={toggleShelfNotes}
            aria-label={shelfNotesExpanded ? 'Hide Shelf notes' : 'Show Shelf notes'}
            aria-expanded={shelfNotesExpanded}
            aria-controls={shelfNotesExpanded ? 'cv-shelf-notes-list' : undefined}
            title={shelfNotesExpanded ? 'Hide Shelf notes' : 'Show Shelf notes'}
          >
            <Icon name="bookmark" size={16} />
          </button>
          <DropdownMenu.Root open={createMenuOpen} onOpenChange={setCreateMenuOpen}>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                className="cv-icon-button"
                title="Create or add to Canvas"
                aria-label="Create or add to Canvas"
              >
                <Icon name="plus" size={17} />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="menu-pop down end" align="end" sideOffset={6} aria-label="Create or add to Canvas">
                <DropdownMenu.Item onSelect={createDocument}>
                  <Icon name="edit" size={14} /> Create document
                </DropdownMenu.Item>
                <DropdownMenu.Item disabled={!hasAssistantMessage} onSelect={() => void createFromLatestMessage()}>
                  <Icon name="shelf" size={14} /> Add latest answer
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
          {onClose && (
            <button
              type="button"
              className="cv-icon-button"
              onClick={onClose}
              aria-label="Close Canvas"
              title="Close Canvas (Esc)"
            >
              <Icon name="close" size={17} />
            </button>
          )}
        </div>
      </header>

      <div
        className={`cv-workspace${compact ? ' is-compact' : ''}`}
        style={{ '--cv-workspace-width': `${renderedWorkspaceWidth}px` } as React.CSSProperties}
      >
        {!compact && (
          <nav className="cv-library" aria-label="Canvas workspace">
            <div className="cv-library-heading">
              <span>WORKSPACE</span>
              <span>{activeItems.length + workspaceShelfNoteIds.length}</span>
            </div>
            {workspaceNoteLoadError && (
              <p className="cv-shelf-notes-error" role="alert">{workspaceNoteLoadError}</p>
            )}
            {activeItems.length === 0 && workspaceShelfNotes.length === 0 ? (
              <div className="cv-library-empty">
                <Icon name="shelf" size={21} />
                <strong>Nothing here yet</strong>
                <p>Save an answer or a generated artifact to work with it here.</p>
                <button
                  type="button"
                  className="cv-small-action"
                  disabled={!hasAssistantMessage}
                  onClick={() => void createFromLatestMessage()}
                >
                  Add latest answer
                </button>
                <button type="button" className="cv-small-action" onClick={createDocument}>
                  Create document
                </button>
                <div className="cv-starters" aria-label="Starter prompts">
                  {STARTER_TEMPLATES.map(template => (
                    <button
                      key={template.label}
                      type="button"
                      className="cv-starter"
                      onClick={() => void host.askRama(template.prompt, host.projectIdFor(st.activeThreadId))}
                    >
                      <Icon name={template.icon} size={13} /> {template.label}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div
                className="cv-library-list"
                role="listbox"
                aria-label="Items in the active workspace"
                onKeyDown={onWorkspaceKeyDown}
              >
                {activeItems.map(item => {
                  const isSelected = selected?.id === item.id
                  return (
                    <div
                      key={item.id}
                      className={`cv-workspace-card${isSelected ? ' is-active' : ''}`}
                      role="listitem"
                    >
                      <button
                        type="button"
                        id={`cv-workspace-opt-${item.id}`}
                        role="option"
                        aria-selected={isSelected}
                        tabIndex={isSelected ? 0 : -1}
                        className="cv-library-item"
                        onClick={() => selectItem(item)}
                        onMouseEnter={() => prefetchArtifact(item)}
                        onFocus={() => prefetchArtifact(item)}
                      >
                        <span className="cv-item-icon"><Icon name={artifactIconFor(item)} size={16} /></span>
                        <span className="cv-item-copy">
                          <strong>{item.title || 'Untitled artifact'}</strong>
                          <small>{artifactKindLabel(item)}</small>
                        </span>
                        {isSelected && <span className="cv-item-active-dot" />}
                      </button>
                      <DropdownMenu.Root
                        open={activeWorkspaceMenuId === item.id}
                        onOpenChange={open => {
                          if (open) {
                            selectItem(item)
                            setActiveWorkspaceMenuId(item.id)
                          } else if (activeWorkspaceMenuId === item.id) {
                            setActiveWorkspaceMenuId(null)
                          }
                        }}
                      >
                        <DropdownMenu.Trigger asChild>
                          <button
                            type="button"
                            className="cv-library-item-menu"
                            aria-label={`Options for ${item.title || 'Untitled artifact'}`}
                            title="Artifact options"
                          >
                            <Icon name="more" size={15} />
                          </button>
                        </DropdownMenu.Trigger>
                        <DropdownMenu.Portal>{renderArtifactActions()}</DropdownMenu.Portal>
                      </DropdownMenu.Root>
                    </div>
                  )
                })}
                {workspaceShelfNotes.map(note => {
                  const isSelected = shelfCanvasNote?.note_id === note.note_id
                  const pinned = workspaceShelfNoteIdSet.has(note.note_id)
                  return (
                    <div key={note.note_id} className={`cv-workspace-card${isSelected ? ' is-active' : ''}`} role="group">
                      <button
                        type="button"
                        id={`cv-workspace-note-opt-${note.note_id}`}
                        role="option"
                        aria-selected={isSelected}
                        tabIndex={isSelected ? 0 : -1}
                        className="cv-library-item"
                        onClick={() => void openShelfNoteInCanvas(note)}
                      >
                        <span className="cv-item-icon"><Icon name="bookmark" size={16} /></span>
                        <span className="cv-item-copy">
                          <strong>{note.title || 'Untitled note'}</strong>
                          <small>Shelf note · rev {note.current_revision}</small>
                        </span>
                        {isSelected && <span className="cv-item-active-dot" />}
                      </button>
                      <DropdownMenu.Root
                        open={activeWorkspaceMenuId === `note:${note.note_id}`}
                        onOpenChange={open => {
                          if (open) {
                            setActiveWorkspaceMenuId(`note:${note.note_id}`)
                          } else if (activeWorkspaceMenuId === `note:${note.note_id}`) {
                            setActiveWorkspaceMenuId(null)
                          }
                        }}
                      >
                        <DropdownMenu.Trigger asChild>
                          <button
                            type="button"
                            className="cv-library-item-menu"
                            aria-label={`Options for ${note.title || 'Untitled note'}`}
                            title="Shelf note options"
                          >
                            <Icon name="more" size={15} />
                          </button>
                        </DropdownMenu.Trigger>
                        <DropdownMenu.Portal>
                          <DropdownMenu.Content
                            className="menu-pop cv-action-popup"
                            side="bottom"
                            align="end"
                            sideOffset={6}
                            collisionPadding={12}
                            aria-label={`Shelf note actions for ${note.title || 'Untitled note'}`}
                          >
                            <DropdownMenu.Item onSelect={() => void openShelfNoteInCanvas(note)}>
                              <Icon name="panel" size={14} />
                              Open in Canvas
                            </DropdownMenu.Item>
                            <DropdownMenu.Item onSelect={() => pinned
                              ? unpinShelfNoteFromWorkspace(note)
                              : pinShelfNoteInWorkspace(note)}
                            >
                              <Icon name={pinned ? 'close' : 'plus'} size={14} />
                              {pinned ? 'Unpin from workspace' : 'Pin to workspace'}
                            </DropdownMenu.Item>
                          </DropdownMenu.Content>
                        </DropdownMenu.Portal>
                      </DropdownMenu.Root>
                    </div>
                  )
                })}
                {workspaceShelfNoteIds.length > workspaceShelfNotes.length && (
                  <p className="cv-saved-library-empty" role="status">Loading pinned Shelf notes…</p>
                )}
              </div>
            )}
          </nav>
        )}
        {!compact && (
          <div
            className="cv-workspace-resizer"
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize Workspace section"
            aria-valuemin={MIN_WORKSPACE_WIDTH}
            aria-valuemax={maxWorkspaceWidth}
            aria-valuenow={renderedWorkspaceWidth}
            tabIndex={0}
            onPointerDown={onWorkspaceResizeStart}
            onPointerMove={onWorkspaceResizeMove}
            onPointerUp={onWorkspaceResizeEnd}
            onPointerCancel={onWorkspaceResizeEnd}
            onKeyDown={onWorkspaceResizeKey}
          />
        )}
        <main className="cv-main">
          {shelfCanvasNote ? (
            <>
              <div className="cv-artifact-heading">
                <div className="cv-artifact-title">
                  {shelfCanvasEditing && shelfCanvasDraft ? (
                    <input
                      className="cv-shelf-note-title-input"
                      aria-label="Shelf note title"
                      value={shelfCanvasDraft.title}
                      onChange={event => setShelfCanvasDraft(current => current
                        ? { ...current, title: event.target.value }
                        : current)}
                      maxLength={500}
                    />
                  ) : (
                    <h2 title={shelfCanvasDraft?.title || shelfCanvasNote.title}>
                      {shelfCanvasDraft?.title || shelfCanvasNote.title || 'Untitled note'}
                    </h2>
                  )}
                  <small>Shelf note · {shelfCanvasNote.status} · rev {shelfCanvasNote.current_revision}</small>
                </div>
                <div className="cv-artifact-heading-actions">
                  {shelfCanvasNote.status !== 'archived' && (
                    <button
                      type="button"
                      className={`cv-content-edit-button${shelfCanvasEditing ? ' is-active' : ''}`}
                      disabled={shelfCanvasLoading || shelfCanvasSaving}
                      onClick={() => shelfCanvasEditing
                        ? setShelfCanvasEditing(false)
                        : startShelfNoteEdit()}
                      aria-label={shelfCanvasEditing ? 'Preview Shelf note' : 'Edit Shelf note'}
                      title={shelfCanvasEditing ? 'Preview Shelf note' : 'Edit Shelf note'}
                      aria-pressed={shelfCanvasEditing}
                    >
                      <Icon name="edit-mark" size={14} />
                    </button>
                  )}
                  {shelfCanvasDirty && <span className="cv-dirty-indicator" role="status">Unsaved changes</span>}
                </div>
              </div>
              <div
                className={`cv-body${shelfCanvasEditing ? ' is-document-editing' : ''}`}
                role="region"
                aria-label="Shelf note content"
                tabIndex={0}
              >
                {shelfCanvasLoading ? (
                  <p className="cv-saved-library-empty" role="status">Loading note content…</p>
                ) : shelfCanvasError && !shelfCanvasConflict ? (
                  <div className="cv-shelf-notes-error" role="alert">
                    {shelfCanvasError}
                  </div>
                ) : (
                  <>
                    {shelfCanvasConflict && shelfCanvasError && (
                      <div className="cv-shelf-notes-error" role="alert">
                        {shelfCanvasError} Your local edits remain below, but cannot be saved against this stale revision.
                        <button
                          type="button"
                          className="text-button"
                          onClick={() => void openShelfNoteInCanvas(shelfCanvasNote)}
                        >Reload latest and discard local edits</button>
                      </div>
                    )}
                    {shelfCanvasEditing && shelfCanvasDraft ? (
                      <div className="cv-editor">
                        <div className="cv-editor-toolbar">
                          <span>Shelf note editing · saved as a new revision</span>
                          <span>
                            {new DOMParser().parseFromString(shelfCanvasDraft.body, 'text/html')
                              .body.textContent?.length ?? 0} characters
                          </span>
                        </div>
                        <div className="cv-document-rich-editor">
                          <RichTextEditor
                            key={shelfCanvasNote.note_id}
                            content={shelfCanvasDraft.body}
                            onChange={body => setShelfCanvasDraft(current => current
                              ? { ...current, body }
                              : current)}
                            editorLabel="Shelf note content"
                          />
                        </div>
                      </div>
                    ) : (
                      <div
                        className="cv-markdown-preview shelf-note-preview"
                        dangerouslySetInnerHTML={{
                          __html: (shelfCanvasDraft?.body ?? shelfCanvasNote.body) ||
                            '<p class="muted">Nothing to preview.</p>',
                        }}
                      />
                    )}
                  </>
                )}
              </div>
            </>
          ) : !selected ? (
            <div className="cv-empty-main">
              <Icon name="panel" size={34} />
              <h2>Your working canvas</h2>
              <p>Save a response or generated artifact to preview, edit and compare it here.</p>
              <div className="cv-empty-actions">
                <button type="button" className="cv-small-action" disabled={!hasAssistantMessage} onClick={() => void createFromLatestMessage()}>
                  Add latest answer
                </button>
                <button type="button" className="cv-small-action" onClick={createDocument}>Create document</button>
              </div>
              <div className="cv-starters" aria-label="Starter prompts">
                {STARTER_TEMPLATES.map(t => (
                  <button
                    key={t.label}
                    type="button"
                    className="cv-starter"
                    onClick={() => void host.askRama(t.prompt, host.projectIdFor(st.activeThreadId))}
                  >
                    <Icon name={t.icon} size={13} /> {t.label}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <>
              <div className="cv-artifact-heading">
                <div className="cv-artifact-title">
                  {titleEditing ? (
                    <form className="cv-title-editor" onSubmit={submitTitleEdit}>
                      <input
                        autoFocus
                        required
                        value={titleDraft}
                        onFocus={event => event.currentTarget.select()}
                        onChange={event => setTitleDraft(event.target.value)}
                        aria-label="Artifact title"
                        maxLength={120}
                      />
                      <button type="submit" className="cv-title-edit-button" aria-label="Save title" title="Save title">
                        <Icon name="check" size={14} />
                      </button>
                      <button type="button" className="cv-title-edit-button" onClick={() => setTitleEditing(false)} aria-label="Cancel title edit" title="Cancel">
                        <Icon name="close" size={14} />
                      </button>
                    </form>
                  ) : (
                    <div className="cv-title-display">
                      <h2 title={selected.title}>
                        <button type="button" className="cv-title-text" onClick={beginTitleEdit} aria-label="Edit artifact title">
                          {selected.title || 'Untitled artifact'}
                        </button>
                      </h2>
                    </div>
                  )}
                  <small>
                    Updated {clockTime(selected.updatedAt)}
                    {selected.threadId && selected.messageId && (
                      <>
                        {' · '}
                        <button type="button" className="cv-source-link" onClick={() => void jumpToSourceMessage()} title="Jump to the chat message this artifact came from">
                          <Icon name="chat" size={11} /> from chat
                        </button>
                      </>
                    )}
                  </small>
                </div>
                <div className="cv-artifact-heading-actions">
                  <button
                    type="button"
                    className={`cv-content-edit-button${mode === 'edit' ? ' is-active' : ''}`}
                    onClick={() => changeMode(mode === 'edit' ? 'preview' : 'edit')}
                    aria-label={mode === 'edit' ? 'Preview artifact' : 'Edit artifact'}
                    title={mode === 'edit' ? 'Preview artifact' : 'Edit artifact'}
                    aria-pressed={mode === 'edit'}
                  >
                    <Icon name="edit-mark" size={14} />
                  </button>
                  {dirty && <span className="cv-dirty-indicator" role="status">Unsaved changes</span>}
                </div>
              </div>

              <div
                ref={bodyRef}
                className={`cv-body${mode === 'edit' && selected.canvasKind === 'document' ? ' is-document-editing' : ''}`}
                role="region"
                aria-label="Artifact content"
                tabIndex={0}
              >
                <ErrorBoundary key={`${selectedKey ?? 'none'}-${mode}`} label="artifact" meta={{ view: 'canvas', kind: selected.canvasKind }}>
                  {mode === 'preview' && (
                    <ArtifactPreview item={selected} content={savedContent} dark={dark} />
                  )}

                  {mode === 'edit' && (
                    <div className="cv-editor">
                      <div className="cv-editor-toolbar">
                        <span>
                          {selected.canvasKind === 'document'
                            ? 'Document editing · saved as a new version'
                            : 'Code editing · saved as a new version'}
                        </span>
                        <span>{working.length.toLocaleString()} characters</span>
                      </div>
                      {selected.canvasKind === 'document' ? (
                        <div className="cv-document-rich-editor">
                          <RichTextEditor
                            content={working}
                            contentFormat="markdown"
                            onChange={markdown => updateDraft(selected.id, markdown)}
                            autoFocus
                            editorLabel="Edit document"
                            placeholder="Start writing…"
                          />
                        </div>
                      ) : (
                        <CodeEditorField
                          value={unwrapFence(working)}
                          onChange={value => updateDraft(selected.id, rewrap(value))}
                          language={artifactLanguageFor(selected)}
                          dark={dark}
                          label="Edit artifact content"
                        />
                      )}
                      {selected.canvasKind === 'math' && (
                        <div className="cv-split-preview">
                          <MathPreview source={unwrapFence(working)} />
                        </div>
                      )}
                    </div>
                  )}

                  {mode === 'versions' && (
                    <section className="cv-history">
                      <div className="cv-section-intro">
                        <h3>Version history</h3>
                        <p>Every saved change is kept as a separate version.</p>
                      </div>
                      <VersionList
                        item={selected}
                        selected={compareVersion}
                        onSelect={setCompareVersion}
                      />
                      {selectedVersion && (
                        <div className="cv-version-actions">
                          <button
                            type="button"
                            className="cv-secondary"
                            onClick={() => changeMode('compare')}
                          >
                            Compare with current
                          </button>
                          <button
                            type="button"
                            className="cv-primary"
                            onClick={() => restoreVersion(selectedVersion.n)}
                            disabled={selectedVersion.content === selected.content}
                          >
                            Restore as new version
                          </button>
                        </div>
                      )}
                    </section>
                  )}

                  {mode === 'compare' && (
                    <section className="cv-compare">
                      <div className="cv-section-intro">
                        <h3>Compare versions</h3>
                        <p>Select a previous version to compare it with the current one.</p>
                      </div>
                      <select
                        aria-label="Previous version to compare"
                        value={compareVersion ?? ''}
                        onChange={event => setCompareVersion(
                          event.target.value ? Number(event.target.value) : null,
                        )}
                      >
                        <option value="">Choose a version</option>
                        {versions
                          .filter(version => version.content !== selected.content)
                          .map(version => (
                            <option key={version.n} value={version.n}>
                              {version.label} · {clockTime(version.savedAt)}
                            </option>
                          ))}
                      </select>
                      {selectedVersion ? (
                        <CompareView before={selectedVersion.content} after={selected.content} language={artifactLanguageFor(selected)} />
                      ) : (
                        <p className="cv-empty">Choose a previous version to see the changes.</p>
                      )}
                    </section>
                  )}
                </ErrorBoundary>
              </div>

              {customEditOpen && (
          <form
            className="cv-custom-edit"
            onSubmit={event => {
              event.preventDefault()
              const instruction = customEditText.trim()
              if (instruction) void runAiEdit(instruction)
              setCustomEditText('')
              setCustomEditOpen(false)
            }}
          >
            <input
              autoFocus
              value={customEditText}
              onChange={event => setCustomEditText(event.target.value)}
              placeholder='Describe the edit (e.g. "translate to Spanish", "turn into a checklist")'
              aria-label="Custom AI edit instruction"
            />
            <button type="submit" className="cv-footer-button" disabled={!customEditText.trim()}>Apply</button>
            <button type="button" className="cv-footer-button" onClick={() => { setCustomEditOpen(false); setCustomEditText('') }}>Cancel</button>
          </form>
        )}
        {pendingEdit && pendingEdit.artifactId === selected?.id && selected && (
          <div className="cv-edit-review" role="region" aria-label="AI edit review">
            <div className="cv-edit-review-head">
              <strong>AI edit ready</strong>
              <span>{pendingEdit.summary}</span>
            </div>
            <div className="cv-edit-review-diff">
              <CompareView before={working} after={pendingEdit.content} language={artifactLanguageFor(selected)} />
            </div>
            {editHunks.length > 1 && (
              <div className="cv-hunk-bar" role="group" aria-label="Per-hunk accept or reject">
                {editHunks.map((h, idx) => {
                  const rejected = rejectedHunks.has(idx)
                  return (
                    <button
                      key={idx}
                      type="button"
                      className={`cv-hunk-toggle${rejected ? ' is-rejected' : ''}`}
                      onClick={() => toggleHunk(idx)}
                      aria-pressed={rejected}
                      title={rejected ? 'Hunk keeps original text — click to accept the edit' : 'Hunk accepts the edit — click to keep original'}
                    >
                      Hunk {idx + 1} <span className="cv-added">+{h.added}</span> <span className="cv-removed">−{h.removed}</span>
                      {rejected ? ' · keep original' : ''}
                    </button>
                  )
                })}
              </div>
            )}
            <div className="cv-edit-review-actions">
              <button type="button" className="cv-footer-button" onClick={acceptEdit}>
                <Icon name="check" size={14} /> Accept as new version
              </button>
              <button type="button" className="cv-footer-button" onClick={rejectEdit}>
                <Icon name="close" size={14} /> Reject
              </button>
            </div>
          </div>
        )}
        {jobs.length > 0 && (
          <div className="cv-jobs" role="status" aria-label="Artifact jobs">
            {jobs.slice(-4).map(job => (
              <div key={job.id} className={`cv-job cv-job-${job.status}`}>
                <span className="cv-job-label">{job.label}</span>
                <span className="cv-job-status">
                  {job.status === 'queued' ? 'queued' : job.status === 'running' ? (job.progress ?? 'running') : job.status}
                </span>
                {(job.status === 'queued' || job.status === 'running') && (
                  <button type="button" className="cv-job-cancel" onClick={() => cancelJob(job.id)} aria-label={`Cancel ${job.label}`}>×</button>
                )}
                {job.status === 'error' && job.error && <span className="cv-job-error" title={job.error}>failed</span>}
              </div>
            ))}
            {jobs.some(j => j.status === 'done' || j.status === 'error' || j.status === 'cancelled') && (
              <button type="button" className="cv-job-clear" onClick={clearFinishedJobs}>Clear</button>
            )}
          </div>
        )}
        <footer className={`cv-footer${mode === 'edit' ? ' is-editing' : ''}`}>
          <span className="cv-footer-meta" role="status">
            {working.split('\n').length} lines
            {dirty ? ' · Unsaved' : ' · Saved'}
          </span>
          {mode === 'edit' && (
            <>
              <input
                className="cv-version-label"
                value={versionLabel}
                onChange={event => setVersionLabel(event.target.value)}
                placeholder="Version label"
                aria-label="Version label"
                maxLength={80}
              />
              <button type="button" className="cv-secondary" onClick={discard} disabled={!dirty}>
                Discard
              </button>
              <button type="button" className="cv-primary" onClick={save} disabled={!dirty}>
                <Icon name="check" size={14} />
                Save version
              </button>
            </>
          )}
        </footer>
        {exportProgress && (
          <div className="cv-export-progress" role="status" aria-live="polite">
            <span>{exportProgress.detail}</span>
            <progress max={1} value={exportProgress.ratio} aria-label="Export progress" />
            <button type="button" onClick={() => exportController.current?.abort()}>Cancel</button>
          </div>
        )}
        {pendingExport && (
          <ExportPreflight
            report={pendingExport.outcome.preflight}
            onConfirm={() => {
              finishExport(fromOutcome(pendingExport.outcome), pendingExport.source, pendingExport.format)
              setPendingExport(null)
            }}
            onCancel={() => setPendingExport(null)}
          />
        )}
            </>
          )}
          {shelfCanvasFooterNote && (
            <footer className={`cv-footer${shelfCanvasDraft ? ' is-editing' : ''}`}>
              <span className="cv-footer-meta" role="status">
                Revision {shelfCanvasFooterNote.current_revision} · {shelfCanvasDirty ? 'Unsaved' : 'Saved'}
              </span>
              {shelfCanvasDraft && (
                <>
                  <input
                    className="cv-version-label"
                    value={shelfCanvasDraft.versionLabel}
                    onChange={event => setShelfCanvasDraft(current => current
                      ? { ...current, versionLabel: event.target.value }
                      : current)}
                    placeholder="Version label"
                    aria-label="Version label"
                    maxLength={80}
                  />
                  <button
                    type="button"
                    className="cv-secondary"
                    onClick={cancelShelfNoteEdit}
                    disabled={!shelfCanvasDirty || shelfCanvasSaving}
                  >
                    Discard
                  </button>
                  <button
                    type="button"
                    className="cv-primary"
                    onClick={() => void saveShelfNoteEdit()}
                    disabled={!shelfCanvasDirty || shelfCanvasSaving || shelfCanvasConflict}
                  >
                    <Icon name="check" size={14} />
                    {shelfCanvasSaving ? 'Saving…' : 'Save version'}
                  </button>
                </>
              )}
            </footer>
          )}
        </main>
          {(libraryExpanded || shelfNotesExpanded) && <section
            className="cv-saved-library is-expanded"
            style={{ '--cv-library-width': `${libraryWidth}px` } as React.CSSProperties}
            aria-label={shelfNotesExpanded ? 'Shelf notes' : 'Saved artifacts'}
          >
            {(libraryExpanded || shelfNotesExpanded) && (
              <div
                className="cv-saved-library-resizer"
                role="separator"
                aria-orientation="vertical"
                aria-label={`Resize ${shelfNotesExpanded ? 'Shelf notes' : 'saved artifacts'} panel`}
                aria-valuemin={MIN_LIBRARY_WIDTH}
                aria-valuemax={MAX_LIBRARY_WIDTH}
                aria-valuenow={libraryWidth}
                tabIndex={0}
                onPointerDown={onLibraryResizeStart}
                onPointerMove={onLibraryResizeMove}
                onPointerUp={onLibraryResizeEnd}
                onPointerCancel={onLibraryResizeEnd}
                onKeyDown={onLibraryResizeKey}
              />
            )}
            <div className="cv-saved-library-heading">
              <span>{shelfNotesExpanded ? 'Shelf notes' : 'Saved artifacts'}</span>
              <small>{shelfNotesExpanded ? shelfNoteItems.length : items.length}</small>
            </div>
            {libraryExpanded ? (
              <div
                id="cv-saved-library-list"
                className="cv-saved-library-list"
                ref={libraryRef}
                role="list"
                aria-label="All saved artifacts, newest first"
                onKeyDown={onLibraryKeyDown}
              >
                {items.length ? (
                  <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
                    {virtualizer.getVirtualItems().map(vRow => {
                      const item = items[vRow.index]
                      const isSelected = selected?.id === item.id
                      const inActiveCanvas = activeItems.some(active => active.id === item.id)
                      return (
                        <div
                          key={item.id}
                          ref={virtualizer.measureElement}
                          data-index={vRow.index}
                          role="listitem"
                          className={`cv-artifact-row${isSelected ? ' is-active' : ''}`}
                          onMouseEnter={() => prefetchArtifact(item)}
                          style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${vRow.start}px)` }}
                        >
                          <button
                            type="button"
                            id={`cv-opt-${item.id}`}
                            className="cv-artifact-select"
                            aria-pressed={isSelected}
                            tabIndex={isSelected ? 0 : -1}
                            onClick={() => selectItem(item)}
                            onFocus={() => prefetchArtifact(item)}
                          >
                            <span className="cv-item-icon"><Icon name={artifactIconFor(item)} size={16} /></span>
                            <span className="cv-item-copy">
                              <strong>{item.title || 'Untitled artifact'}</strong>
                              <small>{artifactKindLabel(item)} · {clockTime(item.updatedAt)}{inActiveCanvas ? ' · In active canvas' : ''}</small>
                            </span>
                            {isSelected && <span className="cv-item-active-dot" />}
                          </button>
                          <DropdownMenu.Root
                            open={openLibraryMenuId === item.id}
                            onOpenChange={open => {
                              if (open) {
                                selectItem(item)
                                setOpenLibraryMenuId(item.id)
                              } else if (openLibraryMenuId === item.id) {
                                setOpenLibraryMenuId(null)
                              }
                            }}
                          >
                            <DropdownMenu.Trigger asChild>
                              <button
                                type="button"
                                className="cv-library-item-menu"
                                aria-label={`Options for ${item.title || 'Untitled artifact'}`}
                                title="Artifact options"
                              >
                                <Icon name="more" size={15} />
                              </button>
                            </DropdownMenu.Trigger>
                            <DropdownMenu.Portal>{renderArtifactActions(true)}</DropdownMenu.Portal>
                          </DropdownMenu.Root>
                        </div>
                      )
                    })}
                  </div>
                ) : (
                  <p className="cv-saved-library-empty">Saved artifacts will appear here, newest first.</p>
                )}
              </div>
            ) : (
              <div
                id="cv-shelf-notes-list"
                className="cv-saved-library-list cv-shelf-notes-list"
                role="list"
                aria-label="Shelf notes arranged by folder"
              >
                {shelfNotesLoading && <p className="cv-saved-library-empty" role="status">Loading Shelf notes…</p>}
                {shelfNotesError && <p className="cv-shelf-notes-error" role="alert">{shelfNotesError}</p>}
                {!shelfNotesLoading && !shelfNotesError && shelfNoteItems.length === 0 && shelfFolders.length === 0 && (
                  <p className="cv-saved-library-empty">No Shelf notes or folders yet.</p>
                )}
                {shelfFolderRows.map(({ folder, depth }) => (
                  <div key={folder.folder_id}>
                    <div className="cv-shelf-folder-row" role="listitem" style={{ paddingLeft: 8 + depth * 14 }}>
                      <span className="cv-item-icon"><Icon name="folder" size={15} /></span>
                      <span className="cv-item-copy"><strong>{folder.name}</strong><small>Folder</small></span>
                    </div>
                    {shelfNoteItems
                      .filter(note => note.folder_id === folder.folder_id)
                      .map(note => renderShelfNoteRow(note, depth + 1))}
                  </div>
                ))}
                {shelfNoteItems.some(note => !note.folder_id || !shelfFolderIds.has(note.folder_id)) && (
                  <>
                    <div className="cv-shelf-folder-row" role="listitem">
                      <span className="cv-item-icon"><Icon name="folder" size={15} /></span>
                      <span className="cv-item-copy"><strong>Unfiled</strong><small>Folder</small></span>
                    </div>
                    {shelfNoteItems
                      .filter(note => !note.folder_id || !shelfFolderIds.has(note.folder_id))
                      .map(note => renderShelfNoteRow(note))}
                  </>
                )}
                {!shelfNotesLoading && !shelfNotesError && shelfNoteItems.length === 0 && shelfFolders.length > 0 && (
                  <p className="cv-saved-library-empty">No notes in these folders yet.</p>
                )}
              </div>
            )}
          </section>}
      </div>
      {shelfNoteDialog && (
        <SaveToShelfDialog
          state={shelfNoteDialog}
          onChange={patch => setShelfNoteDialog(current => current ? { ...current, ...patch } : current)}
          onSubmit={event => void saveDocumentToShelf(event)}
          onClose={() => setShelfNoteDialog(null)}
        />
      )}
    </aside>
  )
}

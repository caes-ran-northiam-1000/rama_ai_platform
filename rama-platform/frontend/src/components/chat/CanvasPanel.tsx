import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent as ReactFormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  useSyncExternalStore,
} from 'react'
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
  parseFence,
  selectThreadItems,
  syncState,
  unwrapFence,
  versionOf,
  type CanvasItem,
  type CanvasMode,
} from '../../lib/chat/canvas'
import { copyText } from '../../lib/chat/clipboard'
import { announce } from '../../lib/chat/announcer'
import { clockTime } from '../../lib/chat/time'
import { useCanvasHost } from '../../lib/chat/canvas-host'
import { createDraftStorage, useLocalDrafts } from '../../hooks/useLocalDrafts'
import Icon, { type IconName } from '../common/Icon'
import RichTextEditor from '../shelf/RichTextEditor'
import { useCanvasWorkspace } from '../../hooks/useCanvasWorkspace'
import { useDiffLines } from '../../lib/chat/useDiffLines'
import { api } from '../../lib/api/client'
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

const MODES: { id: CanvasMode; label: string; icon: IconName }[] = [
  { id: 'preview', label: 'Preview', icon: 'panel' },
  { id: 'edit', label: 'Edit', icon: 'edit' },
  { id: 'versions', label: 'Versions', icon: 'refresh' },
  { id: 'compare', label: 'Compare', icon: 'branch' },
]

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
            role="listitem"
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

  const items = useMemo(
    () => selectThreadItems(st.artifacts, st.activeThreadId),
    [st.artifacts, st.activeThreadId],
  )

  const workspace = useCanvasWorkspace(st.activeThreadId)
  const { selectedId, setSelectedId, mode, setMode, width, setWidth } = workspace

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
  const [menuOpen, setMenuOpen] = useState(false)
  const [panelWidth, setPanelWidth] = useState(width)
  const [resizing, setResizing] = useState(false)

  const panelRef = useRef<HTMLElement>(null)
  const libraryRef = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{ startX: number; startWidth: number } | null>(null)

  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => libraryRef.current,
    estimateSize: () => 52,
    overscan: 8,
  })

  const effectiveId = items.some(item => item.id === selectedId)
    ? selectedId
    : items[0]?.id ?? null
  const selected = items.find(item => item.id === effectiveId) ?? null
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

  useEffect(() => () => document.body.classList.remove('cv-resizing'), [])

  const changeMode = (nextMode: CanvasMode) => {
    flushDraft()
    setMode(nextMode)
  }

  const selectItem = (item: CanvasItem) => {
    if (item.id === selectedKey) return
    flushDraft()
    setSelectedId(item.id)
    setMode('preview')
    setCompareVersion(null)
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
    setMenuOpen(false)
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
    setMenuOpen(false)
  }

  const shareArtifact = async () => {
    if (!selected) return
    try {
      const share = await api.artifacts.share(selected.id)
      const url = `${window.location.origin}/share/${share.token}`
      await navigator.clipboard.writeText(url).catch(() => undefined)
      announce(`Share link copied — anyone with the link can view "${selected.title}".`)
      setMenuOpen(false)
    } catch {
      announce('Sharing is not available yet — the server may need a restart.', 'assertive')
    }
  }

  const revokeShares = async () => {
    if (!selected) return
    try {
      const shares = await api.artifacts.listShares(selected.id)
      const live = shares.filter(sh => !sh.revoked_at)
      if (!live.length) { announce('No active share links for this artifact.'); return }
      await Promise.all(live.map(sh => api.artifacts.revokeShare(selected.id, sh.token).catch(() => undefined)))
      announce(`Revoked ${live.length} share link${live.length === 1 ? '' : 's'}.`)
    } catch {
      announce('Could not load share links.', 'assertive')
    }
    setMenuOpen(false)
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
    setMenuOpen(false)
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
    dragRef.current = { startX: event.clientX, startWidth: width }
    setResizing(true)
    document.body.classList.add('cv-resizing')
  }

  const onHandleMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag) return
    const next = drag.startWidth + (drag.startX - event.clientX)
    setWidth(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, next)))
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
      if (mode === 'edit') save()
      return
    }
    if (event.key === 'Escape' && onClose && !isEditableTarget(event.target)) {
      onClose()
    }
  }

  const onLibraryKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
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

  const hasAssistantMessage = latestAnswer !== undefined

  const librarySelect = (
    <select
      className="cv-switcher-select"
      aria-label="Choose artifact"
      value={selected?.id ?? ''}
      onChange={event => {
        const item = items.find(candidate => candidate.id === event.target.value)
        if (item) selectItem(item)
      }}
    >
      {items.map(item => (
        <option key={item.id} value={item.id}>
          {item.title || 'Untitled artifact'} · {artifactKindLabel(item)}
        </option>
      ))}
    </select>
  )

  return (
    <aside
      ref={panelRef}
      tabIndex={-1}
      className="cv-panel"
      style={{ width: `min(${width}px, 92vw)` }}
      aria-label="Canvas workspace"
      onKeyDown={onPanelKeyDown}
    >
      <div
        className={`cv-resize-handle${resizing ? ' is-active' : ''}`}
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize Canvas"
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={MAX_WIDTH}
        aria-valuenow={width}
        tabIndex={0}
        onPointerDown={onHandleDown}
        onPointerMove={onHandleMove}
        onPointerUp={onHandleUp}
        onPointerCancel={onHandleUp}
        onKeyDown={event => {
          if (event.key === 'ArrowLeft') setWidth(value => Math.min(MAX_WIDTH, value + 24))
          if (event.key === 'ArrowRight') setWidth(value => Math.max(MIN_WIDTH, value - 24))
        }}
      />

      <header className="cv-header">
        <div className="cv-heading">
          <span className="cv-mark"><Icon name="panel" size={17} /></span>
          <div>
            <strong>Canvas</strong>
            <small>{items.length} artifact{items.length === 1 ? '' : 's'} in this workspace</small>
          </div>
        </div>
        <div className="cv-header-actions">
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

      <div className={`cv-workspace${compact ? ' is-compact' : ''}`}>
        {compact && items.length > 0 && (
          <div className="cv-switcher">{librarySelect}</div>
        )}

        {(!compact || items.length === 0) && (
          <nav className="cv-library" aria-label="Canvas artifacts">
            <div className="cv-library-heading">
              <span>WORKSPACE</span>
              <span>{items.length}</span>
            </div>

            {items.length === 0 ? (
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
              <div
                className="cv-library-list"
                ref={libraryRef}
                role="listbox"
                aria-label="Artifacts"
                onKeyDown={onLibraryKeyDown}
              >
                <div style={{ height: virtualizer.getTotalSize(), position: 'relative' }}>
                  {virtualizer.getVirtualItems().map(vRow => {
                    const item = items[vRow.index]
                    const isSelected = selected?.id === item.id
                    return (
                      <div
                        key={item.id}
                        id={`cv-opt-${item.id}`}
                        ref={virtualizer.measureElement}
                        data-index={vRow.index}
                        role="option"
                        aria-selected={isSelected}
                        aria-setsize={items.length}
                        aria-posinset={vRow.index + 1}
                        tabIndex={isSelected ? 0 : -1}
                        className={`cv-library-item${isSelected ? ' is-active' : ''}`}
                        onClick={() => selectItem(item)}
                        onMouseEnter={() => prefetchArtifact(item)}
                        onFocus={() => prefetchArtifact(item)}
                        style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${vRow.start}px)` }}
                      >
                        <span className="cv-item-icon">
                          <Icon name={artifactIconFor(item)} size={16} />
                        </span>
                        <span className="cv-item-copy">
                          <strong>{item.title || 'Untitled artifact'}</strong>
                          <small>{artifactKindLabel(item)}</small>
                        </span>
                        {isSelected && <span className="cv-item-active-dot" />}
                      </div>
                    )
                  })}
                </div>
              </div>
            )}
          </nav>
        )}

        <main className="cv-main">
          {!selected ? (
            <div className="cv-empty-main">
              <Icon name="panel" size={34} />
              <h2>Your working canvas</h2>
              <p>Save a response or generated artifact to preview, edit and compare it here.</p>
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
                      <h2 title={selected.title}>{selected.title || 'Untitled artifact'}</h2>
                      <button type="button" className="cv-title-edit-button" onClick={beginTitleEdit} aria-label="Rename artifact" title="Rename artifact">
                        <Icon name="edit" size={14} />
                      </button>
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
                <DropdownMenu.Root open={menuOpen} onOpenChange={setMenuOpen}>
                  <DropdownMenu.Trigger asChild>
                    <button
                      type="button"
                      className="cv-mode-more"
                      aria-label="Artifact actions"
                      title="Artifact actions"
                    >
                      <Icon name="more" size={14} />
                    </button>
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content className="menu-pop down end" align="end" sideOffset={6} aria-label="Artifact actions">
                      <DropdownMenu.Label className="menu-label">View</DropdownMenu.Label>
                      <DropdownMenu.RadioGroup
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
                          <DropdownMenu.SubContent className="menu-pop" sideOffset={6} alignOffset={-5} aria-label="Export artifact as">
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
                            <DropdownMenu.SubContent className="menu-pop" sideOffset={6} alignOffset={-5} aria-label="AI edit artifact">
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
                      <DropdownMenu.Label className="menu-label">Artifact</DropdownMenu.Label>
                      <DropdownMenu.Item onSelect={() => { if (selected) { host.branch(selected.id); announce('Branched as a new artifact.'); setMenuOpen(false) } }}>
                        <Icon name="branch" size={14} />
                        Branch as new artifact
                      </DropdownMenu.Item>
                      <DropdownMenu.Separator />
                      <DropdownMenu.Item onSelect={() => void shareArtifact()}>
                        <Icon name="link" size={14} />
                        Copy share link
                      </DropdownMenu.Item>
                      <DropdownMenu.Item onSelect={() => void revokeShares()}>
                        <Icon name="trash" size={14} />
                        Revoke share links
                      </DropdownMenu.Item>
                      <DropdownMenu.Separator />
                      <DropdownMenu.Item className="danger" onSelect={removeArtifact}>
                        <Icon name="trash" size={14} />
                        Delete artifact
                      </DropdownMenu.Item>
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>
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
        </main>
      </div>
    </aside>
  )
}

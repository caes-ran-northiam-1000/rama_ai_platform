/**
 * Composer — the primary message input for the Rama platform chat.
 *
 * Features:
 * - Auto-growing textarea with keyboard shortcuts (Enter to send, Shift+Enter for newline)
 * - Per-conversation context settings (scope/depth/collections) persisted to localStorage
 * - File attachments (text, images with OCR, audio with STT, links to Sources)
 * - Slash commands and @mentions autocomplete
 * - Voice input (browser dictation + push-to-talk audio recording)
 * - Prompt templates and translation instructions
 * - Edit-and-resend with conversation branching
 * - Failed send retry banner
 * - Drag-and-drop visual feedback
 * - Token estimate display
 *
 * This component is an orchestrator — it delegates to specialized hooks and
 * sub-components for context management, autocomplete, voice input, and
 * attachment rendering.
 */
import { useEffect, useMemo, useRef, useState, useCallback, useTransition } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import type { Attachment } from '../../types'
import { api } from '../../lib/api/client'
import Icon from '../common/Icon'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import { useComposerContext } from './useComposerContext'
import { useAudioRecording } from './useAudioRecording'
import { useDictation } from './useDictation'
import { useAutocomplete } from './useAutocomplete'
import { ContextSettingsPopover } from './ContextSettingsPopover'
import { ContextMeter } from './ContextMeter'
import { AttachmentChip } from './AttachmentChip'
import { AutocompleteMenu } from './AutocompleteMenu'
import { VoiceInputPanel } from './VoiceInputPanel'
import VoiceConversation from './VoiceConversation'
import SendQueueBar from '../chat/SendQueueBar'
import ShortcutsDialog from '../common/ShortcutsDialog'
import { sendQueue, MAX_QUEUED } from '../../lib/chat/sendQueue'
import { announce } from '../../lib/chat/announcer'
import { useStopGeneration } from '../../lib/chat/useStopGeneration'
import {
  sanitizeFileName,
  validateSafeUrl,
  isTextFile,
  isImageFile,
  isAudioFile,
  isVideoFile,
  isDocumentFile,
  mediaRecoveryHint,
  formatTranscriptSegments,
  formatFileSize,
  estimateTokens,
  buildAttachmentContext,
  isAttachmentReady,
  isBareUrl,
} from './utils'
import {
  MAX_COMPOSER_HEIGHT,
  MAX_ATTACHMENT_TEXT_LENGTH,
  TOOL_COOLDOWN_MS,
  DRAFT_DEBOUNCE_MS,
  TRANSLATION_LANGUAGES,
  ATTACHMENT_TOKEN_ESTIMATE,
} from './constants'

interface ComposerProps {
  docked?: boolean
  newChat?: boolean
}

export default function Composer({ docked = true, newChat = false }: ComposerProps) {
  const a = useAppActions()
  const st = useAppState(s => ({ activeThreadId: s.activeThreadId, attachments: s.attachments, drafts: s.drafts, editingMessage: s.editingMessage, messages: s.messages, projects: s.projects, sources: s.sources, streaming: s.streaming, templates: s.templates, threads: s.threads, user: s.user }))
  
  const threadKey = newChat ? 'new' : (st.activeThreadId ?? 'new')

  // ---- Local state ----
  const [value, setValue] = useState(st.drafts[threadKey] ?? '')
  const [isDragging, setIsDragging] = useState(false)
  const [savingTemplate, setSavingTemplate] = useState(false)
  const [templateName, setTemplateName] = useState('')
  const [translating, setTranslating] = useState(false)
  const [language, setLanguage] = useState<string>(TRANSLATION_LANGUAGES[0])
  const [showShortcuts, setShowShortcuts] = useState(false)
  const [voiceModeOpen, setVoiceModeOpen] = useState(false)
  const closeVoiceMode = useCallback(() => setVoiceModeOpen(false), [])
  const [projectId, setProjectId] = useState('')
  const [modelProfiles, setModelProfiles] = useState<Array<{ profile_id: string; name: string; backend: string; model: string; loaded: boolean; health?: string; locality?: string; supports_images?: boolean; max_images_per_request?: number | null }>>([])
  const [selectedModelProfile, setSelectedModelProfile] = useState(() => {
    try { return window.localStorage.getItem('ramaChatModelProfile') ?? '__rama_default__' }
    catch { return '__rama_default__' }
  })

  // ---- Refs ----
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const cameraInputRef = useRef<HTMLInputElement>(null)
  const fileRefs = useRef(new Map<string, File>())
  const appRef = useRef(a)
  appRef.current = a
  const draftTimer = useRef<number | undefined>(undefined)
  const pendingDraft = useRef<{ key: string; text: string } | null>(null)
  const lastToolCall = useRef(0)
  const routeProfileByAttachment = useRef(new Map<string, string>())

  // ---- Hooks ----
  const { ctx, updateCtx } = useComposerContext(threadKey)
  const audio = useAudioRecording(a.showToast)
  const dictation = useDictation(a.showToast)
  const [toolsMenuOpen, setToolsMenuOpen] = useState(false)
  const submittingRef = useRef(false)
  const stop = useStopGeneration()

  // Model choice is request-scoped: Rama keeps the shared corpus/retrieval
  // pipeline, while the selected saved model handles generation for this send.
  useEffect(() => {
    if (!st.user) return
    let cancelled = false
    void api.models.options().then(profiles => {
      if (cancelled) return
      setModelProfiles(profiles)
      const selected = (() => { try { return window.localStorage.getItem('ramaChatModelProfile') } catch { return null } })()
      if (selected && selected !== '__rama_default__' && !profiles.some(profile => profile.profile_id === selected)) {
        setSelectedModelProfile('__rama_default__')
        try { window.localStorage.setItem('ramaChatModelProfile', '__rama_default__') } catch { /* storage may be disabled */ }
      }
    }).catch(() => { if (!cancelled) setModelProfiles([]) })
    return () => { cancelled = true }
  }, [st.user?.user_id])

  const handleModelChange = useCallback((profileId: string) => {
    setSelectedModelProfile(profileId)
    try { window.localStorage.setItem('ramaChatModelProfile', profileId) } catch { /* storage may be disabled */ }
  }, [])

  // Mention pool for @autocomplete
  const mentionPool = useMemo(
    () => Array.from(new Set([
      ...st.sources.map(s => s.title),
      ...st.projects.map(p => p.name),
      ...st.attachments.map(f => f.name),
    ])),
    [st.sources, st.projects, st.attachments],
  )

  // Autocomplete with useTransition for non-urgent filtering
  const [, startTransition] = useTransition()
  const autocomplete = useAutocomplete({
    value,
    onApply: (newValue: string) => {
      startTransition(() => {
        edit(newValue)
      })
    },
    mentionPool,
    templates: st.templates,
    textareaRef,
  })

  const { depth, scopeMode, selected: selectedCollections } = ctx

  // ---- Effects ----

  // Sync value when thread changes
  useEffect(() => {
    setValue(st.drafts[threadKey] ?? '')
  }, [threadKey, st.drafts[threadKey]])

  // Prefill when editing a message
  useEffect(() => {
    if (st.editingMessage) setValue(st.editingMessage.text)
  }, [st.editingMessage])

  // Sync project ID from thread
  useEffect(() => {
    if (!st.editingMessage) {
      setProjectId(newChat ? '' : (st.threads.find(t => t.id === st.activeThreadId)?.projectId ?? ''))
    }
  }, [st.activeThreadId, st.threads, st.editingMessage, newChat])

  // Auto-resize textarea
  useEffect(() => {
    const el = textareaRef.current
    if (el) {
      el.style.height = 'auto'
      el.style.height = `${Math.min(el.scrollHeight, MAX_COMPOSER_HEIGHT)}px`
    }
  }, [value])

  // ---- Draft persistence (debounced) ----
  const flushDraft = useCallback(() => {
    if (draftTimer.current !== undefined) {
      window.clearTimeout(draftTimer.current)
      draftTimer.current = undefined
    }
    const pending = pendingDraft.current
    pendingDraft.current = null
    if (pending) appRef.current.setDraft(pending.key, pending.text)
  }, [])

  const edit = useCallback((next: string) => {
    setValue(next)
    pendingDraft.current = { key: threadKey, text: next }
    if (draftTimer.current !== undefined) window.clearTimeout(draftTimer.current)
    draftTimer.current = window.setTimeout(flushDraft, DRAFT_DEBOUNCE_MS)
  }, [threadKey, flushDraft])

  // Flush draft on unmount, thread change, or page hide (tab close/crash).
  useEffect(() => {
    const onHide = () => flushDraft()
    window.addEventListener('pagehide', onHide)
    return () => {
      window.removeEventListener('pagehide', onHide)
      flushDraft()
    }
  }, [threadKey, flushDraft])

  const saveOriginalAttachment = useCallback(async (file: File, id: string) => {
    if (!st.user) return
    a.updateAttachment(id, { originalStatus: 'saving' })
    try {
      const stored = await api.chat.uploadAttachment(file)
      if (!fileRefs.current.has(id)) {
        await api.chat.deleteAttachment(stored.id).catch(() => undefined)
        return
      }
      a.updateAttachment(id, {
        originalStatus: 'saved',
        storedAttachment: stored,
      })
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error)
      const note = /\b404\b|not found/i.test(detail)
        ? 'Attachment service unavailable. Restart Rama with the current backend, then retry.'
        : 'Original file could not be saved; retry before sending.'
      a.updateAttachment(id, { originalStatus: 'failed', note })
    }
  }, [a, st.user])

  const requestRoutePlan = useCallback((file: File, id: string, profileId: string) => {
    if (routeProfileByAttachment.current.get(id) === profileId) return
    routeProfileByAttachment.current.set(id, profileId)
    a.updateAttachment(id, { routePending: true })
    const filename = sanitizeFileName(file.name)
    void api.chat.attachmentRoutePlan({
      filename,
      media_type: file.type || 'application/octet-stream',
      size_bytes: file.size,
      model_profile_id: profileId === '__rama_default__' ? undefined : profileId,
    }).then(route => {
      if (routeProfileByAttachment.current.get(id) !== profileId) return
      a.updateAttachment(id, {
        routePlan: route as unknown as Attachment['routePlan'],
        routePending: false,
      })
    }).catch(() => {
      if (routeProfileByAttachment.current.get(id) !== profileId) return
      a.updateAttachment(id, {
        routePlan: {
          plan_id: 'unverified',
          filename,
          media_type: file.type || 'application/octet-stream',
          size_bytes: file.size,
          modality: 'unknown',
          status: 'degraded',
          label: 'Route check unavailable',
          steps: [],
          reasons: ['The server could not verify the attachment route.'],
          alternatives: ['Retry the route check'],
          max_bytes: 25 * 1024 * 1024,
        },
        routePending: false,
      })
    })
  }, [a])

  // ---- File attachment processing ----

  /**
   * Process a single file for attachment: classify by type, read content,
   * and update attachment status. Handles text, image, audio, and link files.
   */
  const processFile = useCallback(async (file: File, id: string) => {
    const safeName = sanitizeFileName(file.name)
    const isImage = isImageFile(file)
    const isVideo = isVideoFile(file)
    const isAudio = !isVideo && isAudioFile(file)
    const selectedProfile = modelProfiles.find(profile => profile.profile_id === selectedModelProfile)
    const maxImages = Math.max(1, Math.min(selectedProfile?.max_images_per_request ?? 4, 16))
    const base: Attachment = {
      id,
      name: safeName,
      kind: isImage ? 'image' : isAudio ? 'audio' : 'file',
      size: formatFileSize(file.size),
      byteSize: file.size,
      mediaType: file.type || 'application/octet-stream',
      url: isImage ? URL.createObjectURL(file) : undefined,
      status: 'reading',
      routePending: true,
    }
    a.addAttachment(base)
    fileRefs.current.set(id, file)
    if (st.user) void saveOriginalAttachment(file, id)
    requestRoutePlan(file, id, selectedModelProfile)

    const documentFile = isDocumentFile(file)
    const textFile = isTextFile(file)

    if (isVideo) {
      a.updateAttachment(id, { status: 'reading', note: 'Sampling video frames locally…' })
      try {
        const usedImageSlots = a.attachments.filter(attachment =>
          attachment.kind === 'image' && attachment.status !== 'failed' &&
          attachment.status !== 'unsupported').length
        const availableFrameSlots = Math.min(4, maxImages - usedImageSlots)
        if (availableFrameSlots < 1) {
          a.updateAttachment(id, { status: 'unsupported', note: `The selected model accepts ${maxImages} images per request; remove an image or choose a model with a higher image limit.` })
          return
        }
        const res = await api.chat.mediaVideoFrames(file, safeName, availableFrameSlots) as {
          status?: string; duration_s?: number; sampling_strategy?: string
          scene_timestamps_s?: number[]; scene_detection_note?: string
          frames?: Array<{
            name?: string; timestamp_s?: number; mime_type?: string; data?: string
          }>; audio_transcript?: string; audio_transcript_segments?: unknown
          audio_note?: string; error?: string
        }
        if (res?.status !== 'ok' || !res.frames?.length) {
          a.updateAttachment(id, {
            status: 'unsupported',
            note: mediaRecoveryHint(res?.error ?? 'Video analysis is unavailable.', 'video'),
          })
          return
        }
        const frameLabels: string[] = []
        for (const [index, frame] of res.frames.entries()) {
          if (!frame.data) continue
          const binary = atob(frame.data)
          const bytes = Uint8Array.from(binary, character => character.charCodeAt(0))
          const mimeType = frame.mime_type || 'image/jpeg'
          const frameFile = new File([bytes], `frame-${index + 1}.jpg`, { type: mimeType })
          const frameId = crypto.randomUUID()
          const timestamp = Number(frame.timestamp_s ?? 0)
          const label = `${timestamp.toFixed(2)}s`
          fileRefs.current.set(frameId, frameFile)
          a.addAttachment({
            id: frameId, name: `${safeName} · ${label}`, kind: 'image',
            size: formatFileSize(frameFile.size), url: URL.createObjectURL(frameFile),
            status: 'ready', note: `Sampled locally at ${label}.`,
            text: `Frame at ${label} from ${safeName}.`,
            ...(st.user ? { originalStatus: 'saving' as const } : {}),
          })
          if (st.user) void saveOriginalAttachment(frameFile, frameId)
          frameLabels.push(label)
        }
        const audioText = res.audio_transcript?.trim()
        const timestampedAudioText = formatTranscriptSegments(
          res.audio_transcript_segments, audioText ?? '',
        )
        const audioNote = audioText
          ? ` Audio transcribed locally: ${audioText}`
          : res.audio_note ? ` ${res.audio_note}` : ''
        const sceneContext = res.scene_timestamps_s?.length
          ? ` Detected scene changes near ${res.scene_timestamps_s.map(time => `${time.toFixed(2)}s`).join(', ')}.`
          : ''
        const samplingDescription = res.sampling_strategy === 'scene_changes'
          ? 'detected scene changes'
          : 'even intervals'
        a.updateAttachment(id, {
          status: 'ready',
          note: `${res.scene_detection_note ? `${res.scene_detection_note} ` : ''}Sampled ${frameLabels.length} keyframes locally from ${samplingDescription}.${audioNote}`,
          text: `Video duration: ${Number(res.duration_s ?? 0).toFixed(2)} seconds. Sampled frames at ${frameLabels.join(', ')}.${sceneContext}${audioText ? `\nAudio transcript:\n${timestampedAudioText}` : ''}`,
        })
      } catch {
        a.updateAttachment(id, { status: 'failed', note: 'Could not reach Rama’s local video processor. Check the backend connection, then retry.' })
      }
    } else if (isAudio) {
      a.updateAttachment(id, { status: 'reading', note: 'Transcribing locally…' })
      try {
        const res = await api.chat.mediaTranscribe(file, safeName) as {
          status?: string; text?: string; engine?: string; error?: string; confidence?: number
          segments?: unknown
        }
        if (res?.status === 'ok' && res.text) {
          const label = `transcribed locally via ${res.engine ?? 'local STT'}`
          const transcript = formatTranscriptSegments(res.segments, res.text)
          a.updateAttachment(id, {
            status: 'ready',
            note: `${label}${res.confidence != null ? ` · conf ${res.confidence}` : ''}`,
            text: `--- ${safeName} (${label}) ---\n${transcript}`,
          })
        } else {
          a.updateAttachment(id, {
            status: 'unsupported',
            note: mediaRecoveryHint(res?.error ?? 'Transcription unavailable.', 'audio'),
          })
        }
      } catch {
        a.updateAttachment(id, { status: 'failed', note: 'Could not reach Rama’s local transcription service. Check the backend connection, then retry.' })
      }
    } else if (isImage) {
      const usedImageSlots = a.attachments.filter(attachment =>
        attachment.kind === 'image' && attachment.id !== id &&
        attachment.status !== 'failed' && attachment.status !== 'unsupported').length
      if (usedImageSlots >= maxImages) {
        a.updateAttachment(id, { status: 'unsupported', note: `The selected model accepts ${maxImages} images per request; remove an image or choose a model with a higher image limit.` })
        return
      }
      a.updateAttachment(id, {
        status: 'ready',
        note: 'Image ready for automatic vision analysis.',
      })
    } else if (documentFile) {
      a.updateAttachment(id, { status: 'reading', note: 'Extracting document text locally…' })
      try {
        const res = await api.chat.mediaDocumentText(file) as {
          status?: string; text?: string; error?: string; truncated?: boolean
        }
        if (res?.status === 'ok' && res.text) {
          const extractedText = String(res.text)
          const wasTruncated = res.truncated || extractedText.length > MAX_ATTACHMENT_TEXT_LENGTH
          a.updateAttachment(id, {
            status: 'ready',
            note: `Text extracted locally${wasTruncated ? ' (truncated to fit chat context)' : ''}; original retained with the message.`,
            text: `--- ${safeName} (locally extracted document text) ---\nPage markers such as [Page 3] are source locators. Cite document claims with the matching page marker, and say when a claim cannot be tied to a page.\n\n${extractedText.slice(0, MAX_ATTACHMENT_TEXT_LENGTH)}`,
          })
        } else {
          a.updateAttachment(id, {
            status: 'ready',
            note: `Original file will be retained. Text extraction unavailable: ${res?.error ?? 'unsupported document content.'}`,
          })
        }
      } catch {
        a.updateAttachment(id, { status: 'ready', note: 'Original file will be retained; text extraction is currently unavailable.' })
      }
    } else if (!textFile) {
      a.updateAttachment(id, {
        status: 'ready',
        note: 'Original file will be retained. Content extraction may not be available for this format.',
      })
    } else {
      try {
        const text = await file.slice(0, MAX_ATTACHMENT_TEXT_LENGTH + 1).text()
        const truncated = text.length > MAX_ATTACHMENT_TEXT_LENGTH
        a.updateAttachment(id, {
          text: text.slice(0, MAX_ATTACHMENT_TEXT_LENGTH),
          status: 'ready',
          note: truncated ? 'Text preview is truncated; the original file will be retained with the message.' : undefined,
        })
      } catch {
        a.updateAttachment(id, { status: 'failed', note: 'The file could not be read.' })
      }
    }
  }, [a, modelProfiles, requestRoutePlan, saveOriginalAttachment, selectedModelProfile, st.user])

  useEffect(() => {
    const attachedIds = new Set(st.attachments.map(item => item.id))
    for (const id of routeProfileByAttachment.current.keys()) {
      if (!attachedIds.has(id)) routeProfileByAttachment.current.delete(id)
    }
    for (const item of st.attachments) {
      const file = fileRefs.current.get(item.id)
      if (file) requestRoutePlan(file, item.id, selectedModelProfile)
    }
  }, [requestRoutePlan, selectedModelProfile, st.attachments])

  const retryOriginalUpload = useCallback((id: string) => {
    const file = fileRefs.current.get(id)
    if (!file) {
      a.showToast('The original file is no longer available. Remove it and attach it again.')
      return
    }
    void saveOriginalAttachment(file, id)
  }, [a, saveOriginalAttachment])

  /**
   * Attach one or more files. Files are processed asynchronously.
   */
  const attach = useCallback(async (files: FileList | File[]) => {
    for (const file of Array.from(files)) {
      const id = crypto.randomUUID()
      await processFile(file, id)
    }
  }, [processFile])

  // Listen for drag-and-drop from ChatView
  const attachRef = useRef(attach)
  attachRef.current = attach
  useEffect(() => {
    const drop = (event: Event) => void attachRef.current((event as CustomEvent<File[]>).detail)
    window.addEventListener('atlas-files', drop)
    return () => window.removeEventListener('atlas-files', drop)
  }, [])

  // Drag-and-drop visual feedback
  useEffect(() => {
    const onDragOver = (e: DragEvent) => {
      if (e.dataTransfer?.types.includes('Files')) {
        e.preventDefault()
        setIsDragging(true)
      }
    }
    const onDragLeave = () => setIsDragging(false)
    const onDrop = () => setIsDragging(false)
    window.addEventListener('dragover', onDragOver)
    window.addEventListener('dragleave', onDragLeave)
    window.addEventListener('drop', onDrop)
    return () => {
      window.removeEventListener('dragover', onDragOver)
      window.removeEventListener('dragleave', onDragLeave)
      window.removeEventListener('drop', onDrop)
    }
  }, [])

  // ---- Save link to Sources ----

  /**
   * Register a pasted link as a Sources intake entry.
   */
  const handleSaveLinkToSources = useCallback(async (file: Attachment) => {
    if (!file.url) return
    a.updateAttachment(file.id, {
      status: 'reading',
      note: file.intakeSourceId
        ? 'Resuming source capture and saving its extracted content…'
        : 'Capturing a versioned source and saving its extracted content…',
    })
    let sourceId = file.intakeSourceId
    try {
      if (!sourceId) {
        const registration = await api.intake.register({
          kind: 'url', uri: file.url, name: file.name,
        })
        const source = registration.source && typeof registration.source === 'object'
          ? registration.source as Record<string, unknown>
          : registration
        sourceId = typeof source.source_id === 'string' ? source.source_id : ''
        if (sourceId) a.updateAttachment(file.id, { intakeSourceId: sourceId })
      }
      if (!sourceId) throw new Error('The intake service did not return a source ID.')
      let snapshotId = file.intakeSnapshotId
      let snapshot: Record<string, unknown> = {}
      if (!snapshotId) {
        const capture = await api.intake.capture(sourceId)
        snapshot = capture.snapshot && typeof capture.snapshot === 'object'
          ? capture.snapshot as Record<string, unknown>
          : {}
        snapshotId = typeof snapshot.snapshot_id === 'string'
          ? snapshot.snapshot_id : ''
        if (snapshotId) {
          a.updateAttachment(file.id, {
            intakeSourceId: sourceId, intakeSnapshotId: snapshotId,
          })
        }
      }
      if (!snapshotId) throw new Error('The source was registered but no snapshot was returned.')
      const extracted = await api.intake.content(sourceId, {
        snapshot_id: snapshotId, max_chars: 30_000,
      })
      if (!['complete', 'truncated'].includes(String(extracted.status))
        || typeof extracted.text !== 'string' || !extracted.text.trim()) {
        throw new Error(typeof extracted.error === 'string'
          ? extracted.error : 'The captured source did not contain extractable text.')
      }
      const provenance = extracted.snapshot && typeof extracted.snapshot === 'object'
        ? extracted.snapshot as Record<string, unknown>
        : snapshot
      const contentHash = typeof provenance.content_hash === 'string'
        ? provenance.content_hash : ''
      const artifactContent = [
        `# ${file.name}`,
        '',
        `Source: ${file.url}`,
        `Source ID: ${sourceId}`,
        `Snapshot ID: ${snapshotId}`,
        contentHash ? `SHA-256: ${contentHash}` : '',
        '',
        extracted.text,
      ].filter(Boolean).join('\n')
      const artifact = await api.artifacts.create(
        `${file.name} — captured source`,
        'document',
        artifactContent,
        { source_id: sourceId, source_url: file.url,
          snapshot_id: snapshotId, content_hash: contentHash || null },
      )
      a.updateAttachment(file.id, {
        status: 'ready',
        note: `Captured snapshot ${snapshotId}; extracted text and provenance saved to Files.`,
        text: `--- Captured source: ${file.name} ---\nURL: ${file.url}\nSource ID: ${sourceId}\nSnapshot ID: ${snapshotId}${contentHash ? `\nSHA-256: ${contentHash}` : ''}\n\n${extracted.text}`,
        intakeSourceId: sourceId,
        intakeSnapshotId: snapshotId,
        intakeCaptured: true,
        artifactId: artifact.id,
      })
      a.showToast('URL captured, attached to chat, and saved to Files.')
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error)
      a.updateAttachment(file.id, {
        status: 'unsupported',
        note: `Capture failed: ${detail}. The URL remains attached; retry or open Sources.`,
        intakeSourceId: sourceId,
      })
      a.showToast(`URL capture failed: ${detail}`)
    }
  }, [a])

  // ---- Audio transcript attachment ----

  const handleAttachAudioTranscript = useCallback(() => {
    audio.attachTranscript((text, engine) => {
      a.addAttachment({
        id: crypto.randomUUID(),
        name: 'recording.webm',
        kind: 'file',
        status: 'ready',
        note: engine ?? 'recorded transcript',
        text: `--- recording.webm (${engine ?? 'recorded; transcribed locally'}) ---\n${text.slice(0, MAX_ATTACHMENT_TEXT_LENGTH)}`,
      })
    })
  }, [a, audio])

  // ---- Dictation ----

  const handleDictationDone = useCallback((transcript: string) => {
    if (transcript.trim()) {
      edit(`${value}${value ? ' ' : ''}${transcript.trim()}`)
    }
    dictation.setTranscript('')
    dictation.stopDictation()
  }, [value, edit, dictation])

  // ---- Submit ----

  /**
   * Submit the current message. Handles tool commands, attachments, and
   * context options. The input is cleared immediately on submit — the send
   * is fire-and-forget; failures are handled by the store's failedSends queue.
   */
  const submit = useCallback(async () => {
    if (submittingRef.current) return
    const now = Date.now()

    // Explicit tool invocation — `/tool <name> {json}` (rate-limited, never queued)
    const toolMatch = value.trim().match(/^\/tool\s+(\S+)(?:\s+(\{[\s\S]*\}))?\s*$/)
    if (toolMatch) {
      if (st.streaming) { a.showToast('Tools can run once the current response has finished.'); return }
      if (now - lastToolCall.current < TOOL_COOLDOWN_MS) { a.showToast('Please wait before running another tool.'); return }
      let args: Record<string, unknown> | null = null
      if (toolMatch[2]) {
        try { args = JSON.parse(toolMatch[2]) as Record<string, unknown> }
        catch { a.showToast('Tool args must be valid JSON.'); return }
      }
      lastToolCall.current = now
      edit('')
      void a.runTool(toolMatch[1], args)
      return
    }

    const text = value.trim() ||
      (st.attachments.length
        ? 'Please review the attached context and summarize its key contents, claims and open questions.'
        : '')
    if (!text) return

    // Block if non-link attachments aren't ready
    const unavailable = st.attachments.filter(item => !isAttachmentReady(item))
    if (unavailable.length) {
      a.showToast(
        `Wait for processing, retry saving, or remove these attachments before sending: ${unavailable.map(item => item.name).join(', ')}`,
      )
      return
    }
    const blockedRoutes = st.attachments.filter(item =>
      item.routePlan?.status === 'blocked')
    if (blockedRoutes.length) {
      a.showToast(
        `Blocked attachments: ${blockedRoutes.map(item =>
          `${item.name} — ${(item.routePlan?.reasons ?? []).join(' ')}`
        ).join('; ')}`,
      )
      return
    }

    const attachmentNote = st.attachments.length
      ? `\n\n[Attached context: ${st.attachments.map(item => item.name).join(', ')}]`
      : ''
    const attachmentsText = buildAttachmentContext(st.attachments)
    const storedAttachments = st.attachments.flatMap(item =>
      item.storedAttachment ? [item.storedAttachment] : [])
    const missingOriginals = st.user
      ? st.attachments.filter(item =>
        fileRefs.current.has(item.id) && !item.storedAttachment)
      : []
    if (missingOriginals.length) {
      a.showToast(`Save the original files before sending: ${missingOriginals.map(item => item.name).join(', ')}`)
      return
    }
    const imageAttachments = await Promise.all(st.attachments.flatMap(item => {
      const file = fileRefs.current.get(item.id)
      if (st.user || item.kind !== 'image' || !file || item.status !== 'ready'
          || file.size > 4 * 1024 * 1024) return []
      return [file.arrayBuffer().then(buffer => {
        const bytes = new Uint8Array(buffer)
        let binary = ''
        for (let offset = 0; offset < bytes.length; offset += 0x8000) {
          binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
        }
        return {
        name: item.name, mime_type: file.type || 'image/png',
        attachment_id: item.id, data: btoa(binary),
      }})]
    }))
    const collectionIds = scopeMode === 'all' ? null : scopeMode === 'selected' ? selectedCollections : []
    // Capture before clearing edit state
    const supersedesMessageId = st.editingMessage?.serverId
    const body = text + attachmentNote
    const options = {
      collectionIds,
      useKnowledge: scopeMode !== 'none',
      depth,
      attachmentsText,
      attachmentIds: storedAttachments.map(item => item.id),
      attachments: storedAttachments,
      modelProfileId: selectedModelProfile === '__rama_default__' ? undefined : selectedModelProfile,
      supersedesMessageId,
      routePlans: st.attachments.flatMap(item =>
        item.routePlan ? [item.routePlan as unknown as Record<string, unknown>] : []),
      forceNew: newChat,
      imageAttachments,
    }

    if (st.streaming) {
      if (sendQueue.get().items.length >= MAX_QUEUED) {
        a.showToast(`${MAX_QUEUED} messages are already queued. Wait for Rama to catch up.`)
        return
      }
      const ok = sendQueue.enqueue({
        threadKey,
        text: body,
        projectId: projectId || undefined,
        options,
      })
      if (!ok) {
        a.showToast(`${MAX_QUEUED} messages are already queued. Wait for Rama to catch up.`)
        return
      }
      // Clear the input immediately; the store handles success / failure from here.
      edit('')
      fileRefs.current.clear()
      a.clearAttachments()
      a.cancelEdit()
      flushDraft()
      announce(`Message queued. It will send when the response finishes. ${sendQueue.get().items.length} waiting.`)
      return
    }

    // Clear the input IMMEDIATELY — before the async send. The store's send
    // handles success (clears draft) and failure (queues in failedSends).
    edit('')
    fileRefs.current.clear()
    a.clearAttachments()
    a.cancelEdit()
    flushDraft()

    // Fire-and-forget — do not await. Failures surface via failedSends banner.
    void a.send(body, projectId, options)
  }, [a, value, projectId, scopeMode, selectedCollections, depth, edit, flushDraft,
      selectedModelProfile, st.user, st.attachments, st.streaming, st.editingMessage,
      newChat, threadKey])

  // ---- Keyboard handler ----

  const onKeyDown = useCallback((event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // IME: Enter confirms a candidate and must never send (keyCode 229 covers older Safari)
    if (event.nativeEvent.isComposing || event.keyCode === 229) return
    // Autocomplete menu navigation
    if (autocomplete.handleKeyDown(event)) return

    if (event.key === 'Escape') {
      if (st.editingMessage) { event.preventDefault(); a.cancelEdit(); return }
      if (st.streaming) { event.preventDefault(); stop(); return }
    }

    // ↑ in an empty composer → edit the last message you sent
    if (event.key === 'ArrowUp' && !event.shiftKey && !event.altKey && !event.metaKey && !event.ctrlKey
      && value === '' && !st.streaming) {
      const last = [...st.messages].reverse().find(m => m.role === 'user' && m.serverId)
      if (last) {
        event.preventDefault()
        window.dispatchEvent(new CustomEvent('rama:edit-message', { detail: { id: last.serverId } }))
      }
      return
    }

    // Send on Enter (without Shift). On touch keyboards Enter inserts a
    // newline; Ctrl/⌘+Enter always sends.
    if (event.key === 'Enter') {
      const mod = event.metaKey || event.ctrlKey
      const touch = window.matchMedia?.('(pointer: coarse)')?.matches ?? false
      if (event.shiftKey || (touch && !mod)) return
      event.preventDefault()
      void submit()
    }
  }, [autocomplete, a, value, submit, stop])

  // ---- Paste handler ----

  const onPaste = useCallback((event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    if (event.clipboardData.files.length) {
      event.preventDefault()
      void attach(event.clipboardData.files)
      return
    }
    const pasted = event.clipboardData.getData('text').trim()
    if (isBareUrl(pasted)) {
      const safeUrl = validateSafeUrl(pasted)
      if (safeUrl) {
        a.addAttachment({
          id: crypto.randomUUID(),
          name: safeUrl,
          kind: 'link',
          url: safeUrl,
          status: 'unsupported',
          note: 'Capture this URL in Sources before using it as evidence.',
        })
      }
    }
  }, [attach, a])

  // ---- Template saving ----

  const saveCurrentTemplate = useCallback(() => {
    if (!templateName.trim() || !value.trim()) return
    a.saveTemplate(templateName.trim(), value.trim())
    setTemplateName('')
    setSavingTemplate(false)
  }, [templateName, value, a])

  // ---- Computed values ----

  // Context breakdown for the meter: prior turns count as cached input
  // (prompt-cache reuse); the draft + attachments are fresh input.
  const { historyTokens, inputTokens, tokenEstimate } = useMemo(() => {
    const history = estimateTokens(st.messages.reduce((t, m) => t + m.content.length, 0))
    const input = estimateTokens(value.length) + st.attachments.length * ATTACHMENT_TOKEN_ESTIMATE
    return { historyTokens: history, inputTokens: input, tokenEstimate: history + input }
  }, [value.length, st.messages, st.attachments.length])

  const hasContent = !!value.trim() || !!st.attachments.length

  // ---- Render ----

  const threadTitle = newChat ? 'New chat' : (st.threads.find(t => t.id === st.activeThreadId)?.title || 'New chat')

  const attachmentsReady = st.attachments.every(isAttachmentReady)
  const sendDisabledReason = attachmentsReady
    ? undefined
    : 'Wait for every attachment to finish processing, saving, and capability routing before sending.'

  return (
    <div className={`composer-wrap ${docked ? '' : 'inline'} ${isDragging ? 'drag-over' : ''}`}>
      <div
        className="composer-shell"
        onClick={e => {
          // Clicking chrome (title bar, padding, rails) focuses the input;
          // real controls keep their own behavior.
          const t = e.target as HTMLElement
          if (t.closest('button, input, select, textarea, a, label, [role="button"], [role="menu"], [role="dialog"], .menu-pop, .composer-chip')) return
          textareaRef.current?.focus()
        }}
      >
      <div className="composer-titlebar"><span className="composer-title">{threadTitle}</span></div>
      <SendQueueBar />
      {/* Edit banner */}
      {st.editingMessage && (
        <div className="edit-banner" role="status">
          Editing an earlier message — sending creates a new branch; the original is preserved.
          <button type="button" className="text-button" onClick={a.cancelEdit}>Cancel edit</button>
        </div>
      )}

      <div className={`composer ${isDragging ? 'drag-active' : ''}`}>
        {/* Drag-and-drop overlay */}
        {isDragging && (
          <div className="composer-drop-overlay" role="status">
            Drop files to attach
          </div>
        )}

        {/* Attachments row */}
        {!!st.attachments.length && (
          <div className="attachment-row">
            {st.attachments.map(file => (
              <AttachmentChip
                key={file.id}
                attachment={file}
                onSaveToSources={handleSaveLinkToSources}
                onRetryOriginal={retryOriginalUpload}
                onRemove={(id) => {
                  const stored = st.attachments.find(item => item.id === id)?.storedAttachment
                  fileRefs.current.delete(id)
                  if (stored) void api.chat.deleteAttachment(stored.id).catch(() => undefined)
                  a.removeAttachment(id)
                }}
                onShowToast={a.showToast}
              />
            ))}
            <button type="button" className="text-button" onClick={() => {
              const stored = st.attachments.flatMap(item =>
                item.storedAttachment ? [item.storedAttachment.id] : [])
              fileRefs.current.clear()
              void Promise.allSettled(stored.map(id => api.chat.deleteAttachment(id)))
              a.clearAttachments()
            }}>
              Remove all
            </button>
          </div>
        )}

        {/* Textarea with autocomplete */}
        <textarea
          ref={textareaRef}
          rows={1}
          aria-label="Message"
          placeholder={st.streaming
            ? 'Rama is responding… type your next message and it will send when she’s done'
            : 'Ask a question, explore an idea, or type / for prompt tools…'}
          value={value}
          aria-autocomplete="list"
          aria-haspopup="listbox"
          aria-expanded={autocomplete.menuOpen}
          aria-controls={autocomplete.menuOpen ? 'composer-menu' : undefined}
          aria-activedescendant={autocomplete.menuOpen ? `composer-opt-${autocomplete.activeIndex}` : undefined}
          onChange={event => edit(event.target.value)}
          onPaste={onPaste}
          onKeyDown={onKeyDown}
        />

        {/* Autocomplete menu */}
        <AutocompleteMenu
          options={autocomplete.options}
          activeIndex={autocomplete.activeIndex}
          isSlashMenu={value.startsWith('/')}
          onChoose={autocomplete.choose}
          onHover={autocomplete.setActiveIndex}
        />

        {/* Composer toolbar row */}
        <div className="composer-row">
          <div className="composer-tools">
            {/* Hidden file input */}
            <input
              ref={fileInputRef}
              hidden
              type="file"
              multiple
              aria-label="Choose files to attach"
              onChange={event => {
                if (event.target.files) void attach(event.target.files)
                event.target.value = ''
              }}
            />
            <input
              ref={cameraInputRef}
              hidden
              type="file"
              accept="image/*"
              capture="environment"
              aria-label="Take or choose a photo"
              onChange={event => {
                if (event.target.files) void attach(event.target.files)
                event.target.value = ''
              }}
            />

            {/* + menu (attachments and prompt tools) */}
            <DropdownMenu.Root open={toolsMenuOpen} onOpenChange={setToolsMenuOpen}>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  className={`icon-btn ${toolsMenuOpen ? 'on' : ''}`}
                  aria-label="Add attachments and prompt tools"
                  title="Attach files and prompt tools"
                >
                  <Icon name="plus" size={18} />
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content className="menu-pop up" side="top" align="start" sideOffset={6} aria-label="Attachments and prompt tools">
                  <DropdownMenu.Item onSelect={() => cameraInputRef.current?.click()}>
                    <Icon name="camera" size={16} /> Take a photo
                  </DropdownMenu.Item>
                  <DropdownMenu.Item onSelect={() => fileInputRef.current?.click()}>
                    <Icon name="paperclip" size={16} /> Attach files
                  </DropdownMenu.Item>
                  <DropdownMenu.Item onSelect={() => void audio.toggleRecording()}>
                    <Icon name={audio.isBusy ? 'stop' : 'record'} size={16} />{' '}
                    {audio.isBusy ? 'Stop recording' : 'Record audio clip'}
                  </DropdownMenu.Item>
                  <DropdownMenu.Item onSelect={() => setVoiceModeOpen(true)}>
                    <Icon name="record" size={16} /> Voice conversation
                  </DropdownMenu.Item>
                  <DropdownMenu.Separator className="menu-sep" />
                  <DropdownMenu.Item disabled={!value.trim()} onSelect={() => { setSavingTemplate(true); setTranslating(false) }}>
                    <Icon name="bookmark" size={16} /> Save prompt as template
                  </DropdownMenu.Item>
                  <DropdownMenu.Item onSelect={() => { setTranslating(true); setSavingTemplate(false) }}>
                    <Icon name="refresh" size={16} /> Add translation instruction
                  </DropdownMenu.Item>
                  <DropdownMenu.Separator className="menu-sep" />
                  <DropdownMenu.Item onSelect={() => setShowShortcuts(true)}>
                    <Icon name="keyboard" size={16} /> Keyboard shortcuts
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>

            {/* Dictation button */}
            <button
              type="button"
              className={`icon-btn ${dictation.isRecording ? 'on' : ''}`}
              title={dictation.isRecording ? 'Stop dictation' : 'Dictate'}
              aria-label="Dictate"
              aria-pressed={dictation.isRecording}
              onClick={dictation.startDictation}
            >
              <Icon name="mic" size={17} />
            </button>

            {/* Context settings popover */}
            <ContextSettingsPopover
              ctx={ctx}
              updateCtx={updateCtx}
              projectId={projectId}
            />
            {/* Context meter — ring + usage breakdown (always visible) */}
            <ContextMeter used={tokenEstimate} cached={historyTokens} input={inputTokens} />
          </div>

          {/* Send / Queue / Stop */}
          <div className="composer-end">
            {st.user && (
              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild>
                  <button type="button" className="composer-model-picker" aria-label="Choose model for this reply"
                    title="Choose which model generates this reply. Rama keeps the same sources, corpus, retrieval, and research context.">
                    <span>{selectedModelProfile === '__rama_default__' ? 'Rama · Default' : (() => {
                      const profile = modelProfiles.find(item => item.profile_id === selectedModelProfile)
                      return profile ? `${profile.name} · ${profile.model}` : 'Rama · Default'
                    })()}</span>
                    <Icon name="chevron-down" size={13} />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content className="composer-model-menu" align="end" side="top" sideOffset={8} collisionPadding={12}>
                    <div className="composer-model-menu-label">Generate with</div>
                    <DropdownMenu.RadioGroup value={selectedModelProfile} onValueChange={handleModelChange}>
                      <DropdownMenu.RadioItem className="composer-model-option" value="__rama_default__">
                        <span className="composer-model-check"><DropdownMenu.ItemIndicator>✓</DropdownMenu.ItemIndicator></span>
                        <span className="composer-model-option-copy"><strong>Rama · Default</strong><small>Configured fallback · shared retrieval</small></span>
                      </DropdownMenu.RadioItem>
                      {modelProfiles.map(profile => (
                        <DropdownMenu.RadioItem className="composer-model-option" key={profile.profile_id} value={profile.profile_id}>
                          <span className="composer-model-check"><DropdownMenu.ItemIndicator>✓</DropdownMenu.ItemIndicator></span>
                          <span className="composer-model-option-copy"><strong>{profile.name}</strong><small>{profile.model} · {profile.health === 'degraded' ? 'Last start failed · retry on use' : profile.loaded ? 'Ready' : 'Loads on use'} · {profile.locality === 'local' ? 'Local' : profile.locality === 'remote' ? 'Remote' : 'Locality unknown'}{profile.supports_images ? ' · Images' : ''}</small></span>
                        </DropdownMenu.RadioItem>
                      ))}
                      {modelProfiles.length === 0 && <div className="composer-model-empty">No saved models yet</div>}
                    </DropdownMenu.RadioGroup>
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            )}
            {st.streaming && (
              <>
                {hasContent && (
                  <button type="button" className="composer-queue-btn"
                    disabled={!attachmentsReady}
                    title={sendDisabledReason}
                    onClick={() => submit()}
                    aria-label="Queue message to send when the response finishes">
                    <Icon name="send" size={14} /> Queue
                  </button>
                )}
                <button type="button" className="btn streaming-stop" onClick={stop} aria-keyshortcuts="Escape">
                  <Icon name="stop" size={13} /> Stop
                </button>
              </>
            )}
            {!st.streaming && (
              <button
                type="button"
                className="composer-send"
                disabled={!hasContent || !attachmentsReady}
                title={sendDisabledReason}
                onClick={() => submit()}
                aria-label="Send message"
              >
                <Icon name="send" size={17} />
              </button>
            )}
          </div>
        </div>

        {/* Template saving panel */}
        {savingTemplate && (
          <div className="inline-composer-panel">
            <label>
              Template name
              <input
                className="input"
                value={templateName}
                onChange={event => setTemplateName(event.target.value)}
                placeholder="e.g. Weekly research review"
                autoFocus
                onKeyDown={event => {
                  if (event.key === 'Enter') { event.preventDefault(); saveCurrentTemplate() }
                  if (event.key === 'Escape') { setSavingTemplate(false); setTemplateName('') }
                }}
              />
            </label>
            <div>
              <button
                type="button"
                className="btn primary"
                disabled={!templateName.trim() || !value.trim()}
                onClick={saveCurrentTemplate}
              >
                Save template
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => { setSavingTemplate(false); setTemplateName('') }}
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Translation panel */}
        {translating && (
          <div className="inline-composer-panel">
            <label>
              Target language
              <select
                className="input"
                value={language}
                onChange={event => setLanguage(event.target.value)}
              >
                {TRANSLATION_LANGUAGES.map(item => <option key={item}>{item}</option>)}
              </select>
            </label>
            <div>
              <button
                type="button"
                className="btn primary"
                disabled={!value.trim()}
                onClick={() => {
                  edit(`Translate into ${language}:\n${value}`)
                  setTranslating(false)
                }}
              >
                Add translation instruction
              </button>
              <button type="button" className="btn" onClick={() => setTranslating(false)}>
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Voice input panels */}
        <VoiceInputPanel
          isAudioRecording={audio.isBusy}
          audioPreview={audio.preview}
          onAudioPreviewChange={audio.setPreview}
          onAttachTranscript={handleAttachAudioTranscript}
          isDictating={dictation.isRecording}
          dictationTranscript={dictation.transcript}
          onDictationTranscriptChange={dictation.setTranscript}
          onDictationDone={() => handleDictationDone(dictation.transcript)}
        />
      </div>
      </div>

      {/* Keyboard shortcuts help */}
      {showShortcuts && <ShortcutsDialog onClose={() => setShowShortcuts(false)} />}
      {voiceModeOpen && <VoiceConversation onClose={closeVoiceMode} />}
    </div>
  )
}

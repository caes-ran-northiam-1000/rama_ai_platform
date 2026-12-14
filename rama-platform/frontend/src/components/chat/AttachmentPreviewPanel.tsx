import { useEffect, useMemo, useRef, useState } from 'react'
import type { MessageAttachment } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { useFocusTrap } from '../../lib/useFocusTrap'
import { api } from '../../lib/api/client'
import { PreviewPane, type PreviewSource } from '../../vendor/preview-kit'
import Icon from '../common/Icon'
import './attachment-preview.css'

function attachmentKind(attachment: MessageAttachment | null): string {
  if (!attachment) return 'File'
  const type = attachment.media_type.toLowerCase()
  if (type.startsWith('image/')) return 'Image'
  if (type.startsWith('video/')) return 'Video'
  if (type.startsWith('audio/')) return 'Audio'
  if (type === 'application/pdf') return 'PDF document'
  if (type.startsWith('text/')) return 'Text document'
  return 'File'
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export default function AttachmentPreviewPanel() {
  const actions = useAppActions()
  const { attachment, dark } = useAppState(state => ({
    attachment: state.previewAttachment,
    dark: state.dark,
  }))
  const [loadState, setLoadState] = useState<{
    id: string
    metadata?: MessageAttachment
    error?: string
  } | null>(null)
  const [videoState, setVideoState] = useState<{
    frames: { timestamp: number; data: string; mimeType: string }[]
    scenes: number[]
    segments: { start: number; end: number; text: string }[]
    transcript: string
    duration: number
  } | null>(null)
  const [videoBusy, setVideoBusy] = useState(false)
  const [videoError, setVideoError] = useState('')
  const [videoQuery, setVideoQuery] = useState('')
  const [videoNotes, setVideoNotes] = useState<Array<{ id: string; timestamp: number; text: string }>>([])
  const [videoNoteDraft, setVideoNoteDraft] = useState('')
  const [videoTime, setVideoTime] = useState(0)
  const videoRef = useRef<HTMLVideoElement>(null)
  const attachmentId = attachment?.id
  const panelRef = useFocusTrap<HTMLElement>({
    active: Boolean(attachment),
    onEscape: actions.closeAttachmentPreview,
    initialFocus: '[data-autofocus]',
  })

  useEffect(() => {
    if (!attachmentId) return
    let active = true
    void api.chat.getAttachment(attachmentId)
      .then(metadata => { if (active) setLoadState({ id: attachmentId, metadata }) })
      .catch(cause => {
        if (active) setLoadState({
          id: attachmentId,
          error: cause instanceof Error ? cause.message : 'Attachment metadata could not be loaded.',
        })
      })
    return () => { active = false }
  }, [attachmentId])

  useEffect(() => {
    if (!attachmentId) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = previous }
  }, [attachmentId])

  const metadata = attachment && loadState?.id === attachment.id
    ? loadState.metadata ?? null
    : null
  const loading = Boolean(attachment && loadState?.id !== attachment.id)
  const error = attachment && loadState?.id === attachment.id ? loadState.error ?? null : null
  const current = metadata ?? attachment
  const currentId = current?.id
  const currentName = current?.name
  const contentUrl = currentId ? api.chat.attachmentContentUrl(currentId) : ''
  const kind = attachmentKind(current)
  useEffect(() => {
    if (!currentId) return
    let active = true
    void Promise.resolve().then(() => {
      try {
        const saved = localStorage.getItem(`rama.video-notes.${currentId}`)
        const parsed: unknown = saved ? JSON.parse(saved) : []
        if (active) setVideoNotes(Array.isArray(parsed) ? parsed.filter(note =>
          note && typeof note.id === 'string' && typeof note.text === 'string'
          && Number.isFinite(note.timestamp)) : [])
      } catch {
        if (active) {
          setVideoNotes([])
          setVideoError('Saved video notes could not be read from this browser.')
        }
      }
      if (active) {
        setVideoNoteDraft('')
        setVideoTime(0)
      }
    })
    return () => { active = false }
  }, [currentId])
  const source = useMemo<PreviewSource | null>(() => currentId && currentName ? ({
    kind: 'url',
    url: contentUrl,
    name: currentName,
  }) : null, [contentUrl, currentId, currentName])

  if (!attachment || !current || !source) return null
  const isVideo = current.media_type.toLowerCase().startsWith('video/')

  const analyzeVideo = async () => {
    if (videoBusy) return
    if (current.size > 25 * 1024 * 1024) {
      setVideoError('Video processing is limited to 25 MB.')
      return
    }
    setVideoBusy(true)
    setVideoError('')
    try {
      const response = await fetch(contentUrl, { credentials: 'same-origin' })
      if (!response.ok) throw new Error('The video file could not be downloaded.')
      const blob = await response.blob()
      const result = await api.chat.mediaVideoFrames(blob, current.name, 4) as {
        status?: string
        error?: string
        duration_s?: number
        scene_timestamps_s?: number[]
        frames?: { timestamp_s?: number; data?: string; mime_type?: string }[]
        audio_transcript?: string
        audio_transcript_segments?: unknown
      }
      if (result.status !== 'ok' || !result.frames?.length) {
        throw new Error(result.error || 'No keyframes could be extracted.')
      }
      const segments = Array.isArray(result.audio_transcript_segments)
        ? result.audio_transcript_segments.flatMap(segment => {
          if (!segment || typeof segment !== 'object') return []
          const item = segment as Record<string, unknown>
          const text = typeof item.text === 'string' ? item.text.trim() : ''
          if (!text) return []
          return [{
            start: Number(item.start ?? item.start_s ?? item.t0 ?? 0),
            end: Number(item.end ?? item.end_s ?? item.t1 ?? item.start ?? 0),
            text,
          }]
        }) : []
      setVideoState({
        duration: Number(result.duration_s ?? 0),
        scenes: Array.isArray(result.scene_timestamps_s) ? result.scene_timestamps_s.map(Number) : [],
        frames: result.frames.flatMap(frame => frame.data ? [{
          timestamp: Number(frame.timestamp_s ?? 0),
          data: frame.data,
          mimeType: frame.mime_type || 'image/jpeg',
        }] : []),
        segments,
        transcript: typeof result.audio_transcript === 'string' ? result.audio_transcript : '',
      })
    } catch (cause) {
      setVideoError(cause instanceof Error ? cause.message : 'Video processing failed.')
    } finally {
      setVideoBusy(false)
    }
  }

  const seekTo = (seconds: number) => {
    if (videoRef.current && Number.isFinite(seconds)) {
      videoRef.current.currentTime = Math.max(0, seconds)
      void videoRef.current.play().catch(() => {})
    }
  }
  const needle = videoQuery.trim().toLowerCase()
  const visibleFrames = (videoState?.frames ?? []).filter((frame, index) =>
    !needle || `${current.name} ${index + 1} ${frame.timestamp.toFixed(2)}`.toLowerCase().includes(needle))
  const visibleSegments = (videoState?.segments ?? []).filter(segment =>
    !needle || segment.text.toLowerCase().includes(needle))
  const addVideoNote = () => {
    const text = videoNoteDraft.trim()
    if (!text || !currentId) return
    const next = [...videoNotes, {
      id: crypto.randomUUID(),
      timestamp: videoRef.current?.currentTime ?? videoTime,
      text,
    }]
    try {
      localStorage.setItem(`rama.video-notes.${currentId}`, JSON.stringify(next))
      setVideoNotes(next)
      setVideoNoteDraft('')
    } catch {
      setVideoError('The note could not be saved in this browser. Check available storage.')
    }
  }
  const removeVideoNote = (noteId: string) => {
    if (!currentId) return
    const next = videoNotes.filter(note => note.id !== noteId)
    try {
      localStorage.setItem(`rama.video-notes.${currentId}`, JSON.stringify(next))
      setVideoNotes(next)
    } catch {
      setVideoError('The note could not be removed from browser storage.')
    }
  }

  return (
    <div className="attachment-preview-layer">
      <button
        className="attachment-preview-backdrop"
        type="button"
        aria-label="Close attachment preview"
        onClick={actions.closeAttachmentPreview}
      />
      <aside
        ref={panelRef}
        className="attachment-preview-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="attachment-preview-title"
        tabIndex={-1}
      >
        <header className="attachment-preview-header">
          <div className="attachment-preview-heading">
            <span className="attachment-preview-kind">{kind}</span>
            <h2 id="attachment-preview-title" title={current.name}>{current.name}</h2>
          </div>
          <button
            type="button"
            className="icon-btn"
            aria-label="Close attachment preview"
            title="Close preview"
            data-autofocus
            onClick={actions.closeAttachmentPreview}
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <div className="attachment-preview-meta" aria-label="File details">
          <span>{current.media_type || 'Unknown file type'}</span>
          <span>{formatSize(current.size)}</span>
          <a className="btn s" href={contentUrl} download={current.name}>
            <Icon name="download" size={14} /> Download
          </a>
        </div>

        <div className="attachment-preview-body">
          {loading && <div className="attachment-preview-status" role="status">Loading attachment details…</div>}
          {error && <div className="attachment-preview-error" role="alert">{error}</div>}
          {isVideo ? <div className="attachment-preview-viewer video-reviewer">
            <video ref={videoRef} controls preload="metadata" src={contentUrl} aria-label={`${current.name} video player`}
              onTimeUpdate={event => setVideoTime(event.currentTarget.currentTime)} />
            <div className="video-review-tools">
              <button type="button" className="btn primary" onClick={() => void analyzeVideo()} disabled={videoBusy}>
                {videoBusy ? 'Extracting timeline…' : videoState ? 'Refresh timeline' : 'Analyze video timeline'}
              </button>
              {videoError && <p className="form-error" role="alert">{videoError}</p>}
              {videoState && <>
                <input className="input" type="search" value={videoQuery} onChange={event => setVideoQuery(event.target.value)} placeholder="Search transcript or moments…" aria-label="Search video timeline" />
                <p className="muted">{videoState.duration.toFixed(1)} seconds · {videoState.frames.length} sampled keyframes · {videoState.scenes.length} detected scene changes</p>
                <div className="video-keyframes" aria-label="Video keyframes">
                  {visibleFrames.map((frame, index) => <button key={`${frame.timestamp}-${index}`} type="button" onClick={() => seekTo(frame.timestamp)} title={`Seek to ${frame.timestamp.toFixed(1)} seconds`}>
                    <img src={`data:${frame.mimeType};base64,${frame.data}`} alt={`Keyframe at ${frame.timestamp.toFixed(1)} seconds`} />
                    <span>{new Date(frame.timestamp * 1000).toISOString().slice(14, 19)}</span>
                  </button>)}
                </div>
                {videoState.segments.length > 0 ? <div className="video-transcript" aria-label="Timestamped transcript">
                  {visibleSegments.map((segment, index) => <button type="button" key={`${segment.start}-${index}`}
                    aria-current={videoTime >= segment.start && videoTime <= segment.end ? 'time' : undefined}
                    onClick={() => seekTo(segment.start)}>
                    <time>{new Date(Math.max(0, segment.start) * 1000).toISOString().slice(14, 19)}</time><span>{segment.text}</span>
                  </button>)}
                </div> : videoState.transcript
                  ? <div className="video-transcript-text"><strong>Transcript</strong><p>{videoState.transcript}</p></div>
                  : <p className="muted">No speech transcript was available for this clip.</p>}
                <section className="video-notes" aria-label="Timestamped video notes">
                  <h3>Timestamped notes</h3>
                  <form onSubmit={event => { event.preventDefault(); addVideoNote() }}>
                    <label className="sr-only" htmlFor="video-note-input">Add a note at the current playback time</label>
                    <input id="video-note-input" className="input" value={videoNoteDraft}
                      onChange={event => setVideoNoteDraft(event.target.value)}
                      placeholder="Note about this moment…" maxLength={1000} />
                    <button className="btn" type="submit" disabled={!videoNoteDraft.trim()}>Add at {new Date(videoTime * 1000).toISOString().slice(14, 19)}</button>
                  </form>
                  {videoNotes.length > 0 ? <ul>{videoNotes.map(note => <li key={note.id}>
                    <button type="button" className="text-button" onClick={() => seekTo(note.timestamp)}>
                      {new Date(note.timestamp * 1000).toISOString().slice(14, 19)}
                    </button><span>{note.text}</span>
                    <button type="button" className="text-button danger" aria-label={`Delete note: ${note.text}`}
                      onClick={() => removeVideoNote(note.id)}>Remove</button>
                  </li>)}</ul> : <p className="muted">Notes are stored in this browser and stay linked to this attachment.</p>}
                </section>
              </>}
            </div>
          </div> : <div className="attachment-preview-viewer">
            <PreviewPane
              source={source}
              theme={dark ? 'dark' : 'light'}
              defaultPanelOpen={false}
              label={`${kind} preview`}
            />
          </div>}
        </div>
      </aside>
    </div>
  )
}

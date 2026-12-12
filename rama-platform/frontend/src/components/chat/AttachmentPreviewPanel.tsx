import { useEffect, useState } from 'react'
import type { MessageAttachment } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { useFocusTrap } from '../../lib/useFocusTrap'
import { api } from '../../lib/api/client'
import Icon from '../common/Icon'
import './attachment-preview.css'

function attachmentKind(attachment: MessageAttachment): string {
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
  const { attachment } = useAppState(state => ({ attachment: state.previewAttachment }))
  const [loadState, setLoadState] = useState<{
    id: string
    metadata?: MessageAttachment
    error?: string
  } | null>(null)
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

  if (!attachment) return null
  const metadata = loadState?.id === attachment.id ? loadState.metadata ?? null : null
  const loading = loadState?.id !== attachment.id
  const error = loadState?.id === attachment.id ? loadState.error ?? null : null
  const current = metadata ?? attachment
  const contentUrl = api.chat.attachmentContentUrl(current.id)
  const kind = attachmentKind(current)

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
        </div>

        <div className="attachment-preview-body">
          {loading && <div className="attachment-preview-status" role="status">Loading attachment details…</div>}
          {error && <div className="attachment-preview-error" role="alert">{error}</div>}
          <div className="attachment-preview-engine" data-preview-engine-slot>
            <Icon name="paperclip" size={28} />
            <strong>Preview engine placeholder</strong>
            <p>
              The {kind.toLowerCase()} viewer is intentionally left as an integration slot
              for your portable preview package.
            </p>
            <a className="btn s" href={contentUrl} download={current.name}>
              <Icon name="download" size={15} /> Download original
            </a>
          </div>
        </div>
      </aside>
    </div>
  )
}

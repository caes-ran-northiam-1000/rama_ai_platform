import { useEffect, useMemo, useState } from 'react'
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
  const source = useMemo<PreviewSource | null>(() => currentId && currentName ? ({
    kind: 'url',
    url: contentUrl,
    name: currentName,
  }) : null, [contentUrl, currentId, currentName])

  if (!attachment || !current || !source) return null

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
          <div className="attachment-preview-viewer">
            <PreviewPane
              source={source}
              theme={dark ? 'dark' : 'light'}
              defaultPanelOpen={false}
              label={`${kind} preview`}
            />
          </div>
        </div>
      </aside>
    </div>
  )
}

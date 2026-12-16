/**
 * AttachmentChip — renders a single attachment chip with icon, name, status,
 * and action buttons (OCR, save to sources, save extraction, remove).
 */
import type { Attachment } from '../../types'
import Icon from '../common/Icon'

interface AttachmentChipProps {
  attachment: Attachment
  onSaveToSources: (attachment: Attachment) => void
  onRetryOriginal: (id: string) => void
  onRemove: (id: string) => void
  onShowToast: (message: string) => void
}

export function AttachmentChip({
  attachment: file,
  onSaveToSources,
  onRetryOriginal,
  onRemove,
  onShowToast,
}: AttachmentChipProps) {
  const savingOriginal = file.originalStatus === 'saving'
  const failedOriginal = file.originalStatus === 'failed'
  const processing = file.status === 'reading' || savingOriginal || file.routePending === true
  const effectiveStatus = failedOriginal ? 'failed' : processing ? 'reading' : file.status
  const statusText = failedOriginal
    ? file.note || 'Original file could not be saved.'
    : savingOriginal && file.status === 'ready'
      ? 'Saving original…'
      : file.routePending
        ? 'Checking model capabilities…'
        : file.status === 'reading'
        ? file.note && file.note !== 'Attached for this message'
          ? file.note
          : 'Reading…'
        : file.note ?? (file.status === 'ready' ? 'Attached for this message' : file.size ?? 'File')
  const route = file.routePlan
  const routeText = route
    ? route.status === 'blocked'
      ? `Blocked · ${route.reasons[0] ?? route.label}`
      : route.status === 'degraded'
        ? `Degraded · ${route.label}`
        : `Ready · ${route.label}`
    : statusText
  const handleSaveExtraction = () => {
    if (!file.text) return
    const blob = new Blob([file.text], { type: 'text/plain' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${file.name}.txt`
    link.click()
    URL.revokeObjectURL(url)
    onShowToast('Extraction saved as a text file.')
  }

  return (
    <div
      className={`attachment-chip ${file.kind}${processing ? ' is-processing' : ''}${effectiveStatus === 'ready' ? ' is-ready' : ''}${failedOriginal ? ' is-failed' : ''}${route?.status === 'degraded' ? ' is-degraded' : ''}${route?.status === 'blocked' ? ' is-blocked' : ''}`}
      aria-busy={processing}
      data-testid={`attachment-chip-${file.id}`}
    >
      {file.kind === 'image' && file.url ? (
        <img src={file.url} alt={file.name} />
      ) : (
        <span aria-hidden>
          <Icon name={file.kind === 'link' ? 'link' : file.kind === 'audio' ? 'mic' : 'shelf'} size={15} />
        </span>
      )}
      <span>
        {file.name}
        <small>{routeText}</small>
      </span>
      {failedOriginal && (
        <button type="button" className="text-button" onClick={() => onRetryOriginal(file.id)}>
          Retry save
        </button>
      )}
      {file.kind === 'link' && file.url && !file.intakeCaptured && (
        <button type="button" className="text-button" disabled={processing}
          onClick={() => onSaveToSources(file)}>
          {file.intakeSourceId ? 'Retry capture and attach' : 'Capture and attach'}
        </button>
      )}
      {file.kind === 'link' && file.intakeSourceId && (
        <small>{file.intakeCaptured ? 'Captured' : 'Registered'} source · {file.intakeSourceId}</small>
      )}
      {route && <details className="attachment-route-details">
        <summary>Capability check</summary>
        <p>Detected {route.modality} · {route.status} · {route.label}</p>
        {route.steps.length > 0 && <ul>
          {route.steps.map((step, index) => <li key={`${step.stage}-${index}`}>
            {step.stage}: {step.engine} — {step.reason}
          </li>)}
        </ul>}
        {route.reasons.length > 0 && <p>{route.reasons.join(' ')}</p>}
        {route.alternatives.length > 0 && <p>Alternatives: {route.alternatives.join(' · ')}</p>}
      </details>}
      {effectiveStatus === 'ready' && file.note?.includes('not persisted') && file.text && (
        <button type="button" className="text-button" onClick={handleSaveExtraction}>
          Save extraction
        </button>
      )}
      <button
        type="button"
        aria-label={`Remove ${file.name}`}
        onClick={() => onRemove(file.id)}
      >
        <Icon name="close" size={13} />
      </button>
    </div>
  )
}

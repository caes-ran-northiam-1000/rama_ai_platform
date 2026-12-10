/**
 * AttachmentChip — renders a single attachment chip with icon, name, status,
 * and action buttons (OCR, save to sources, save extraction, remove).
 */
import type { Attachment } from '../../types'
import Icon from '../common/Icon'

interface AttachmentChipProps {
  attachment: Attachment
  /** Whether the underlying File object is still available (for OCR). */
  hasFile: boolean
  onOcr: (id: string) => void
  onSaveToSources: (attachment: Attachment) => void
  onRemove: (id: string) => void
  onShowToast: (message: string) => void
}

export function AttachmentChip({
  attachment: file,
  hasFile,
  onOcr,
  onSaveToSources,
  onRemove,
  onShowToast,
}: AttachmentChipProps) {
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
    <div className={`attachment-chip ${file.kind}`}>
      {file.kind === 'image' && file.url ? (
        <img src={file.url} alt={file.name} />
      ) : (
        <span aria-hidden>
          <Icon name={file.kind === 'link' ? 'link' : file.kind === 'audio' ? 'mic' : 'shelf'} size={15} />
        </span>
      )}
      <span>
        {file.name}
        <small>
          {file.status === 'reading'
            ? 'Reading…'
            : file.note ?? (file.status === 'ready' ? 'Attached for this message' : file.size ?? 'File')}
        </small>
      </span>
      {file.kind === 'image' && file.status === 'unsupported' && hasFile && (
        <button type="button" className="text-button" onClick={() => onOcr(file.id)}>
          Extract text (local OCR)
        </button>
      )}
      {file.kind === 'link' && file.url && (
        <button type="button" className="text-button" onClick={() => onSaveToSources(file)}>
          Save to Sources
        </button>
      )}
      {file.status === 'ready' && file.note?.includes('not persisted') && file.text && (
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

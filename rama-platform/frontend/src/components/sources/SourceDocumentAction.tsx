import type { ReactNode } from 'react'
import { sourceDocumentPath } from '../../lib/navigation/routes'

interface SourceDocumentActionProps {
  documentId: string
  documentName: string
  editable: boolean
  className: string
  icon?: ReactNode
}

export default function SourceDocumentAction({
  documentId,
  documentName,
  editable,
  className,
  icon,
}: SourceDocumentActionProps) {
  const label = editable ? 'Preview and edit' : 'Preview'
  return <button type="button" className={className}
    title={`${label} ${documentName}`}
    aria-label={`${label} ${documentName}`}
    onClick={() => {
      window.history.pushState(null, '', sourceDocumentPath(documentId))
      window.dispatchEvent(new PopStateEvent('popstate'))
    }}>
    {icon ?? label}
  </button>
}

import { useEffect, useState } from 'react'
import type { Artifact } from '../../../types'
import { exportBytes } from '../../../lib/artifacts/exportArtifact'

/**
 * Preview for an export artifact: PDFs and HTML render inline (HTML inside a
 * sandbox with no scripts), and every export can be downloaded. Exports too
 * large to store explain how to regenerate them from the source document.
 */
export default function ExportPreview({ artifact }: { artifact: Artifact }) {
  const spec = artifact.spec ?? {}
  const format = String(spec.format ?? '')
  const filename = String(spec.filename ?? artifact.title)
  const mime = String(spec.mime ?? 'application/octet-stream')
  const [url, setUrl] = useState<string | null>(null)

  useEffect(() => {
    const bytes = exportBytes(artifact)
    if (!bytes) return undefined
    const blobUrl = URL.createObjectURL(new Blob([bytes.slice().buffer as ArrayBuffer], { type: mime }))
    setUrl(blobUrl)
    return () => URL.revokeObjectURL(blobUrl)
  }, [artifact, mime])

  return (
    <section className="export-preview" aria-label={`Export preview: ${filename}`}>
      <p className="export-preview-meta">{artifact.content}</p>
      {url && format === 'pdf' && (
        <object data={url} type="application/pdf" className="export-preview-frame" aria-label={filename}>
          <p>This browser cannot show PDFs inline. Use Download instead.</p>
        </object>
      )}
      {url && format === 'html' && (
        <iframe src={url} sandbox="" title={filename} className="export-preview-frame" />
      )}
      {url ? (
        <a className="export-download" href={url} download={filename}>Download {filename}</a>
      ) : (
        <p className="artifact-muted">
          This export was too large to keep in the library. Export the source document again to get the file.
        </p>
      )}
    </section>
  )
}

import { useEffect } from 'react'
import type { PreflightReport } from '../../lib/export/preflight'
import './export-preflight.css'

/**
 * Shown before a download when the export has warnings (a chart that did not
 * render, an image that was omitted, a link that was removed). The user sees
 * exactly what will be missing before the file is saved.
 */
export default function ExportPreflight({ report, onConfirm, onCancel }: {
  report: PreflightReport
  onConfirm: () => void
  onCancel: () => void
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onCancel()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onCancel])

  return (
    <div className="export-preflight-backdrop">
      <div className="export-preflight" role="dialog" aria-modal="true" aria-labelledby="export-preflight-title">
        <h3 id="export-preflight-title">
          {report.requiresConfirmation ? 'Export with warnings?' : 'Ready to download'}
        </h3>
        <p className="export-preflight-file">{report.filename}</p>
        <p className="export-preflight-summary">{report.summary}</p>
        {report.warnings.length > 0 && (
          <ul className="export-preflight-warnings">
            {report.warnings.map((warning, index) => <li key={`${index}-${warning}`}>{warning}</li>)}
          </ul>
        )}
        <div className="export-preflight-actions">
          <button type="button" onClick={onCancel}>Cancel</button>
          <button type="button" className="primary" onClick={onConfirm} autoFocus>
            {report.requiresConfirmation ? 'Download anyway' : 'Download'}
          </button>
        </div>
      </div>
    </div>
  )
}

import type { Artifact } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { exportArtifact } from '../../lib/artifacts/artifact-library'
import { getArtifactRelations } from '../../lib/artifacts/artifact-library'
import { canvasKindLabel, canvasKindOf, normalizeCanvasContent } from '../../lib/chat/canvas'
import { copyText } from '../../lib/chat/clipboard'
import { announce } from '../../lib/chat/announcer'
import { clockTime } from '../../lib/chat/time'
import { buildImageMarkdownArchive } from '../../lib/images/inlineImages'
import Icon from '../common/Icon'
import './artifacts.css'

interface ArtifactExportCenterProps {
  selected: Artifact | null
  artifacts: Artifact[]
  onPreview?: (artifact: Artifact) => void
}

export default function ArtifactExportCenter({ selected, artifacts, onPreview }: ArtifactExportCenterProps) {
  const app = useAppActions()
  const st = useAppState(s => ({ artifacts: s.artifacts }))
  

  if (!selected) {
    return <section className="artifact-export artifact-empty"><p>Select an artifact to export or inspect relationships.</p></section>
  }

  const item = { ...selected, canvasKind: canvasKindOf(selected) }
  const exported = exportArtifact(selected)
  const relations = getArtifactRelations(selected, artifacts)

  const copyContent = async () => {
    if (await copyText(normalizeCanvasContent(selected.content))) announce('Artifact content copied.')
    else announce('Copy failed. Select the content and copy it manually.', 'assertive')
  }

  const download = async () => {
    let archive: Awaited<ReturnType<typeof buildImageMarkdownArchive>> = null
    try {
      archive = item.canvasKind === 'document' && exported.filename.toLowerCase().endsWith('.md')
        ? await buildImageMarkdownArchive(exported.content, selected.title)
        : null
    } catch {
      announce('The Markdown image bundle could not be created.', 'assertive')
      return
    }
    const filename = archive?.filename ?? exported.filename
    const blob = archive
      ? new Blob([archive.bytes.slice().buffer as ArrayBuffer], { type: 'application/zip' })
      : new Blob([exported.content], { type: `${exported.mimeType};charset=utf-8` })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
    announce(archive
      ? `Downloaded Markdown and ${archive.imageCount} image(s) in ${filename}.`
      : `Downloaded ${filename}.`)
  }

  const copyDiagnostics = async () => {
    const diagnostics = [
      `Artifact: ${selected.title}`,
      `Kind: ${canvasKindLabel(item.canvasKind)}`,
      `Updated: ${selected.updatedAt}`,
      `Versions: ${selected.versions?.length ?? 0}`,
      `Relations: ${relations.length}`,
      '',
      normalizeCanvasContent(selected.content).slice(0, 4000),
    ].join('\n')
    await copyText(diagnostics)
    announce('Artifact diagnostics copied.')
  }

  return (
    <section className="artifact-export" aria-label="Artifact export center">
      <div className="artifact-export-head">
        <div>
          <span className="artifact-eyebrow">Export</span>
          <h3>{selected.title}</h3>
          <p>{canvasKindLabel(item.canvasKind)} · updated {clockTime(selected.updatedAt)}</p>
        </div>
        <span className="artifact-state">{st.artifacts.some(a => a.id === selected.id) ? 'In library' : 'Detached'}</span>
      </div>

      <div className="artifact-export-actions">
        <button type="button" onClick={() => void copyContent()}><Icon name="copy" size={14} /> Copy content</button>
        <button type="button" onClick={download}><Icon name="download" size={14} /> Download</button>
        <button type="button" onClick={() => void copyDiagnostics()}><Icon name="terminal" size={14} /> Copy diagnostics</button>
        {onPreview && <button type="button" onClick={() => onPreview(selected)}><Icon name="panel" size={14} /> Preview</button>}
      </div>

      <div className="artifact-relations">
        <div className="artifact-section-title">Relationships</div>
        {relations.length ? relations.slice(0, 8).map(relation => (
          <button key={relation.id} type="button" className="artifact-relation" onClick={() => onPreview?.(relation.artifact)}>
            <Icon name={relation.type === 'source' ? 'sources' : relation.type === 'derived' ? 'branch' : relation.type === 'version' ? 'refresh' : 'link'} size={13} />
            <span>{relation.artifact.title}</span>
            <em>{relation.type}</em>
          </button>
        )) : <p className="artifact-muted">No explicit lineage or references detected.</p>}
      </div>
    </section>
  )
}

import { useEffect, useState } from 'react'
import RichTextEditor from '../shelf/RichTextEditor'
import { markdownToHtml } from '../../lib/shelf/markdown'

interface SourceDocumentWorkspaceProps {
  title: string
  text: string
  notice: string
  editing: boolean
  canEdit: boolean
  canSave: boolean
  loading: boolean
  saving: boolean
  onClose: () => void
  onEdit: () => void
  onTextChange: (text: string) => void
  onCancel: () => void
  onSave: () => void
}

export default function SourceDocumentWorkspace({
  title,
  text,
  notice,
  editing,
  canEdit,
  canSave,
  loading,
  saving,
  onClose,
  onEdit,
  onTextChange,
  onCancel,
  onSave,
}: SourceDocumentWorkspaceProps) {
  const [draftHtml, setDraftHtml] = useState(() => markdownToHtml(text))

  useEffect(() => {
    if (!editing) setDraftHtml(markdownToHtml(text))
  }, [editing, text])
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !loading && !saving) onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [loading, onClose, saving])

  return <section className="lv2-source-workspace" role="region" aria-label="Document workspace">
    <header className="lv2-workspace-header">
      <div>
        <p className="lv2-sub">Library / Document</p>
        <h1 className="lv2-ser">{title}</h1>
      </div>
      <button type="button" className="lv2-btn"
        disabled={loading || saving} onClick={onClose}>Back to Library</button>
    </header>
    {notice && <p className="lv2-sub lv2-workspace-notice" role="status">{notice}</p>}
    <div className="lv2-workspace-content lv2-editor-canvas">
      <RichTextEditor
        key={editing ? 'edit' : 'preview'}
        content={draftHtml}
        defaultPreview={!editing}
        readOnly={loading || saving}
        onChange={(html, plainText) => { setDraftHtml(html); onTextChange(plainText) }}
        onSave={editing && !loading && !saving ? onSave : undefined}
        onEdit={canEdit && !loading && !saving ? onEdit : undefined}
        onCancel={editing ? onCancel : undefined}
        editing={editing}
        editorLabel="Edit source text"
        saving={saving}
        placeholder="Edit this library document…"
      />
      {!editing && <div className="lv2-canvas-hint">Read-only preview · choose Edit record to modify and reindex this document.</div>}
    </div>
  </section>
}

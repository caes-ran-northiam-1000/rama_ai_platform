import { useEffect, useRef, useState } from 'react'
import RichTextEditor from '../shelf/RichTextEditor'
import { markdownToHtml } from '../../lib/shelf/markdown'
import type { Citation } from '../../types'

interface SourceDocumentWorkspaceProps {
  title: string
  text: string
  elements?: Array<{ id: string; type: string; page: number | null; text: string }>
  answer: string
  citations: Citation[]
  asking: boolean
  askError: string
  highlightedElementId: string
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
  onAsk: (question: string, page: number | 'all', quote?: string) => void
  onCitationSelect: (citation: Citation) => void
}

export default function SourceDocumentWorkspace({
  title,
  text,
  elements = [],
  answer,
  citations,
  asking,
  askError,
  highlightedElementId,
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
  onAsk,
  onCitationSelect,
}: SourceDocumentWorkspaceProps) {
  const [draftHtml, setDraftHtml] = useState(() => markdownToHtml(text))
  const [selectedPage, setSelectedPage] = useState<number | 'all'>('all')
  const [question, setQuestion] = useState('')
  const [selectedQuote, setSelectedQuote] = useState('')
  const elementRefs = useRef(new Map<string, HTMLElement>())
  const pages = Array.from(new Set(elements.flatMap(element =>
    element.page === null ? [] : [element.page]))).sort((a, b) => a - b)
  const visibleElements = elements.filter(element =>
    selectedPage === 'all' || element.page === selectedPage)

  useEffect(() => {
    if (!editing) setDraftHtml(markdownToHtml(text))
  }, [editing, text])
  useEffect(() => {
    if (!highlightedElementId) return
    const element = elementRefs.current.get(highlightedElementId)
    element?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  }, [highlightedElementId])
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
      {!editing && <section className="lv2-document-qa" aria-label="Ask about this document">
        <div className="section-heading">
          <div><span className="eyebrow">Grounded questions</span><h2>Ask this document</h2></div>
          <label>Scope
            <select className="input" value={selectedPage}
              onChange={event => {
                setSelectedPage(event.target.value === 'all' ? 'all' : Number(event.target.value))
                setSelectedQuote('')
              }}>
              <option value="all">Entire document</option>
              {pages.map(page => <option key={page} value={page}>Page {page}</option>)}
            </select>
          </label>
        </div>
        {selectedQuote && <p className="lv2-sub" role="status">
          Scoped to selected passage. <button type="button" className="lv2-btn"
            onClick={() => setSelectedQuote('')}>Clear passage</button>
        </p>}
        <form onSubmit={event => {
          event.preventDefault()
          const prompt = question.trim()
          if (!prompt || asking) return
          onAsk(prompt, selectedPage, selectedQuote || undefined)
        }}>
          <label className="sr-only" htmlFor="document-question">Question</label>
          <textarea id="document-question" className="input" rows={3}
            value={question} onChange={event => setQuestion(event.target.value)}
            placeholder="Ask a question grounded in this document…" />
          <button type="submit" className="lv2-btn primary"
            disabled={!question.trim() || asking || loading || saving}>
            {asking ? 'Answering…' : 'Ask document'}
          </button>
        </form>
        {askError && <p className="lv2-workspace-notice" role="alert">{askError}</p>}
        {answer && <article className="lv2-document-answer" aria-live="polite">
          <h3>Answer</h3><p>{answer}</p>
          {citations.length > 0 && <div className="lv2-document-citations" aria-label="Answer citations">
            {citations.map(citation => <button type="button" className="lv2-btn"
              key={citation.id} onClick={() => {
                setSelectedPage(citation.page ?? 'all')
                setSelectedQuote('')
                onCitationSelect(citation)
              }}>
              {citation.title}{citation.page ? ` · Page ${citation.page}` : ''}
              {citation.quote ? ` — “${citation.quote.slice(0, 120)}”` : ''}
            </button>)}
          </div>}
        </article>}
      </section>}
      {!editing && elements.length > 0 && <section className="lv2-document-elements"
        aria-label="Extracted document content">
        <div className="section-heading">
          <div><span className="eyebrow">Document structure</span><h2>Extracted content</h2></div>
          {pages.length > 0 && <label>Page
            <select className="input" value={selectedPage}
              onChange={event => {
                setSelectedPage(event.target.value === 'all' ? 'all' : Number(event.target.value))
                setSelectedQuote('')
              }}>
              <option value="all">All pages</option>
              {pages.map(page => <option key={page} value={page}>Page {page}</option>)}
            </select>
          </label>}
        </div>
        <div className="lv2-document-element-list">
          {visibleElements.map(element => <article key={element.id}
            ref={node => {
              if (node) elementRefs.current.set(element.id, node)
              else elementRefs.current.delete(element.id)
            }}
            className={element.id === highlightedElementId ? 'is-highlighted' : ''}
            data-element-id={element.id}>
            <small>{element.type}{element.page === null ? '' : ` · Page ${element.page}`}</small>
            <p>{element.text}</p>
            <button type="button" className="lv2-btn"
              onClick={() => {
                setSelectedPage(element.page ?? 'all')
                setSelectedQuote(element.text.slice(0, 1000))
                document.getElementById('document-question')?.focus()
              }}>Use passage as scope</button>
          </article>)}
        </div>
      </section>}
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

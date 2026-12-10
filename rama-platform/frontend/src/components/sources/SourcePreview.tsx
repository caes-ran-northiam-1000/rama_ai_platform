import { useState } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { knowledgeSources } from '../../lib/sources/sources'
import { api } from '../../lib/api/client'
import type { SourceAnnotation } from '../../types'

const colors = ['amber', 'rose', 'sky', 'moss', 'violet'] as const

export default function SourcePreview() {
  const a = useAppActions()
  const st = useAppState(s => ({ activeSourceId: s.activeSourceId, highlights: s.highlights, readerQuote: s.readerQuote, sources: s.sources }))
  
  const source = st.sources.find(item => item.id === st.activeSourceId)
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [pending, setPending] = useState('')
  const [noteOpen, setNoteOpen] = useState(false)
  const [noteQuote, setNoteQuote] = useState('')
  const [noteText, setNoteText] = useState('')
  const [noteTag, setNoteTag] = useState<SourceAnnotation['tag']>('question')
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState('')
  const [quoteDismissed, setQuoteDismissed] = useState(false)
  const highlights = st.highlights[source?.id ?? ''] ?? []
  const annotations = source?.annotations ?? []
  if (!source) return null
  const quote = st.readerQuote && !quoteDismissed ? st.readerQuote : null
  const quoteNeedle = quote && quote.length > 60 ? quote.slice(0, 60) : quote

  const ask = async () => {
    if (!question.trim() || asking) return
    setAsking(true)
    setError('')
    try {
      const res = await knowledgeSources.ask(source.id, question.trim())
      if (!res.ok) {
        setError(res.kind === 'network' || res.kind === 'server'
          ? 'The source could not be queried right now. Your question is still available to retry.'
          : 'This source could not be queried. Your question is still available to retry.')
        return
      }
      setAnswer(res.value.answer)
      setQuestion('')
    } catch {
      setError('This source could not be queried. Your question is still available to retry.')
    } finally {
      setAsking(false)
    }
  }

  const grabSelection = () => {
    const selected = window.getSelection()?.toString().trim()
    if (selected) setPending(selected)
  }

  return <div className="source-reader rp-reader" onMouseUp={grabSelection}>
    <div className="rp-reader-head">
      <button className="btn ghost rp-back" onClick={a.closeSource}>← All sources</button>
      <h2 className="rp-reader-title">{source.title}</h2>
      <div className="rp-reader-meta">
        <span>{source.publisher || 'Unknown publisher'}</span>
        <span className="rp-chip">{source.type.toUpperCase()}</span>
        <span>{source.date ? new Date(source.date).toLocaleDateString() : 'Undated'}</span>
        <span className={`status-pill ${source.reliability}`}>{source.reliability}</span>
      </div>
      <p className="rp-reader-note">Reliability is a workspace label, not independent verification.</p>
    </div>

    {quote && <div className="source-card quote-banner"><strong>Cited passage</strong><blockquote>{quote}</blockquote><button className="text-button" onClick={() => setQuoteDismissed(true)}>Dismiss</button></div>}

    <div className="reader-scroll edge-fade">
      {pending && <div className="highlight-picker">
        <span>Highlight “{pending.slice(0, 64)}{pending.length > 64 ? '…' : ''}”</span>
        {colors.map(color => <button key={color} className={`hl-dot ${color}`} aria-label={`Highlight ${color}`} onClick={() => { a.addHighlight(source.id, { text: pending, color }); setPending('') }} />)}
        <button className="text-button" onClick={() => { setNoteQuote(pending); setNoteOpen(true); setPending('') }}>Add note</button>
        <button className="text-button" onClick={() => setPending('')}>Cancel</button>
      </div>}

      <div className="reader-body">{(source.content ?? source.excerpt ?? '').split('\n\n').map((paragraph, index) => {
        const highlight = highlights.find(item => paragraph.includes(item.text))
        const isQuote = quoteNeedle ? paragraph.includes(quoteNeedle) : false
        return <p key={index} className={highlight ? `hl-${highlight.color}` : isQuote ? 'hl-amber' : ''}>{paragraph}</p>
      })}</div>

      <div className="source-card rp-block">
        <div className="rp-block-head"><strong>Highlights</strong><span className="source-count">{highlights.length}</span></div>
        {highlights.map(highlight => <div key={highlight.id} className={`hl-row hl-${highlight.color}`}><span>{highlight.text.slice(0, 120)}</span><button aria-label="Remove highlight" onClick={() => a.removeHighlight(source.id, highlight.id)}>×</button></div>)}
        {!highlights.length && <p className="muted">Select a passage above to save a color-coded highlight.</p>}
      </div>

      {noteOpen && <form className="source-card annotation-compose rp-block" onSubmit={event => {
        event.preventDefault()
        if (!noteText.trim()) return
        void a.addSourceAnnotation(source.id, { quote: noteQuote, note: noteText.trim(), tag: noteTag }).then(saved => { if (saved) { setNoteText(''); setNoteQuote(''); setNoteOpen(false) } })
      }}>
        <div className="rp-block-head"><strong>New annotation</strong></div>
        {noteQuote && <blockquote>{noteQuote}</blockquote>}
        <label>Type <select className="input" value={noteTag} onChange={event => setNoteTag(event.target.value as SourceAnnotation['tag'])}>{(['key-claim', 'contradiction', 'action', 'quote', 'question'] as const).map(tag => <option key={tag} value={tag}>{tag.replace('-', ' ')}</option>)}</select></label>
        <label>Note <textarea className="input" rows={3} value={noteText} onChange={event => setNoteText(event.target.value)} placeholder="Capture why this passage matters…" /></label>
        <div><button className="btn primary" type="submit" disabled={!noteText.trim()}>Save annotation</button><button className="btn" type="button" onClick={() => { setNoteOpen(false); setNoteText(''); setNoteQuote('') }}>Cancel</button></div>
      </form>}

      <div className="source-card rp-block">
        <div className="rp-block-head"><strong>Annotations</strong><span className="source-count">{annotations.length}</span></div>
        {annotations.map(annotation => <div key={annotation.id} className="rp-annotation"><strong>{annotation.tag}</strong><p>{annotation.note}</p></div>)}
        {!annotations.length && <p className="muted">No annotations have been added to this source.</p>}
      </div>
    </div>

    <div className="rp-ask-dock">
      {answer && <div className="source-card source-answer"><strong>Source response</strong><p>{answer}</p><button className="text-button" onClick={() => setAnswer('')}>Dismiss</button></div>}
      {error && <div className="inline-error" role="alert">{error}</div>}
      <form className="mini-composer" onSubmit={event => { event.preventDefault(); void ask() }}>
        <input className="input" value={question} placeholder="Ask a question about this source" onChange={event => setQuestion(event.target.value)} aria-label="Question about this source" />
        <button className="btn primary" type="submit" disabled={!question.trim() || asking}>{asking ? 'Thinking…' : 'Ask'}</button>
      </form>
    </div>
  </div>
}

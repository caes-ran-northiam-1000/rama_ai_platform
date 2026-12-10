/** Schema-driven feedback capture for an assistant answer. */
import { useMemo, useState } from 'react'
import type { ChatMessage } from '../../types'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { feedbackApi } from '../../lib/api/ramaAdapter'
import { adminFetch } from '../../lib/api/admin'
import FeedbackAnswersEditor, { type AlternateAnswer } from './FeedbackAnswersEditor'

const ASPECTS = ['accuracy', 'completeness', 'specificity', 'grounding', 'clarity', 'relevance', 'factuality', 'safety', 'style', 'citation_quality']
const splitLines = (value: string) => value.split('\n').map(v => v.trim()).filter(Boolean)

export function FeedbackPanel({ message }: { message: ChatMessage }) {
  const app = useAppActions()
  const st = useAppState(s => ({ messages: s.messages, user: s.user }))
  const [rating, setRating] = useState<number | null>(null)
  const [alternatives, setAlternatives] = useState<AlternateAnswer[]>([{ answer: '', rating: null }])
  const [reasoning, setReasoning] = useState('')
  const [comment, setComment] = useState('')
  const [reviewType, setReviewType] = useState('accuracy')
  const [aspects, setAspects] = useState<string[]>(['accuracy'])
  const [recordTitle, setRecordTitle] = useState('')
  const [parentRecordId, setParentRecordId] = useState('')
  const [collection, setCollection] = useState('rama_master_knowledge')
  const [tags, setTags] = useState('rama-ai, feedback')
  const [possiblePrompts, setPossiblePrompts] = useState('')
  const [evidenceUrls, setEvidenceUrls] = useState('')
  const [language, setLanguage] = useState('en')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [submittedId, setSubmittedId] = useState<string | null>(null)
  const [adminBusy, setAdminBusy] = useState('')
  const isAdmin = st.user?.is_admin === true
  const messageIndex = st.messages.findIndex(m => m.id === message.id)
  const question = useMemo(() => {
    for (let i = (messageIndex < 0 ? st.messages.length : messageIndex) - 1; i >= 0; i--) {
      if (st.messages[i].role === 'user') return st.messages[i].content
    }
    return ''
  }, [messageIndex, st.messages])
  const answers = alternatives.filter(item => item.answer.trim())
  const sourceMessages = st.messages.slice(Math.max(0, messageIndex - 9), messageIndex + 1)
    .filter(m => m.role === 'user' || m.role === 'assistant')
    .map(m => ({ role: m.role, text: m.content }))
  const turnIndex = st.messages.slice(0, Math.max(0, messageIndex) + 1).filter(m => m.role === 'user').length
  const defaultEvidence = [...new Set((message.citations ?? []).map(c => c.url).filter((url): url is string => Boolean(url)))]
  const evidence = splitLines(evidenceUrls || defaultEvidence.join('\n'))
  const title = recordTitle || question.slice(0, 200) || 'Feedback record'

  const submit = async () => {
    if (busy || (rating == null && answers.length === 0)) return
    setBusy(true); setErr('')
    const evidenceItems = evidence.length ? [{ evidence_id: 'ev_01', urls: evidence, retrieved_at: new Date().toISOString() }] : []
    const context = {
      conversation_id: message.threadId, turn_index: turnIndex,
      message_id: message.serverId || message.id, model: message.model,
      context_messages: sourceMessages, evidence_items: evidenceItems,
      aspects: answers.length ? aspects : ['overall_quality'],
      language: language.trim() || 'en', possible_prompts: splitLines(possiblePrompts),
      rating_scale: { min: 0, max: 100 }, 'title ': title,
      collection: collection.trim() || 'rama_master_knowledge',
      parent_record_id: parentRecordId.trim() || undefined,
      tags: splitLines(tags.replace(/,/g, '\n')),
    }
    try {
      const res = await feedbackApi.submit(answers.length ? {
        ...context, feedback_type: 'correction', question, original_answer: message.content,
        correct_answer: answers[0].answer, alternate_answers: answers,
        reasoning: reasoning.trim() || undefined, user_comment: comment.trim() || undefined,
        review_type: reviewType, original_rating: rating, corrected_rating: answers[0].rating,
      } : {
        ...context, feedback_type: 'rating', question, original_answer: message.content,
        original_rating: rating, reasoning: reasoning.trim() || undefined, user_comment: comment.trim() || undefined,
      })
      app.markFeedback(message.id, rating)
      if (isAdmin && res.feedback_id) {
        setSubmittedId(res.feedback_id)
        app.showToast('Feedback saved. Admin review is ready below.')
      } else {
        app.showToast(answers.length ? 'Correction sent for admin review.' : 'Thanks — your rating was recorded.')
        app.closeFeedback()
      }
    } catch (e) { setErr(e instanceof Error ? e.message : 'Feedback could not be sent.') }
    finally { setBusy(false) }
  }

  const adminTrust = async (value: 0 | 1 | null) => {
    if (!submittedId || adminBusy) return
    setAdminBusy('trust'); setErr('')
    try {
      await adminFetch(`/admin/feedback/${submittedId}/trust`, { body: { master_rating: value } })
      app.showToast(value === 1 ? 'Trusted.' : value === 0 ? 'Excluded.' : 'Trust cleared.')
    } catch (e) { setErr(e instanceof Error ? e.message : 'Admin action failed.') }
    finally { setAdminBusy('') }
  }
  const adminSaveReview = async () => {
    if (!submittedId || adminBusy) return
    setAdminBusy('review'); setErr('')
    try {
      await adminFetch(`/admin/feedback/${submittedId}/review`, { body: {
        review_type: reviewType, aspects, original_rating: rating, corrected_rating: answers[0]?.rating ?? null,
      } })
      app.showToast('Review saved.')
    } catch (e) { setErr(e instanceof Error ? e.message : 'Review failed.') }
    finally { setAdminBusy('') }
  }

  return <div className="panel-body rp-body edge-fade fb-panel">
    <form className="fb-form" onSubmit={e => { e.preventDefault(); void submit() }}>
      <header className="fb-header">
        <span className="fb-kicker">RAMA FEEDBACK · SCHEMA 1.0</span>
        <h2>Improve this answer</h2>
        <p>Rate the response or submit a correction. Your prompt, context, evidence, and ratings are saved as one structured feedback record.</p>
      </header>
      {err && <p className="fb-err" role="alert">{err}</p>}

      <section className="fb-card-section">
        <div className="fb-section-heading"><span className="fb-step">01</span><div><h3>Prompt & record</h3><p>Identifies what this feedback is about.</p></div></div>
        <label className="fb-field"><span>Record title <em className="fb-opt">· stored as “title ”</em></span>
          <input className="input" value={recordTitle || question} onChange={e => setRecordTitle(e.target.value)} placeholder="Title for this feedback record" /></label>
        <label className="fb-field"><span>Original prompt</span><textarea className="input" rows={3} value={question} readOnly placeholder="No preceding user prompt found" /></label>
        <label className="fb-field"><span>Possible prompt variants <em className="fb-opt">(one per line)</em></span>
          <textarea className="input" rows={2} value={possiblePrompts} onChange={e => setPossiblePrompts(e.target.value)} placeholder="Optional alternate phrasings for retrieval" /></label>
      </section>

      <FeedbackAnswersEditor originalAnswer={message.content} originalRating={rating} alternatives={alternatives}
        onOriginalRatingChange={setRating} onAlternativesChange={setAlternatives} />

      <section className="fb-card-section">
        <div className="fb-section-heading"><span className="fb-step">03</span><div><h3>Evaluation signals</h3><p>Choose the answer qualities this feedback addresses.</p></div></div>
        <div className="fb-aspect-grid">{ASPECTS.map(aspect => <button type="button" key={aspect} className="fb-aspect" aria-pressed={aspects.includes(aspect)}
          onClick={() => setAspects(old => old.includes(aspect) ? old.filter(x => x !== aspect) : [...old, aspect])}>{aspect.replace('_', ' ')}</button>)}</div>
        <label className="fb-field"><span>Reasoning <em className="fb-opt">(optional)</em></span>
          <textarea className="input" rows={4} value={reasoning} onChange={e => setReasoning(e.target.value)} placeholder="Explain the scores, correction, or evidence." /></label>
        <label className="fb-field"><span>Comment <em className="fb-opt">(optional)</em></span>
          <input className="input" value={comment} onChange={e => setComment(e.target.value)} placeholder="Anything else the reviewer should know?" /></label>
      </section>

      <details className="fb-card-section fb-details">
        <summary><span className="fb-step">04</span><span><strong>Evidence & conversation context</strong><small>Sources and recent turns attached to the feedback record</small></span></summary>
        <label className="fb-field"><span>Evidence URLs <em className="fb-opt">(one per line; prefilled from citations)</em></span>
          <textarea className="input" rows={3} value={evidenceUrls || defaultEvidence.join('\n')} onChange={e => setEvidenceUrls(e.target.value)} placeholder="https://…" /></label>
        <div className="fb-context-list">{sourceMessages.map((item, i) => <div className="fb-context-item" key={`${i}-${item.role}`}><b>{item.role}</b><span>{item.text}</span></div>)}
          {!sourceMessages.length && <p className="fb-opt">No conversation context available.</p>}</div>
      </details>

      <details className="fb-card-section fb-details">
        <summary><span className="fb-step">05</span><span><strong>Schema metadata</strong><small>Collection, optional parent, tags, and language</small></span></summary>
        <div className="fb-meta-grid">
          <label className="fb-field"><span>Collection</span><input className="input" value={collection} onChange={e => setCollection(e.target.value)} /></label>
          <label className="fb-field"><span>Parent record ID <em className="fb-opt">(optional)</em></span><input className="input" value={parentRecordId} onChange={e => setParentRecordId(e.target.value)} placeholder="Leave blank if none" /></label>
          <label className="fb-field"><span>Language</span><input className="input" value={language} maxLength={16} onChange={e => setLanguage(e.target.value)} /></label>
          <label className="fb-field"><span>Tags <em className="fb-opt">(comma separated)</em></span><input className="input" value={tags} onChange={e => setTags(e.target.value)} /></label>
        </div>
        <div className="fb-source-pills"><span>origin · chat</span><span>conversation · {message.threadId || 'unavailable'}</span><span>turn · {turnIndex || '—'}</span><span>message · {(message.serverId || message.id).slice(0, 14)}</span><span>model · {message.model || 'unknown'}</span><span>annotator · {st.user?.user_id || st.user?.email || 'current user'}</span></div>
      </details>

      <div className="fb-submit-row"><span>Scores use the 0–100 scale.</span><div><button type="button" className="btn" onClick={app.closeFeedback}>Cancel</button>
        <button type="submit" className="btn primary" disabled={busy || (rating == null && answers.length === 0)}>{busy ? 'Saving…' : answers.length ? 'Submit correction' : 'Submit rating'}</button></div></div>
    </form>

    {isAdmin && <section className="fb-admin">
      <div className="fb-section-heading"><span className="fb-step">A</span><div><h3>Admin review</h3><p>{submittedId ? `Record ${submittedId}` : 'Submit feedback first to enable review actions.'}</p></div></div>
      <label className="fb-field"><span>Review type</span><select className="input" value={reviewType} onChange={e => setReviewType(e.target.value)}>{ASPECTS.map(v => <option key={v} value={v}>{v.replace('_', ' ')}</option>)}</select></label>
      <div className="fb-admin-actions"><button className="btn s primary" disabled={!!adminBusy || !submittedId} onClick={() => void adminSaveReview()}>{adminBusy === 'review' ? 'Saving…' : 'Save review'}</button>
        <button className="btn s" disabled={!!adminBusy || !submittedId} onClick={() => void adminTrust(1)}>Trust</button><button className="btn s" disabled={!!adminBusy || !submittedId} onClick={() => void adminTrust(null)}>Clear trust</button><button className="btn s danger-quiet" disabled={!!adminBusy || !submittedId} onClick={() => void adminTrust(0)}>Exclude</button></div>
    </section>}
  </div>
}

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  shelfNotes,
  type ShelfNote,
  type ShelfComment,
  type ShelfActivityEvent,
  type ShelfAttachment,
} from '../../lib/shelf/notes'
import type { ApiErrorKind } from '../../lib/api/result'

function errText(kind: ApiErrorKind | undefined, fallback: string,
                 message?: string): string {
  if (kind === 'validation' && message) return message
  switch (kind) {
    case 'unauthorized': return 'Your session expired — sign in again.'
    case 'forbidden': return 'You do not have permission for this action.'
    case 'not_found': return 'Not found.'
    case 'network': return 'Network problem — check your connection and retry.'
    default: return 'The server could not complete the request.'
  }
}

function fmtTime(ts: number | undefined): string {
  if (!ts) return ''
  try { return new Date(ts * 1000).toLocaleString() } catch { return '' }
}

interface Props {
  note: ShelfNote
  canWrite: boolean
  onChanged: () => void
  onError: (msg: string) => void
}

export default function NoteCollabPanel({ note, canWrite, onChanged, onError }: Props) {
  const [tab, setTab] = useState<'comments' | 'activity' | 'files' | 'share'>('comments')
  const [comments, setComments] = useState<ShelfComment[] | null>(null)
  const [activity, setActivity] = useState<ShelfActivityEvent[] | null>(null)
  const [attachments, setAttachments] = useState<ShelfAttachment[] | null>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [linkName, setLinkName] = useState('')
  const [linkUrl, setLinkUrl] = useState('')
  const [shareId, setShareId] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    const [c, a, at] = await Promise.all([
      shelfNotes.listComments(note.note_id),
      shelfNotes.activity(note.note_id),
      shelfNotes.listAttachments(note.note_id)])
    setComments(c.ok ? c.value : [])
    setActivity(a.ok ? a.value : [])
    setAttachments(at.ok ? at.value : [])
  }, [note.note_id])

  useEffect(() => { setComments(null); setActivity(null); setAttachments(null); void load() },
    [load])

  const post = async (fn: () => Promise<{ ok: boolean; kind?: ApiErrorKind; message?: string }>) => {
    setBusy(true)
    const res = await fn()
    setBusy(false)
    if (!res.ok) { onError(errText(res.kind, 'Action failed.', res.message)); return false }
    await load(); onChanged()
    return true
  }

  const addComment = async () => {
    const body = draft.trim()
    if (!body) return
    if (await post(() => shelfNotes.addComment(note.note_id, body))) setDraft('')
  }

  const upload = async (f: File) => {
    await post(() => shelfNotes.uploadAttachment(note.note_id, f))
  }

  return <div style={{ marginTop: 16 }}>
    <div className="src-tabs" role="tablist" aria-label="Note collaboration">
      {(['comments', 'activity', 'files', 'share'] as const).map(t =>
        <button key={t} role="tab" aria-selected={tab === t}
          className={tab === t ? 'active' : ''}
          onClick={() => setTab(t)}>
          {t === 'comments' ? `Comments${comments ? ` (${comments.length})` : ''}`
            : t === 'activity' ? 'Activity'
            : t === 'files' ? `Files${attachments ? ` (${attachments.length})` : ''}`
            : 'Share'}</button>)}
    </div>

    {tab === 'comments' && <div style={{ marginTop: 10 }}>
      {comments === null && <p className="muted">Loading…</p>}
      <ul className="src-snap-list">
        {(comments ?? []).map(c => <li key={c.comment_id}>
          <span>{c.author_id} · {fmtTime(c.created_at)}</span>
          <span className="muted" style={{ whiteSpace: 'pre-wrap' }}>{c.body}</span>
          {(canWrite || c.author_id) &&
            <button type="button" className="text-button" disabled={busy}
              onClick={() => void post(() =>
                shelfNotes.deleteComment(note.note_id, c.comment_id))}>
              Delete</button>}
        </li>)}
      </ul>
      <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
        <input className="input" value={draft} placeholder="Write a comment…"
          onChange={e => setDraft(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void addComment() } }}
          aria-label="New comment" style={{ flex: 1 }} />
        <button type="button" className="btn" disabled={busy || !draft.trim()}
          onClick={() => void addComment()}>Post</button>
      </div>
    </div>}

    {tab === 'activity' && <div style={{ marginTop: 10 }}>
      {activity === null && <p className="muted">Loading…</p>}
      <ul className="src-snap-list">
        {(activity ?? []).map((e, i) => <li key={i}>
          <span className="muted">{fmtTime(e.at)}</span>
          <span>{e.actor} — {e.summary}
            {e.revision ? ` (rev ${e.revision})` : ''}</span>
        </li>)}
      </ul>
      {activity !== null && activity.length === 0 &&
        <p className="muted">No activity yet.</p>}
    </div>}

    {tab === 'files' && <div style={{ marginTop: 10 }}>
      {canWrite && <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
        <input ref={fileRef} type="file" style={{ display: 'none' }}
          onChange={e => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = '' }} />
        <button type="button" className="btn" disabled={busy}
          onClick={() => fileRef.current?.click()}>Upload file</button>
        <input className="input" placeholder="Link name" value={linkName}
          onChange={e => setLinkName(e.target.value)} style={{ width: 120 }} />
        <input className="input" placeholder="https://…" value={linkUrl}
          onChange={e => setLinkUrl(e.target.value)} style={{ flex: 1 }} />
        <button type="button" className="btn" disabled={busy || !linkName.trim() || !linkUrl.trim()}
          onClick={() => void post(() => shelfNotes.addLinkAttachment(
            note.note_id, linkName.trim(), linkUrl.trim()))
            .then(ok => { if (ok) { setLinkName(''); setLinkUrl('') } })}>
          Add link</button>
      </div>}
      {attachments === null && <p className="muted">Loading…</p>}
      <ul className="src-snap-list">
        {(attachments ?? []).map(at => <li key={at.att_id}>
          <span>{at.kind === 'image' ? '🖼 ' : at.kind === 'link' ? '🔗 ' : '📎 '}
            {at.kind === 'link' && at.url
              ? <a href={at.url} target="_blank" rel="noreferrer">{at.name}</a>
              : at.kind === 'file' || at.kind === 'image'
                ? <a href={`/api/v5/shelf/attachments/${at.att_id}/file`}
                    target="_blank" rel="noreferrer">{at.name}</a>
                : at.name}
            <span className="muted"> · {at.created_by} · {fmtTime(at.created_at)}</span>
          </span>
          {canWrite &&
            <button type="button" className="text-button" disabled={busy}
              onClick={() => void post(() =>
                shelfNotes.deleteAttachment(note.note_id, at.att_id))}>
              Remove</button>}
        </li>)}
      </ul>
      {attachments !== null && attachments.length === 0 &&
        <p className="muted">No attachments yet.</p>}
    </div>}

    {tab === 'share' && <div style={{ marginTop: 10 }}>
      {!canWrite && <p className="muted">Only the note owner can manage sharing.</p>}
      {canWrite && <>
        <p className="muted" style={{ fontSize: 12 }}>
          Shared users can read the note and comment — they cannot edit it.
        </p>
        <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
          <input className="input" placeholder="user id to share with"
            value={shareId} onChange={e => setShareId(e.target.value)}
            aria-label="Share with user id" style={{ flex: 1 }} />
          <button type="button" className="btn" disabled={busy || !shareId.trim()}
            onClick={() => void post(() => shelfNotes.share(note.note_id, shareId.trim()))
              .then(ok => { if (ok) setShareId('') })}>Share</button>
        </div>
        <ul className="src-snap-list">
          {(note.shared_with ?? []).map(u => <li key={u}>
            <span>{u}</span>
            <button type="button" className="text-button" disabled={busy}
              onClick={() => void post(() => shelfNotes.unshare(note.note_id, u))}>
              Revoke</button>
          </li>)}
        </ul>
        {!(note.shared_with ?? []).length &&
          <p className="muted">Not shared with anyone yet.</p>}
      </>}
    </div>}
  </div>
}

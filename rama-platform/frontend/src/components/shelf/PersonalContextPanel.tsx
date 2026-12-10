import { useEffect, useMemo, useState } from 'react'
import { personalContext, type PersonalContextItem,
  type PersonalContextRevision } from '../../lib/context/items'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'

export default function PersonalContextPanel() {
  const a = useAppActions()
  const [items, setItems] = useState<PersonalContextItem[] | null>(null)
  const [selected, setSelected] = useState<PersonalContextItem | null>(null)
  const [revisions, setRevisions] = useState<PersonalContextRevision[] | null>(null)
  const [query, setQuery] = useState('')
  const [draft, setDraft] = useState('')
  const [reason, setReason] = useState('')
  const [memoryEnabled, setMemoryEnabled] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const load = async () => {
    setError(null)
    const [list, pref] = await Promise.all([
      personalContext.list(query), personalContext.memoryEnabled(),
    ])
    if (list.ok) setItems(list.value)
    else setError('Personal context is unavailable or could not be loaded.')
    if (pref.ok) setMemoryEnabled(pref.value)
  }
  useEffect(() => { void load() }, [query])
  useEffect(() => {
    if (selected) { setDraft(selected.content); setReason('') }
  }, [selected?.context_id, selected?.version])
  useEffect(() => {
    let active = true
    if (!selected) { setRevisions(null); return }
    setRevisions(null)
    void personalContext.revisions(selected.context_id).then(result => {
      if (active) setRevisions(result.ok ? result.value : [])
    })
    return () => { active = false }
  }, [selected?.context_id, selected?.version])

  const visible = useMemo(() => items ?? [], [items])
  const run = async (action: string, fn: () => Promise<{ ok: boolean }>, message: string) => {
    if (!selected) return
    setBusy(true); setError(null); setNotice(null)
    const result = await fn()
    setBusy(false)
    if (!result.ok) { setError(`Could not ${action}. Refresh and try again.`); return }
    setNotice(message)
    await load()
    const fresh = await personalContext.get(selected.context_id)
    if (fresh.ok) setSelected(fresh.value)
    else setSelected(null)
  }
  const exportItems = async () => {
    const res = await personalContext.list('')
    if (!res.ok) { setError('Could not export personal context.'); return }
    const blob = new Blob([JSON.stringify({ schema: 'rama.v5.personal-context/1',
      exported_at: new Date().toISOString(), items: res.value }, null, 2)],
      { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a'); a.href = url
    a.download = `rama-personal-context-${new Date().toISOString().slice(0, 10)}.json`
    a.click(); URL.revokeObjectURL(url)
  }
  const toggleMemory = async () => {
    if (memoryEnabled === null) return
    setBusy(true); setError(null)
    const res = await personalContext.setMemoryEnabled(!memoryEnabled)
    setBusy(false)
    if (res.ok) {
      setMemoryEnabled(res.value)
      setNotice(res.value ? 'Personal context use resumed.' : 'Personal context use paused.')
    } else setError('Could not update the personal context setting.')
  }

  return <section className="page sources-page" aria-label="Personal context controls">
    <header className="page-header-row">
      <div><span className="eyebrow">Private memory controls</span>
        <h2 className="page-title">Personal context</h2>
        <p className="page-sub">Inspect saved context, correct its wording, decide whether proposals are accepted, and control whether Rama may use personal context.</p>
      </div>
      <div className="src-actions">
        <button className="btn" onClick={exportItems} disabled={!items?.length}>Export JSON</button>
        <button className="btn" onClick={() => void load()} disabled={busy}>Refresh</button>
      </div>
    </header>
    {error && <div className="notice error" role="alert">{error}</div>}
    {notice && <div className="notice" role="status">{notice}</div>}
    <div className="notice">
      <strong>Use in answers: </strong>
      {memoryEnabled === null ? 'Loading preference…' : memoryEnabled ? 'On' : 'Paused'}{' '}
      <button className="text-button" disabled={busy || memoryEnabled === null}
        onClick={() => void toggleMemory()}>{memoryEnabled ? 'Pause' : 'Resume'}</button>
      <p className="muted" style={{ margin: '4px 0 0' }}>Pausing prevents personal context from being added to new answer requests. Saved items remain available here until you remove them.</p>
    </div>
    <section className="sources-grid">
      <div className="sources-list-panel">
        <input className="input" placeholder="Search personal context…" value={query}
          onChange={e => setQuery(e.target.value)} aria-label="Search personal context" />
        {items === null && <p className="muted">Loading context…</p>}
        {items !== null && visible.length === 0 && <p className="muted">No personal context items found.</p>}
        <ul className="src-list">{visible.map(item => <li key={item.context_id}>
          <button type="button" className={`src-item ${selected?.context_id === item.context_id ? 'active' : ''}`}
            onClick={() => setSelected(item)}>
            <span className="src-item-name">{item.content.slice(0, 120)}</span>
            <span className="src-item-meta">{item.kind} · {item.epistemic ?? item.source} · v{item.version}</span>
            <span className="src-item-status">{item.status}{item.epistemic === 'disputed' ? ' · disputed' : ''}</span>
          </button>
        </li>)}</ul>
      </div>
      <div className="sources-detail-panel">
        {!selected && <p className="muted">Select a context item to inspect or change it.</p>}
        {selected && <>
          <h3 className="panel-title-sm">Context item</h3>
          <dl className="src-meta">
            <dt>Kind</dt><dd>{selected.kind}</dd><dt>Scope</dt><dd>{selected.scope}</dd>
            <dt>Origin</dt><dd>{selected.source} · {selected.epistemic ?? 'standing not recorded'}</dd>
            <dt>Status</dt><dd>{selected.status}</dd><dt>Revision</dt><dd>v{selected.version}</dd>
            {selected.project_id && <><dt>Project</dt><dd>{selected.project_id}</dd></>}
          </dl>
          <label className="src-register">Correct context
            <textarea className="input" value={draft} onChange={e => setDraft(e.target.value)} rows={5} />
          </label>
          <input className="input" placeholder="Why is this being corrected?"
            value={reason} onChange={e => setReason(e.target.value)} aria-label="Correction reason" />
          <div className="src-actions">
            <button className="btn primary" disabled={busy || !draft.trim() || draft === selected.content || !reason.trim()}
              onClick={() => void run('save correction', () => personalContext.update(selected.context_id, draft, reason), 'Correction saved as a new version.')}>Save correction</button>
            {selected.status === 'proposed' && <>
              <button className="btn" disabled={busy} onClick={() => void run('confirm proposal', () => personalContext.confirm(selected.context_id), 'Proposal confirmed.')}>Confirm</button>
              <button className="btn" disabled={busy} onClick={() => void run('reject proposal', () => personalContext.reject(selected.context_id), 'Proposal rejected.')}>Reject</button>
            </>}
            {selected.status === 'active' && selected.epistemic !== 'disputed' &&
              <button className="btn" disabled={busy} onClick={() => void run('dispute item', () => personalContext.dispute(selected.context_id), 'Item marked disputed and excluded from default retrieval.')}>Dispute</button>}
            <button className="btn" disabled={busy} onClick={() => {
              a.requestConfirm({
                title: 'Delete this personal context item?',
                detail: 'It and all of its revisions will be permanently removed.',
                confirmLabel: 'Delete',
                destructive: true,
                run: () => void run('delete item', () => personalContext.remove(selected.context_id), 'Context item deleted.'),
              })
            }}>Delete</button>
          </div>
          {selected.status === 'rejected' && <p className="muted">Rejected items remain excluded from answer evidence.</p>}
          {selected.status === 'proposed' && <p className="muted">Proposed context is not used as trusted evidence until you confirm it.</p>}
          <h3 className="panel-title-sm">Revision history</h3>
          {revisions === null ? <p className="muted">Loading history…</p> :
            <ul className="src-snap-list">{revisions.map(revision => <li key={revision.version}>
              <span>v{revision.version} · {revision.changed_by ?? 'system'}</span>
              <span className="muted">{revision.change_reason ?? ''}</span>
              <pre className="src-transient-body">{revision.content.slice(0, 1000)}</pre>
            </li>)}</ul>}
        </>}
      </div>
    </section>
  </section>
}

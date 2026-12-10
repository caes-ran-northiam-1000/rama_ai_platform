import { useCallback, useEffect, useMemo, useState } from 'react'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import Icon from '../common/Icon'
import { adminFetch, getAdminKey, setAdminKey,
  type AdminUser, type FeedbackRow, type RecoveryRequest, type AuditEvent } from '../../lib/api/admin'

// V4→V5 admin console, redesigned layout (users_trust_admin_redesign):
// left tab rail + per-view headers, feedback review queue with sticky
// detail panel and J/K/T/X/C shortcuts. All data via /api/admin/* behind
// the X-Rama-Admin-Key second factor (sessionStorage, this tab only).

const REVIEW_TYPES = ['accuracy', 'completeness', 'specificity', 'grounding', 'clarity', 'relevance', 'factuality', 'safety', 'style', 'overall_quality', 'other']

// Dev-only convenience: prefill + submit the local admin access key. The
// import.meta.env.DEV guard keeps it out of production builds.
const DEV_ACCESS_KEY = '0410886702i01s1000'

const str = (v: unknown) => (v == null ? '' : String(v))
const num = (v: unknown) => (v === '' || v == null || v === undefined ? null : Number(v))
const fid = (r: FeedbackRow) => str(r.feedback_id)
const fmtDate = (iso?: string | number | null) => {
  if (iso == null || iso === '') return '—'
  const d = new Date(typeof iso === 'number' ? iso * (iso < 1e12 ? 1000 : 1) : String(iso))
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}
const ago = (iso?: string | number | null) => {
  if (iso == null || iso === '') return ''
  const t = new Date(typeof iso === 'number' ? iso * (iso < 1e12 ? 1000 : 1) : String(iso)).getTime()
  if (Number.isNaN(t)) return ''
  const m = Math.floor((Date.now() - t) / 60000)
  if (m < 1) return 'just now'
  if (m < 60) return `${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ago`
  return `${Math.floor(h / 24)}d ago`
}
const initials = (name: string) => name.split(/\s+/).filter(Boolean).map(w => w[0]).join('').slice(0, 2).toUpperCase() || '?'

function bg(tone: 'ok' | 'bd' | 'wn' | 'ac' | '', label: string) {
  return <span className={`a2-bg ${tone}`}>{label}</span>
}

/* ---------------- gate ---------------- */

function Gate({ onUnlocked }: { onUnlocked: () => void }) {
  const a = useAppActions()
  const st = useAppState(s => ({ pendingConfirm: s.pendingConfirm, user: s.user }))
  
  const [status, setStatus] = useState<{ configured: boolean; can_bootstrap: boolean } | null>(null)
  const [statusErr, setStatusErr] = useState('')
  const [setup, setSetup] = useState(false)
  const [access, setAccess] = useState('')
  const [master, setMaster] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    adminFetch<{ configured: boolean; can_bootstrap: boolean }>('/admin/keys/status')
      .then(s => { setStatus(s); setSetup(!s.configured) })
      .catch(e => setStatusErr(e instanceof Error ? e.message : 'Failed to load key status.'))
  }, [])

  const valid = (v: string) => v.length >= 16 && v.length <= 256
  const unlock = async (key: string = access) => {
    if (!valid(key) || (setup && (!valid(master) || !password))) {
      setErr(setup ? 'Enter a master key and an access key of 16–256 characters, plus your account password.' : 'The access key must be 16–256 characters.')
      return
    }
    setBusy(true); setErr('')
    try {
      if (setup) await adminFetch('/admin/keys', { body: { master_key: master, access_key: key, bootstrap_password: password } })
      setAdminKey(key)
      try { await adminFetch('/admin/keys/verify', { method: 'POST' }) }
      catch (e2) { setAdminKey(null); throw e2 }
      onUnlocked()
      a.showToast(setup ? 'Keys saved. Administration unlocked.' : 'Administration unlocked.')
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Unlock failed.')
    } finally { setBusy(false) }
  }

  if (statusErr) return <div className="notice error" role="alert">{statusErr}</div>
  if (!status) return <p className="muted" style={{ padding: 40, textAlign: 'center' }}>Loading…</p>

  return (
    <div className="a2-gate">
      <div className="a2-gt">
        <div className="a2-seal"><Icon name={setup ? 'key' : 'lock'} size={22} /></div>
        <h1>{setup ? 'Set up administrator keys' : 'Unlock administration'}</h1>
        <p className="a2-mu">{setup
          ? 'Choose a master key for rotating keys and an access key for daily unlocks. Each must be 16–256 characters. Store them in a password manager.'
          : 'Enter your administrator access key. It stays in this tab and is never saved.'}</p>
        {err && <div className="a2-nt bad" role="alert">{err}</div>}
        {setup && <label className="a2-f"><span>Master key</span>
          <input className="a2-in mono" type="password" minLength={16} maxLength={256} autoComplete="off"
            value={master} onChange={e => setMaster(e.target.value)} /></label>}
        <label className="a2-f"><span>Access key</span>
          <input className="a2-in mono" type="password" minLength={16} maxLength={256} autoComplete="off" autoFocus
            value={access} onChange={e => setAccess(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') void unlock() }} /></label>
        {setup && <label className="a2-f"><span>Your account password</span>
          <input className="a2-in" type="password" autoComplete="current-password"
            value={password} onChange={e => setPassword(e.target.value)} /></label>}
        <button className="a2-b p" onClick={() => void unlock()} disabled={busy}>
          {busy ? 'Please wait…' : setup ? 'Save keys and unlock' : 'Unlock'}</button>
        {import.meta.env.DEV && !setup && (
          <button className="a2-lk" onClick={() => { setAccess(DEV_ACCESS_KEY); void unlock(DEV_ACCESS_KEY) }} disabled={busy}>
            Dev</button>)}
        {!status.configured && (
          <button className="a2-lk" onClick={() => setSetup(s => !s)}>
            {setup ? 'I already have keys' : 'First time? Set up keys'}</button>
        )}
      </div>
    </div>
  )
}

/* ---------------- users ---------------- */

type UFilter = 'all' | 'admin' | 'off' | 'unv'

function UsersView() {
  const a = useAppActions()
  const st = useAppState(s => ({ pendingConfirm: s.pendingConfirm, user: s.user }))
  
  const [users, setUsers] = useState<AdminUser[] | null>(null)
  const [err, setErr] = useState('')
  const [uf, setUf] = useState<UFilter>('all')
  const [uq, setUq] = useState('')
  const [busy, setBusy] = useState('')

  const load = useCallback(() => {
    adminFetch<{ users: AdminUser[] }>('/admin/users')
      .then(r => { setErr(''); setUsers(r.users) })
      .catch(e => setErr(e instanceof Error ? e.message : 'Failed to load users.'))
  }, [])
  useEffect(load, [load])

  const setStatus = (u: AdminUser, status: 'active' | 'disabled') => {
    const enable = status === 'active'
    a.requestConfirm({
      title: `${enable ? 'Enable' : 'Disable'} ${u.username}?`,
      detail: enable ? 'The account will be able to sign in again.' : 'Their sessions and API keys are revoked.',
      confirmLabel: enable ? 'Enable account' : 'Disable account', destructive: !enable,
      run: async () => {
        setBusy(u.user_id)
        try {
          await adminFetch('/admin/users/status', { body: { user_id: u.user_id, account_status: status } })
          a.showToast(`${u.username} ${enable ? 'enabled' : 'disabled'}.`)
          load()
        }
        catch (e) { a.showToast(e instanceof Error ? e.message : 'Update failed.') }
        finally { setBusy('') }
      },
    })
  }

  const counts = useMemo(() => users ? {
    all: users.length, admin: users.filter(u => u.is_admin).length,
    off: users.filter(u => u.account_status !== 'active').length,
    unv: users.filter(u => u.verification_required).length,
  } : null, [users])

  const rows = useMemo(() => {
    const q = uq.toLowerCase()
    return (users ?? []).filter(u =>
      (uf === 'all' || (uf === 'admin' && u.is_admin) || (uf === 'off' && u.account_status !== 'active') || (uf === 'unv' && u.verification_required))
      && `${u.username} ${u.first_name ?? ''} ${u.last_name ?? ''} ${u.email}`.toLowerCase().includes(q))
  }, [users, uf, uq])

  const FILTERS: [UFilter, string][] = [['all', 'All'], ['admin', 'Admins'], ['off', 'Disabled'], ['unv', 'Unverified']]

  return (
    <>
      <header className="a2-hd"><div><h1>Users</h1><p className="a2-mu">Who can sign in, and what they can do.</p></div></header>
      <div className="a2-row" style={{ marginBottom: 14 }}>
        {FILTERS.map(([k, label]) => (
          <button key={k} className="a2-ch" aria-pressed={uf === k} onClick={() => setUf(k)}>
            {label} <b>{counts?.[k] ?? 0}</b></button>
        ))}
        <span className="a2-sp" />
        <input className="a2-in" type="search" placeholder="Search name or email" aria-label="Search users"
          value={uq} onChange={e => setUq(e.target.value)} />
      </div>
      {err && <div className="notice error" role="alert">{err}</div>}
      {!users ? <p className="a2-mu">Loading users…</p> : (
        <div className="a2-tw"><table>
          <thead><tr><th>User</th><th>Email</th><th>Role</th><th>Status</th><th>Joined</th><th><span className="a2-vh">Actions</span></th></tr></thead>
          <tbody>
            {rows.map(u => {
              const name = [u.first_name, u.last_name].filter(Boolean).join(' ') || u.username
              return (
                <tr key={u.user_id}>
                  <td><div className="a2-who"><span className="a2-av">{initials(name)}</span>
                    <div><b>{u.username}</b><div className="a2-xs a2-mu">{name}</div></div></div></td>
                  <td>{u.email}</td>
                  <td>{u.is_admin ? bg('ac', 'Admin') : bg('', 'Member')}</td>
                  <td>{u.account_status === 'active' ? bg('ok', 'Active') : bg('bd', 'Disabled')}
                    {u.verification_required ? <> {bg('wn', 'Unverified')}</> : null}</td>
                  <td className="a2-mu">{fmtDate(u.created_at)}</td>
                  <td className="a2-ra">{u.is_admin
                    ? <span className="a2-xs a2-mu">Protected</span>
                    : u.account_status === 'active'
                      ? <button className="a2-b s d" disabled={busy === u.user_id} onClick={() => setStatus(u, 'disabled')}>Disable account</button>
                      : <button className="a2-b s" disabled={busy === u.user_id} onClick={() => setStatus(u, 'active')}>Enable account</button>}</td>
                </tr>
              )
            })}
            {!rows.length && <tr><td colSpan={6} className="a2-em">No accounts match.</td></tr>}
          </tbody>
        </table></div>
      )}
    </>
  )
}

/* ---------------- feedback trust ---------------- */

type FFilter = 'unverified' | 'trusted' | 'excluded' | 'all'
const FF: Record<FFilter, [string, (r: FeedbackRow) => boolean]> = {
  unverified: ['Needs review', r => !r.master_rating],
  trusted: ['Trusted', r => str(r.master_rating) === '1'],
  excluded: ['Excluded', r => str(r.master_rating) === '0'],
  all: ['All', () => true],
}

function RatingGroup({ label, value, onPick }: { label: string; value: number | null; onPick: (n: number | null) => void }) {
  return (
    <div className="a2-two">
      <div className="a2-f"><span>{label}</span>
        <div className="a2-row" role="group">
          {[0, 20, 40, 60, 80, 100].map(n => (
            <button key={n} type="button" className={`a2-rt ${n < 40 ? 'lo' : n === 40 ? 'md' : 'hi'}`}
              aria-pressed={value === n} onClick={() => onPick(value === n ? null : n)}>{n}</button>
          ))}
        </div>
      </div>
    </div>
  )
}

interface SchemaFeedback {
  prompt?: { possible_prompts?: string[] }
  source?: { origin?: string; conversation_id?: string; turn_index?: number; message_id?: string; model?: string; context_messages?: { role: string; text: string }[] }
  aspects?: string[]
  evidence_items?: { evidence_id: string; urls: string[] }[]
  answers?: { answer_id: string; role: string; text: string; rating: number | null; is_preferred: boolean; evidence_ids?: string[] }[]
}
const schemaFeedback = (r?: FeedbackRow | null) => r?.feedback as SchemaFeedback | undefined
const schemaAnswers = (r?: FeedbackRow | null) => {
  return schemaFeedback(r)?.answers ?? []
}

function FeedbackView() {
  const a = useAppActions()
  const st = useAppState(s => ({ pendingConfirm: s.pendingConfirm, user: s.user }))
  
  const [data, setData] = useState<{ feedback: FeedbackRow[]; stats: Record<string, number | null> } | null>(null)
  const [err, setErr] = useState('')
  const [ff, setFf] = useState<FFilter>('unverified')
  const [sel, setSel] = useState<Set<string>>(new Set())
  const [cur, setCur] = useState<string | null>(null)
  const [revType, setRevType] = useState('accuracy')
  const [origR, setOrigR] = useState<number | null>(null)
  const [corrR, setCorrR] = useState<number | null>(null)
  const [bRev, setBRev] = useState('accuracy')
  const [bOrig, setBOrig] = useState<number | null>(null)
  const [bCorr, setBCorr] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    adminFetch<{ feedback: FeedbackRow[]; stats: Record<string, number | null> }>('/admin/feedback')
      .then(d => { setErr(''); setData(d) }).catch(e => setErr(e instanceof Error ? e.message : 'Failed to load feedback.'))
  }, [])
  useEffect(load, [load])

  const list = useMemo(() => [...(data?.feedback ?? [])].reverse().filter(FF[ff][1]), [data, ff])
  const current = list.find(r => fid(r) === cur) ?? null
  const currentSchema = schemaFeedback(current)
  const currentAnswers = schemaAnswers(current)
  const currentAlternatives = currentAnswers.filter(answer => answer.role !== 'original')

  // keep selection on a visible record; auto-open first
  useEffect(() => {
    if (list.length && !list.some(r => fid(r) === cur)) setCur(fid(list[0]))
    if (!list.length) setCur(null)
  }, [list, cur])

  const trustBadge = (r: FeedbackRow) => str(r.master_rating) === '1' ? bg('ok', 'Trusted')
    : str(r.master_rating) === '0' ? bg('bd', 'Excluded') : bg('wn', 'Pending')

  const decide = useCallback(async (v: 0 | 1 | null) => {
    if (!cur) return
    const l = list
    const i = l.findIndex(r => fid(r) === cur)
    try {
      await adminFetch(`/admin/feedback/${cur}/trust`, { body: { master_rating: v } })
      const next = l[i + 1] ?? l[i - 1] ?? null
      setCur(next ? fid(next) : null)
      a.showToast(`${v === 1 ? 'Trusted' : v === 0 ? 'Excluded' : 'Cleared'} · ${list.length} in this view`)
      load()
    } catch (e) { a.showToast(e instanceof Error ? e.message : 'Trust update failed.') }
  }, [cur, list, a, load])

  const saveReview = async () => {
    if (!cur) return
    try {
      await adminFetch(`/admin/feedback/${cur}/review`, { body: { review_type: revType, original_rating: origR, corrected_rating: corrR } })
      a.showToast('Review saved.'); load()
    } catch (e) { a.showToast(e instanceof Error ? e.message : 'Review failed.') }
  }

  const batch = async (body: Record<string, unknown>) => {
    setBusy(true)
    try {
      const res = await adminFetch<{ updated?: number }>('/admin/feedback/batch', { body })
      a.showToast(`Updated ${res.updated ?? 0} record(s).`)
      setSel(new Set()); load()
    } catch (e) { a.showToast(e instanceof Error ? e.message : 'Batch update failed.') }
    finally { setBusy(false) }
  }

  const openRecord = (r: FeedbackRow) => {
    setCur(fid(r))
    const fb = schemaFeedback(r)
    const answers = schemaAnswers(r)
    setRevType(str(fb?.aspects?.[0] || r.review_type) || 'accuracy')
    setOrigR(num(answers.find(answer => answer.role === 'original')?.rating))
    setCorrR(num(answers.find(answer => answer.role === 'user_chosen')?.rating))
  }

  // keyboard: J/K move, T trust, X exclude, C clear
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (st.pendingConfirm) return // a confirm dialog owns the keyboard
      const t = e.target as HTMLElement
      if (/INPUT|SELECT|TEXTAREA|BUTTON/.test(t.tagName)) return
      if (document.querySelector('.confirm-overlay, .dialog-overlay')) return
      const k = e.key.toLowerCase()
      const i = list.findIndex(r => fid(r) === cur)
      if (k === 'j' || k === 'k') {
        const n = list[i + (k === 'j' ? 1 : -1)]
        if (n) { e.preventDefault(); openRecord(n) }
      } else if (k === 't') { e.preventDefault(); void decide(1) }
      else if (k === 'x') { e.preventDefault(); void decide(0) }
      else if (k === 'c') { e.preventDefault(); void decide(null) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (err) return <div className="notice error" role="alert">{err}</div>
  if (!data) return <p className="a2-mu">Loading feedback…</p>

  const stats = data.stats
  const counts = { unverified: data.feedback.filter(r => !r.master_rating).length,
    trusted: data.feedback.filter(r => str(r.master_rating) === '1').length,
    excluded: data.feedback.filter(r => str(r.master_rating) === '0').length, all: data.feedback.length }
  const allSel = list.length > 0 && list.every(r => sel.has(fid(r)))

  return (
    <>
      <header className="a2-hd"><div><h1>Feedback trust</h1>
        <p className="a2-mu">Decide which corrections become evidence in future answers.</p></div>
        {!!stats.malformed_rows && bg('wn', `${stats.malformed_rows} malformed legacy rows preserved`)}
      </header>
      <div className="a2-bar" role="img" aria-label={`${counts.trusted} trusted, ${counts.unverified} pending, ${counts.excluded} excluded`}>
        <i className="ok" style={{ flex: counts.trusted }} />
        <i className="wn" style={{ flex: counts.unverified }} />
        <i className="bd" style={{ flex: counts.excluded }} />
      </div>
      <div className="a2-row" style={{ marginBottom: 14 }}>
        {(Object.keys(FF) as FFilter[]).map(k => (
          <button key={k} className="a2-ch" aria-pressed={ff === k}
            onClick={() => { setFf(k); setSel(new Set()) }}>{FF[k][0]} <b>{counts[k]}</b></button>
        ))}
      </div>
      {sel.size > 0 && (
        <div className="a2-bulk">
          <b>{sel.size} selected</b>
          <button className="a2-b s" disabled={busy} onClick={() => a.requestConfirm({ title: `Trust ${sel.size} record(s)?`, detail: 'Trusted records with a suggested answer become evidence in future answers.', confirmLabel: 'Trust', run: () => batch({ feedback_ids: [...sel], master_rating: 1 }) })}>Trust</button>
          <button className="a2-b s d" disabled={busy} onClick={() => a.requestConfirm({ title: `Exclude ${sel.size} record(s)?`, detail: 'Excluded records are not used as evidence.', confirmLabel: 'Exclude', destructive: true, run: () => batch({ feedback_ids: [...sel], master_rating: 0 }) })}>Exclude</button>
          <button className="a2-b s" disabled={busy} onClick={() => a.requestConfirm({ title: `Clear trust on ${sel.size} record(s)?`, detail: 'These records return to Needs review.', confirmLabel: 'Clear trust', run: () => batch({ feedback_ids: [...sel], master_rating: null }) })}>Clear</button>
          <span className="a2-sp" />
          <select className="a2-in" value={bRev} onChange={e => setBRev(e.target.value)} aria-label="Review type">
            {REVIEW_TYPES.map(t => <option key={t} value={t}>{t}</option>)}
          </select>
          <select className="a2-in" value={bOrig ?? ''} onChange={e => setBOrig(e.target.value === '' ? null : Number(e.target.value))} aria-label="Original rating">
            <option value="">Original /100</option>{[0, 20, 40, 60, 80, 100].map(n => <option key={n} value={n}>{n}</option>)}
          </select>
          <select className="a2-in" value={bCorr ?? ''} onChange={e => setBCorr(e.target.value === '' ? null : Number(e.target.value))} aria-label="Corrected rating">
            <option value="">Corrected /100</option>{[0, 20, 40, 60, 80, 100].map(n => <option key={n} value={n}>{n}</option>)}
          </select>
          <button className="a2-b s" disabled={busy}
            onClick={() => a.requestConfirm({ title: `Apply review to ${sel.size} record(s)?`, detail: `Sets the review type to “${bRev}”.`, confirmLabel: 'Apply review', run: () => batch({ feedback_ids: [...sel], review_type: bRev, original_rating: bOrig, corrected_rating: bCorr }) })}>Apply review</button>
        </div>
      )}
      <div className="a2-desk">
        <div className="a2-q">
          <label className="a2-sa">
            <input type="checkbox" checked={allSel}
              onChange={() => setSel(allSel ? new Set() : new Set(list.map(fid)))} />
            Select all in this view</label>
          {list.length ? list.map(r => {
            const id = fid(r)
            return (
              <div key={id} className="a2-qi" aria-current={id === cur}>
                <input type="checkbox" aria-label="Select record" checked={sel.has(id)}
                  onChange={() => setSel(prev => { const n = new Set(prev); n.has(id) ? n.delete(id) : n.add(id); return n })} />
                <button type="button" className="a2-qb" onClick={() => openRecord(r)}>
                  <span className="a2-qt">{str(r.question) || '(no question)'}</span>
                  <span className="a2-qm">
                    {bg('', str(r.feedback_type) || str(r.record_type))}
                    {schemaAnswers(r).some(answer => answer.rating != null) && <span>{schemaAnswers(r).find(answer => answer.role === 'original')?.rating ?? '–'} → {schemaAnswers(r).find(answer => answer.role === 'user_chosen')?.rating ?? '–'} /100</span>}
                    {trustBadge(r)}
                    <span>{str(r.username) || str(r.user_id).slice(0, 12) || '—'} · {ago(str(r.timestamp) || str(r.created_at))}</span>
                  </span>
                </button>
              </div>
            )
          }) : <p className="a2-em">Nothing here. New feedback appears under Needs review.</p>}
        </div>
        {current ? (
          <aside className="a2-pn" aria-label="Review feedback">
            <div className="a2-f"><span>Schema record</span><p>{str(current.record_id)} · {str(current['title '])}</p><p className="a2-xs a2-mu">{str(current.schema)} v{str(current.schema_version)} · {str(current.collection)} · {str(current.kind)}</p></div>
            <div className="a2-f"><span>Question</span><p>{str(current.question)}</p></div>
            {!!currentSchema?.prompt?.possible_prompts?.length && <div className="a2-f"><span>Possible prompts</span><ul>{currentSchema.prompt?.possible_prompts?.map((prompt, i) => <li key={i}>{prompt}</li>)}</ul></div>}
            {Array.isArray(current.tags) && current.tags.length > 0 && <div className="a2-f"><span>Tags</span><p>{current.tags.join(' · ')}</p></div>}
            <div className="a2-f"><span>Source links</span><p className="a2-xs a2-mu">{str(currentSchema?.source?.origin)} · conversation {str(currentSchema?.source?.conversation_id) || 'unlinked'} · turn {str(currentSchema?.source?.turn_index) || '—'} · message {str(currentSchema?.source?.message_id) || 'unlinked'} · {str(currentSchema?.source?.model) || 'model not recorded'}</p></div>
            {!!currentSchema?.source?.context_messages?.length && <div className="a2-f"><span>Conversation context</span>{currentSchema.source.context_messages.map((m, i) => <p key={i}><b>{m.role}</b> · {m.text}</p>)}</div>}
            {!!currentSchema?.aspects?.length && <div className="a2-f"><span>Aspects</span><p>{currentSchema.aspects.join(' · ')}</p></div>}
            {currentSchema?.evidence_items?.map((ev, i) => <div className="a2-f" key={ev.evidence_id || i}><span>Evidence {ev.evidence_id}</span>{ev.urls?.map(url => <p key={url}><a href={url} target="_blank" rel="noreferrer">{url}</a></p>)}</div>)}
            {str(current.original_answer) && <div className="a2-f">
              <span>Original answer · {currentAnswers.find(answer => answer.role === 'original')?.rating ?? 'Not rated'}/100</span>
              <p className="a2-mu a2-sc">{str(current.original_answer)}</p>
            </div>}
            <div className="a2-f"><span>Suggested answers</span>
              {currentAlternatives.length
                ? currentAlternatives.map((alternative, index) => <div key={index}>
                  <p className="a2-sg a2-sc">{alternative.text}</p>
                  <span className="a2-xs a2-mu">{alternative.role} · {alternative.rating ?? 'Not rated'}/100{alternative.is_preferred ? ' · preferred' : ''}</span>
                </div>)
                : str(current.correct_answer)
                  ? <p className="a2-sg a2-sc">{str(current.correct_answer)}</p>
                  : <p className="a2-mu a2-sc">No suggested answer was submitted with this feedback.</p>}</div>
            {str(current.reasoning) && <div className="a2-f"><span>Reasoning</span><p>{str(current.reasoning)}</p></div>}
            {str(current.user_comment) && <div className="a2-f"><span>Comment</span><p>{str(current.user_comment)}</p></div>}
            <label className="a2-f"><span>Review type</span>
              <select className="a2-in" value={revType} onChange={e => setRevType(e.target.value)}>
                {REVIEW_TYPES.map(t => <option key={t} value={t}>{t}</option>)}
              </select></label>
            <RatingGroup label="Original answer rating" value={origR} onPick={setOrigR} />
            <RatingGroup label="Corrected answer rating" value={corrR} onPick={setCorrR} />
            <button className="a2-b" onClick={() => void saveReview()}>Save review</button>
            <div className="a2-dec">
              <button className="a2-b d" onClick={() => void decide(0)}>Exclude <kbd>X</kbd></button>
              <button className="a2-b" onClick={() => void decide(null)}>Clear <kbd>C</kbd></button>
              <button className="a2-b p" onClick={() => void decide(1)}>Trust <kbd>T</kbd></button>
            </div>
            <p className="a2-xs a2-mu">Trusted records with a suggested answer join the shared Trusted feedback collection and are used as evidence in future answers. Use J and K to move through the queue.</p>
          </aside>
        ) : <div className="a2-pn a2-em">Pick a record to review it.</div>}
      </div>
    </>
  )
}

/* ---------------- recovery ---------------- */

function RecoveryView() {
  const a = useAppActions()
  const st = useAppState(s => ({ pendingConfirm: s.pendingConfirm, user: s.user }))
  
  const [rows, setRows] = useState<RecoveryRequest[] | null>(null)
  const [err, setErr] = useState('')
  const [token, setToken] = useState<string | null>(null)
  const [busy, setBusy] = useState('')

  const load = useCallback(() => {
    adminFetch<{ requests: RecoveryRequest[] }>('/admin/recovery')
      .then(r => { setErr(''); setRows([...r.requests].sort((x, y) => (x.request_status === 'pending' ? 0 : 1) - (y.request_status === 'pending' ? 0 : 1))) })
      .catch(e => setErr(e instanceof Error ? e.message : 'Failed to load recovery requests.'))
  }, [])
  useEffect(load, [load])

  const act = (id: string, approve: boolean) => {
    const r = rows?.find(x => x.request_id === id)
    a.requestConfirm({
      title: `${approve ? 'Approve' : 'Reject'} recovery request?`,
      detail: approve
        ? `Issues a one-time password reset token for ${r?.username || r?.lookup_value || 'this account'}. Share it over a trusted channel.`
        : `Rejects the reset request from ${r?.username || r?.lookup_value || 'this account'}.`,
      confirmLabel: approve ? 'Approve' : 'Reject', destructive: !approve,
      run: async () => {
        setBusy(id)
        try {
          const res = await adminFetch<{ reset_token?: string }>(`/admin/recovery/${approve ? 'approve' : 'reject'}`, { body: { request_id: id } })
          if (res.reset_token) setToken(res.reset_token)
          else a.showToast('Request rejected.')
          load()
        } catch (e) { a.showToast(e instanceof Error ? e.message : 'Action failed.') }
        finally { setBusy('') }
      },
    })
  }

  return (
    <>
      <header className="a2-hd"><div><h1>Recovery</h1><p className="a2-mu">Approve or reject password reset requests.</p></div></header>
      {token && (
        <div className="a2-nt tk">
          <div><b>Password reset token issued</b>
            <p>Share it securely with the user. It is shown once.</p>
            <code className="a2-mono">{token}</code></div>
          <div className="a2-row">
            <button className="a2-b s" onClick={() => { void navigator.clipboard.writeText(token).then(() => a.showToast('Token copied.'), () => a.showToast('Copy failed — select the token manually.')) }}>Copy token</button>
            <button className="a2-b s" onClick={() => setToken(null)}>Dismiss</button>
          </div>
        </div>
      )}
      {err && <div className="notice error" role="alert">{err}</div>}
      {!rows ? <p className="a2-mu">Loading recovery requests…</p> : !rows.length ? <p className="a2-em">No recovery requests.</p> : (
        <div className="a2-rl">
          {rows.map(r => (
            <article key={r.request_id} className="a2-rq">
              <div>
                <b>{r.username || r.lookup_value}</b> <span className="a2-mu">{r.email}</span>{' '}
                {r.contact_verified ? bg('ok', 'Verified contact') : bg('wn', 'Contact not verified')}
                <p>{r.request_message}</p>
                <span className="a2-xs a2-mu">{fmtDate(r.timestamp)}</span>
                {r.request_status === 'pending' && !r.contact_verified &&
                  <p className="a2-xs a2-wnx">Confirm this person’s identity another way before approving.</p>}
              </div>
              <div className="a2-row">
                {r.request_status === 'pending' ? <>
                  <button className="a2-b s d" disabled={busy === r.request_id} onClick={() => act(r.request_id, false)}>Reject</button>
                  <button className="a2-b s p" disabled={busy === r.request_id} onClick={() => act(r.request_id, true)}>Approve</button>
                </> : bg(r.request_status === 'approved' ? 'ok' : '', r.request_status[0].toUpperCase() + r.request_status.slice(1))}
              </div>
            </article>
          ))}
        </div>
      )}
    </>
  )
}

/* ---------------- audit ---------------- */

function AuditView() {
  const [rows, setRows] = useState<AuditEvent[] | null>(null)
  const [err, setErr] = useState('')
  const [aq, setAq] = useState('')

  useEffect(() => {
    adminFetch<{ events: AuditEvent[] }>('/admin/audit')
      .then(r => { setErr(''); setRows([...r.events].reverse()) }).catch(e => setErr(e instanceof Error ? e.message : 'Failed to load audit log.'))
  }, [])

  const filtered = useMemo(() => {
    const q = aq.toLowerCase()
    return (rows ?? []).filter(r => `${r.admin_user_id} ${r.action} ${r.request_id ?? ''} ${r.subject_user_id ?? ''}`.toLowerCase().includes(q))
  }, [rows, aq])

  return (
    <>
      <header className="a2-hd"><div><h1>Audit log</h1><p className="a2-mu">Every administrator action, newest first.</p></div></header>
      <div className="a2-row" style={{ marginBottom: 14 }}>
        <input className="a2-in" type="search" placeholder="Filter by admin, action or subject" aria-label="Filter audit log"
          value={aq} onChange={e => setAq(e.target.value)} style={{ maxWidth: 360 }} />
      </div>
      {err && <div className="notice error" role="alert">{err}</div>}
      {!rows ? <p className="a2-mu">Loading audit log…</p> : (
        <div className="a2-tw"><table>
          <thead><tr><th>When</th><th>Admin</th><th>Action</th><th>Request</th><th>Subject</th></tr></thead>
          <tbody>
            {filtered.map(r => (
              <tr key={r.audit_id}>
                <td className="a2-mu">{ago(r.timestamp)}</td>
                <td>{r.admin_user_id}</td>
                <td>{bg('', r.action)}</td>
                <td className="a2-mu a2-mono">{r.request_id || '—'}</td>
                <td className="a2-mu">{r.subject_user_id || '—'}</td>
              </tr>
            ))}
            {!filtered.length && <tr><td colSpan={5} className="a2-em">No events match.</td></tr>}
          </tbody>
        </table></div>
      )}
    </>
  )
}

/* ---------------- system (live monitor) ---------------- */

interface MonitorSnapshot {
  overview: {
    version: string; uptime_s: number
    model: Record<string, unknown>
    active_generations: number; background_tasks: number
    counts: { users: number; active_api_keys: number; knowledge?: Record<string, unknown> }
    metrics: Record<string, unknown>
  }
  sessions: { user_id: string; session_id: string; username?: string; created_at: number; expires_at: number }[]
  keys: Record<string, unknown>[]
  requests: Record<string, unknown>[]
  active: { request_id: string; user_id: string }[]
  logs: Record<string, unknown>[]
}

const fmtUptime = (s: number) => s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m` : `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`
const fmtTs = (t: unknown) => { const n = Number(t); return Number.isFinite(n) && n > 0 ? new Date(n * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—' }

function SystemView() {
  const a = useAppActions()
  const st = useAppState(s => ({ pendingConfirm: s.pendingConfirm, user: s.user }))
  
  const [snap, setSnap] = useState<MonitorSnapshot | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState('')

  const load = useCallback(() => {
    adminFetch<MonitorSnapshot>('/admin/monitor/snapshot?limit=60')
      .then(d => { setErr(''); setSnap(d) }).catch(e => setErr(e instanceof Error ? e.message : 'Failed to load monitor data.'))
  }, [])
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t) }, [load])

  const post = async (path: string, body: Record<string, unknown>, key: string) => {
    setBusy(key)
    try { await adminFetch(path, { body }); a.showToast('Done.'); load() }
    catch (e) { a.showToast(e instanceof Error ? e.message : 'Action failed.') }
    finally { setBusy('') }
  }

  if (err) return <div className="notice error" role="alert">{err}</div>
  if (!snap) return <p className="a2-mu">Loading system monitor…</p>

  const ov = snap.overview
  const m = ov.model ?? {}
  const met = ov.metrics ?? {}
  const knowledge = ov.counts?.knowledge ?? {}

  return (
    <>
      <header className="a2-hd">
        <div><h1>System</h1><p className="a2-mu">Live backend state — sessions, keys, requests and activity. Auto-refreshes every 15s.</p></div>
        <button className="a2-b s" onClick={load}><Icon name="refresh" size={13} /> Refresh</button>
      </header>

      <section className="a2-sx"><h2>Runtime</h2>
        <dl>
          <dt>Version</dt><dd>{str(ov.version)}</dd>
          <dt>Uptime</dt><dd>{fmtUptime(ov.uptime_s)}</dd>
          <dt>Model</dt><dd>{str(m.backend)}{m.loaded ? ' · loaded' : ''}</dd>
          <dt>Queue</dt><dd>{str(m.queue ?? '—')}</dd>
          <dt>Active generations</dt><dd>{ov.active_generations}</dd>
          <dt>Background tasks</dt><dd>{ov.background_tasks}</dd>
          {m.last_error ? <><dt>Last error</dt><dd className="a2-wnx">{str(m.last_error)}</dd></> : null}
        </dl></section>

      <section className="a2-sx"><h2>Counts & metrics (24h)</h2>
        <div>
          <div className="a2-sr"><span className="a2-mono">users</span><span /><span className="a2-mu">{ov.counts?.users ?? 0}</span></div>
          <div className="a2-sr"><span className="a2-mono">api keys</span><span /><span className="a2-mu">{ov.counts?.active_api_keys ?? 0}</span></div>
          <div className="a2-sr"><span className="a2-mono">knowledge docs</span><span /><span className="a2-mu">{str(knowledge.documents ?? knowledge.docs ?? '—')}</span></div>
          <div className="a2-sr"><span className="a2-mono">requests</span><span /><span className="a2-mu">{str(met.n ?? '—')}</span></div>
          <div className="a2-sr"><span className="a2-mono">avg latency</span><span /><span className="a2-mu">{met.avg_latency != null ? `${Math.round(Number(met.avg_latency))} ms` : '—'}</span></div>
          <div className="a2-sr"><span className="a2-mono">p95 latency</span><span /><span className="a2-mu">{met.p95_latency != null ? `${Math.round(Number(met.p95_latency))} ms` : '—'}</span></div>
          <div className="a2-sr"><span className="a2-mono">errors</span><span /><span className="a2-mu">{str(met.errors ?? 0)}</span></div>
          <div className="a2-sr"><span className="a2-mono">tokens</span><span /><span className="a2-mu">{str(met.tokens ?? '—')}</span></div>
        </div></section>

      <section className="a2-sx"><h2>Recent requests</h2>
        {!snap.requests.length ? <p className="a2-mu">No request metrics yet.</p> : (
          <div className="a2-tw"><table>
            <thead><tr><th>When</th><th>User</th><th>Kind</th><th>Model</th><th className="a2-ra">Latency</th><th className="a2-ra">Tokens</th><th>Status</th></tr></thead>
            <tbody>{snap.requests.slice(0, 12).map((r, i) => (
              <tr key={i}>
                <td className="a2-mu">{fmtTs(r.ts)}</td>
                <td className="a2-xs">{str(r.user_id) || '—'}</td>
                <td className="a2-xs">{str(r.kind) || '—'}</td>
                <td className="a2-xs">{str(r.model) || '—'}</td>
                <td className="a2-ra a2-mu">{r.latency_ms != null ? `${Math.round(Number(r.latency_ms))} ms` : '—'}</td>
                <td className="a2-ra a2-mu">{r.prompt_tokens != null || r.completion_tokens != null ? `${Number(r.prompt_tokens ?? 0)}+${Number(r.completion_tokens ?? 0)}` : '—'}</td>
                <td>{r.error ? bg('bd', 'error') : bg('ok', 'ok')}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}</section>

      <section className="a2-sx"><h2>Active requests</h2>
        {!snap.active.length ? <p className="a2-mu">None running.</p> : (
          <div className="a2-rl">{snap.active.map(r => (
            <article key={r.request_id} className="a2-rq">
              <div><b className="a2-mono">{r.request_id.slice(0, 12)}</b>
                <p className="a2-mu">user {r.user_id}</p></div>
              <button className="a2-b s d" disabled={busy === r.request_id}
                onClick={() => a.requestConfirm({ title: 'Cancel this request?', destructive: true, confirmLabel: 'Cancel',
                  run: () => post(`/admin/monitor/requests/${r.request_id}/cancel`, {}, r.request_id) })}>Cancel</button>
            </article>
          ))}</div>
        )}</section>

      <section className="a2-sx"><h2>Sessions</h2>
        {!snap.sessions.length ? <p className="a2-mu">No active sessions.</p> : (
          <div className="a2-tw"><table>
            <thead><tr><th>User</th><th>Session</th><th>Created</th><th>Expires</th><th /></tr></thead>
            <tbody>{snap.sessions.map(s => (
              <tr key={s.session_id}>
                <td><b>{s.username || s.user_id}</b></td>
                <td className="a2-mono a2-xs">{s.session_id.slice(0, 12)}…</td>
                <td className="a2-mu">{fmtTs(s.created_at)}</td>
                <td className="a2-mu">{fmtTs(s.expires_at)}</td>
                <td className="a2-ra">{s.user_id !== st.user?.user_id && (
                  <button className="a2-b s d" disabled={busy === `kick-${s.user_id}`}
                    onClick={() => a.requestConfirm({ title: `Force-disconnect ${s.username || s.user_id}?`, destructive: true,
                      detail: 'Revokes all their sessions and API keys.', confirmLabel: 'Kick',
                      run: () => post('/admin/monitor/kick', { user_id: s.user_id }, `kick-${s.user_id}`) })}>Kick</button>)}
                </td>
              </tr>
            ))}</tbody>
          </table></div>
        )}</section>

      <section className="a2-sx"><h2>API keys</h2>
        {!snap.keys.length ? <p className="a2-mu">No API keys.</p> : (
          <div className="a2-tw"><table>
            <thead><tr><th>User</th><th>Key</th><th>Created</th><th>Last used</th><th /></tr></thead>
            <tbody>{snap.keys.map((k, i) => {
              const kid = str(k.key_id ?? k.id ?? i)
              const revoked = !!k.revoked
              return (
                <tr key={kid}>
                  <td><b>{str(k.username) || str(k.user_id)}</b></td>
                  <td className="a2-mono a2-xs">{str(k.name ?? k.label ?? k.prefix ?? kid).slice(0, 24)}</td>
                  <td className="a2-mu">{fmtTs(k.created_at)}</td>
                  <td className="a2-mu">{fmtTs(k.last_used_at ?? k.last_used)}</td>
                  <td className="a2-ra">{!revoked && (
                    <button className="a2-b s d" disabled={busy === `key-${kid}`}
                      onClick={() => a.requestConfirm({ title: 'Revoke this API key?', destructive: true, confirmLabel: 'Revoke',
                        run: () => post('/admin/monitor/revoke-key', { user_id: str(k.user_id), key_id: kid }, `key-${kid}`) })}>Revoke</button>)}
                  </td>
                </tr>
              )
            })}</tbody>
          </table></div>
        )}</section>

      <section className="a2-sx"><h2>Recent activity</h2>
        {!snap.logs.length ? <p className="a2-mu">No activity logged.</p> : (
          <div className="a2-tw"><table>
            <thead><tr><th>When</th><th>User</th><th>Action</th><th>Detail</th><th>Status</th></tr></thead>
            <tbody>{snap.logs.slice(0, 40).map((l, i) => (
              <tr key={i}>
                <td className="a2-mu">{fmtTs(l.ts)}</td>
                <td>{str(l.username) || '—'}</td>
                <td>{bg('', str(l.action ?? l.category ?? 'request'))}</td>
                <td className="a2-xs a2-mu" style={{ maxWidth: 280 }}><div className="truncate" title={str(l.detail ?? l.path)}>{str(l.detail ?? l.path) || '—'}</div></td>
                <td className="a2-mu">{l.status == null ? 'event' : str(l.status)}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}</section>
    </>
  )
}

/* ---------------- shell ---------------- */

const TABS: [string, string, IconName][] = [
  ['users', 'Users', 'user'], ['feedback', 'Feedback trust', 'admin'],
  ['recovery', 'Recovery', 'refresh'], ['audit', 'Audit log', 'activity'], ['system', 'System', 'ops'],
]
type IconName = 'user' | 'admin' | 'refresh' | 'activity' | 'ops'

const VIEWS: Record<string, () => JSX.Element> = {
  users: UsersView, feedback: FeedbackView, recovery: RecoveryView, audit: AuditView, system: SystemView,
}

export default function AdminPage() {
  const [tab, setTab] = useState('users')
  const [unlocked, setUnlocked] = useState(() => !!getAdminKey())
  const View = VIEWS[tab]

  useEffect(() => {
    const onLocked = () => setUnlocked(false)
    window.addEventListener('rama:admin-locked', onLocked)
    return () => window.removeEventListener('rama:admin-locked', onLocked)
  }, [])

  if (!unlocked) return <Gate onUnlocked={() => setUnlocked(true)} />

  return (
    <div className="a2-shell">
      <nav className="a2-rail" aria-label="Administration">
        <div className="a2-brand"><span>Rama</span><small>Users, trust and admin</small></div>
        <div className="a2-tl" role="tablist" aria-orientation="vertical">
          {TABS.map(([k, label, icon]) => (
            <button key={k} role="tab" aria-selected={tab === k}
              className="a2-nv" onClick={() => setTab(k)}>
              <Icon name={icon} size={16} /> {label}
            </button>
          ))}
        </div>
        <div className="a2-lockbox">
          <p className="a2-xs a2-mu">Admin key active in this tab</p>
          <button className="a2-b s" onClick={() => { setAdminKey(null); window.dispatchEvent(new Event('rama:admin-locked')); setUnlocked(false) }}>
            <Icon name="lock" size={13} /> Lock</button>
        </div>
      </nav>
      <main className="a2-mn" role="tabpanel"><View /></main>
    </div>
  )
}

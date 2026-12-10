// Prompt 10 — Mission & Execution Workbench surface.
// Real backend contract: /api/v5/missions* via lib/missions seam.
// List + create + detail with bounded polling on non-terminal missions.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  missions, missionTitle, missionProgress,
  NONTERMINAL_MISSION_STATES,
  type CapabilityItem, type MissionCreateInput, type MissionDetail,
  type MissionSummary,
} from '../../lib/missions/missions'
import type { ApiErrorKind } from '../../lib/api/result'
import { api } from '../../lib/api/client'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'

const POLL_MS = 4000
const TERMINAL = new Set(['succeeded', 'failed', 'partially_succeeded',
  'cancelled', 'blocked'])

function errText(kind: ApiErrorKind): string {
  switch (kind) {
    case 'not_found': return 'Missions are unavailable or this mission is not visible to you.'
    case 'forbidden': return 'You do not have permission for this action.'
    case 'unauthorized': return 'Your session expired — sign in again.'
    case 'validation': return 'The request was rejected — check the mission details.'
    case 'network': return 'Network error — check your connection and retry.'
    default: return 'The mission service failed — try again.'
  }
}

function fmtTime(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString()
}

function stateClass(state: string): string {
  if (state === 'succeeded') return 'success'
  if (state === 'failed' || state === 'blocked') return 'error'
  if (state === 'cancelled' || state === 'partially_succeeded') return 'warning'
  return 'info'
}

interface DraftTask { id: string; objective: string; capability_ref: string; dependencies: string }

type ReviewableTask = MissionDetail['tasks'][number]

/** Plan 14 WP-I — parent handoff review: pending shows accept/reject,
 * accepted/rejected show the durable decision. Server-confirmed only —
 * no optimistic state; duplicate submits blocked while in flight. */
export function HandoffReview({ missionId, task, onDecided }:
    { missionId: string; task: ReviewableTask;
      onDecided: () => void }) {
  const h = task.handoff
  const [busy, setBusy] = useState<'accept' | 'reject' | null>(null)
  const [err, setErr] = useState('')
  const [reason, setReason] = useState('')
  const [showReason, setShowReason] = useState(false)
  if (!h?.handoff_id) {
    return <div className="muted">handoff: {h?.status ?? 'unknown'}</div>
  }
  const decision = h.review?.decision
  const statusLine =
    `handoff: ${h.status ?? 'unknown'}` +
    (h.summary ? ` — ${h.summary}` : '')
  if (decision === 'accepted') {
    return (
      <div className="muted">
        <span className="badge" style={{color: 'var(--ok, #1a7f37)'}}>accepted</span>{' '}
        {statusLine}
        {h.review?.decided_at ? ` · ${fmtTime(h.review.decided_at)}` : ''}
      </div>)
  }
  if (decision === 'rejected') {
    return (
      <div className="muted">
        <span className="badge" style={{color: 'var(--danger, #c00)'}}>rejected</span>{' '}
        {statusLine}
        {h.review?.reason ? ` — ${h.review.reason}` : ''}
      </div>)
  }
  const decide = async (d: 'accept' | 'reject') => {
    if (busy) return
    setBusy(d); setErr('')
    const r = await missions.reviewHandoff(
      missionId, h.handoff_id!, d,
      d === 'reject' ? (reason || undefined) : undefined)
    setBusy(null)
    if (r.ok) { setShowReason(false); onDecided() }
    else setErr(errText(r.kind))
  }
  return (
    <div>
      <div className="muted">
        <span className="badge">awaiting review</span> {statusLine}
      </div>
      {showReason && (
        <input
          className="input"
          placeholder="rejection reason (optional)"
          value={reason}
          onChange={e => setReason(e.target.value)}
          disabled={busy !== null}
        />)}
      <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
        <button className="btn btn-primary" disabled={busy !== null}
          onClick={() => void decide('accept')}>
          {busy === 'accept' ? 'Accepting…' : 'Accept'}</button>
        <button className="btn" disabled={busy !== null}
          onClick={() => showReason ? void decide('reject')
            : setShowReason(true)}>
          {busy === 'reject' ? 'Rejecting…'
            : showReason ? 'Confirm reject' : 'Reject'}</button>
      </div>
      {err && <div className="muted" style={{ color: 'var(--danger,#c00)' }}>{err}</div>}
    </div>)
}

export default function MissionsPage() {
  const { projects } = useAppState(s => ({ projects: s.projects }))
  const a = useAppActions()
  const [items, setItems] = useState<MissionSummary[]>([])
  const [listState, setListState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [listError, setListError] = useState('')
  const [scopeFilter, setScopeFilter] = useState('all')
  const [stateFilter, setStateFilter] = useState('')
  const [projectFilter, setProjectFilter] = useState('')

  const [selectedId, setSelectedId] = useState<string | null>(() => {
    const m = window.location.pathname.match(/^\/missions\/([^/]+)/)
    return m ? decodeURIComponent(m[1]) : null
  })
  const [detail, setDetail] = useState<MissionDetail | null>(null)
  const [detailState, setDetailState] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle')
  const [detailError, setDetailError] = useState('')
  const [stale, setStale] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')

  const [showCreate, setShowCreate] = useState(false)
  const [caps, setCaps] = useState<CapabilityItem[] | null>(null)
  const [capsError, setCapsError] = useState('')
  const [agents, setAgents] = useState<{
    agents: { agent_id: string; profile_key: string; health: string }[];
    profiles: { profile_key: string; agent_type: string;
      capabilities: string[]; tool_ids: string[] }[];
  } | null>(null)
  const [form, setForm] = useState({
    title: '', objective: '', scopeType: 'personal' as 'personal' | 'project',
    projectId: '', capabilityRef: '',
  })
  const [draftTasks, setDraftTasks] = useState<DraftTask[]>([
    { id: 'step-1', objective: '', capability_ref: '', dependencies: '' },
  ])
  const [formError, setFormError] = useState('')

  const reqVersion = useRef(0)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const selectMission = useCallback((id: string | null) => {
    setSelectedId(id)
    const url = id ? `/missions/${encodeURIComponent(id)}` : '/missions'
    window.history.pushState({}, '', url)
  }, [])

  // URL recovery: /missions/<id> deep link + browser back/forward
  useEffect(() => {
    const onPop = () => {
      const m = window.location.pathname.match(/^\/missions\/([^/]+)/)
      setSelectedId(m ? decodeURIComponent(m[1]) : null)
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const loadList = useCallback(async () => {
    setListState('loading')
    const r = await missions.list({
      scope: scopeFilter !== 'all' ? scopeFilter : undefined,
      state: stateFilter || undefined,
      project_id: projectFilter || undefined,
      limit: 100,
    })
    if (r.ok) {
      setItems(r.value.items)
      setListState('ready')
      setListError('')
    } else {
      setListState('error')
      setListError(errText(r.kind))
    }
  }, [scopeFilter, stateFilter, projectFilter])

  useEffect(() => { void loadList() }, [loadList])

  useEffect(() => {
    let live = true
    void api.agents.discovery().then(r => {
      if (live && r && typeof r === 'object' && 'agents' in r) {
        setAgents(r as never)
      }
    }).catch(() => {})
    return () => { live = false }
  }, [])

  const loadDetail = useCallback(async (id: string, quiet = false) => {
    const v = ++reqVersion.current
    if (!quiet) setDetailState('loading')
    const r = await missions.get(id)
    if (v !== reqVersion.current) return
    if (r.ok) {
      setDetail(r.value)
      setDetailState('ready')
      setDetailError('')
      setStale(false)
    } else {
      if (!quiet) {
        setDetailState('error')
        setDetailError(errText(r.kind))
      } else {
        setStale(true)
      }
    }
  }, [])

  useEffect(() => {
    if (selectedId) void loadDetail(selectedId)
    else { setDetail(null); setDetailState('idle') }
    return () => { reqVersion.current += 1 }
  }, [selectedId, loadDetail])

  // bounded polling while the selected mission is non-terminal
  useEffect(() => {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null }
    if (!selectedId || !detail) return
    if (!NONTERMINAL_MISSION_STATES.has(detail.state)) return
    pollRef.current = setInterval(() => {
      if (document.visibilityState === 'hidden') return
      void loadDetail(selectedId, true)
    }, POLL_MS)
    return () => { if (pollRef.current) clearInterval(pollRef.current) }
  }, [selectedId, detail?.state, loadDetail]) // eslint-disable-line react-hooks/exhaustive-deps

  const openCreate = useCallback(async () => {
    setShowCreate(true)
    setFormError('')
    setCapsError('')
    if (caps === null) {
      const r = await missions.capabilities()
      if (r.ok) setCaps(r.value)
      else setCapsError(errText(r.kind))
    }
  }, [caps])

  const setTask = (i: number, patch: Partial<DraftTask>) =>
    setDraftTasks(ts => ts.map((t, j) => (j === i ? { ...t, ...patch } : t)))

  const submitCreate = useCallback(async () => {
    setFormError('')
    const objective = form.objective.trim()
    if (!objective) { setFormError('Objective is required.'); return }
    if (form.scopeType === 'project' && !form.projectId) {
      setFormError('Choose a project.'); return
    }
    const tasks = draftTasks
      .map(t => ({ ...t, id: t.id.trim(), objective: t.objective.trim(),
        dependencies: t.dependencies.split(',').map(s => s.trim()).filter(Boolean) }))
      .filter(t => t.id || t.objective)
    if (!tasks.length) { setFormError('Add at least one task.'); return }
    if (tasks.some(t => !t.id || !t.objective)) {
      setFormError('Every task needs an id and an objective.'); return
    }
    const ids = new Set(tasks.map(t => t.id))
    if (ids.size !== tasks.length) { setFormError('Task ids must be unique.'); return }
    for (const t of tasks) {
      if (t.dependencies.includes(t.id)) { setFormError(`Task ${t.id} depends on itself.`); return }
      const unknown = t.dependencies.filter(d => !ids.has(d))
      if (unknown.length) { setFormError(`Task ${t.id} depends on unknown task(s): ${unknown.join(', ')}.`); return }
    }
    const defaultCap = form.capabilityRef || undefined
    if (!defaultCap && tasks.some(t => !t.capability_ref)) {
      setFormError('Select a capability (mission-level or per task).'); return
    }
    const input: MissionCreateInput = {
      title: form.title.trim(),
      objective,
      scope: form.scopeType === 'project'
        ? { type: 'project', project_id: form.projectId }
        : { type: 'personal' },
      capability_ref: defaultCap,
      tasks: tasks.map(t => ({
        id: t.id, objective: t.objective,
        capability_ref: t.capability_ref || undefined,
        dependencies: t.dependencies,
      })),
    }
    setBusy(true)
    const r = await missions.create(input)
    setBusy(false)
    if (r.ok) {
      setShowCreate(false)
      setNotice(`Mission ${missionTitle(r.value)} launched.`)
      setForm({ title: '', objective: '', scopeType: 'personal', projectId: '', capabilityRef: '' })
      setDraftTasks([{ id: 'step-1', objective: '', capability_ref: '', dependencies: '' }])
      void loadList()
      selectMission(r.value.mission_id)
    } else {
      setFormError(errText(r.kind) + (r.kind === 'validation' ? ` (${r.message})` : ''))
    }
  }, [form, draftTasks, loadList, selectMission])

  const doCancel = useCallback(() => {
    if (!selectedId || !detail) return
    a.requestConfirm({
      title: 'Cancel this mission?',
      detail: 'Running tasks receive cooperative cancellation; completed work is preserved.',
      confirmLabel: 'Cancel mission',
      run: async () => {
        setBusy(true)
        const r = await missions.cancel(selectedId)
        setBusy(false)
        if (r.ok) {
          setNotice('Cancellation requested — state will reconcile from the backend.')
          void loadDetail(selectedId)
          void loadList()
        } else {
          setNotice(errText(r.kind))
        }
      },
    })
  }, [selectedId, detail, loadDetail, loadList, a])

  const doAdvance = useCallback(async () => {
    if (!selectedId) return
    setBusy(true)
    const r = await missions.advance(selectedId)
    setBusy(false)
    if (r.ok) {
      setNotice('Advance completed — mission state reconciled.')
    } else {
      // honest failure: keep last known state, surface the real error
      setNotice(`Advance failed: ${errText(r.kind)}`)
      setStale(true)
    }
    void loadDetail(selectedId, true)
    void loadList()
  }, [selectedId, loadDetail, loadList])

  const projectName = useMemo(() => {
    const m = new Map((projects ?? []).map((p: any) => [p.id, p.name]))
    return (id: string | null) => (id ? (m.get(id) ?? id.slice(0, 8)) : 'Personal')
  }, [projects])

  const capOptions = caps ?? []
  const capLabel = (ref: string) => {
    const c = capOptions.find(x => x.ref === ref)
    return c ? `${c.agent_type} — ${c.description || c.ref}` : ref
  }

  const taskDeps = (t: MissionDetail['tasks'][number]) => t.dependencies ?? []

  return (
    <div className="page research-page">
      <div className="page-header-row">
        <div>
          <div className="eyebrow">Execution</div>
          <h1 className="page-title">Missions</h1>
          <p className="page-sub">Launch and follow authorized work — real task graphs, real job state.</p>
        </div>
        <button className="btn primary" onClick={() => void openCreate()}>+ New mission</button>
      </div>
      {notice && <div className="notice">{notice}</div>}

      {showCreate && (
        <div className="workspace-form-card">
          <h3 className="panel-title-sm">Create mission</h3>
          <div className="src-register">
            <input className="input" placeholder="Title (optional)" value={form.title}
              onChange={e => setForm(f => ({ ...f, title: e.target.value }))} />
            <textarea className="input" rows={2} placeholder="Objective — what should this mission accomplish? *"
              value={form.objective} onChange={e => setForm(f => ({ ...f, objective: e.target.value }))} />
            <div className="src-filter-row">
              <select className="input" value={form.scopeType}
                onChange={e => setForm(f => ({ ...f, scopeType: e.target.value as 'personal' | 'project' }))}>
                <option value="personal">Personal</option>
                <option value="project">Project</option>
              </select>
              {form.scopeType === 'project' && (
                <select className="input" value={form.projectId}
                  onChange={e => setForm(f => ({ ...f, projectId: e.target.value }))}>
                  <option value="">Choose project…</option>
                  {(projects ?? []).map((p: any) => (
                    <option key={p.id} value={p.id}>{p.name}</option>))}
                </select>
              )}
              <select className="input" value={form.capabilityRef}
                onChange={e => setForm(f => ({ ...f, capabilityRef: e.target.value }))}>
                <option value="">Default capability…</option>
                {capOptions.filter(c => c.available).map(c => (
                  <option key={c.ref} value={c.ref}>{capLabel(c.ref)}</option>))}
              </select>
            </div>
            {capsError && <div className="notice error">{capsError}</div>}
            {caps && capOptions.every(c => !c.available) && (
              <div className="notice error">No execution capability is currently available.</div>)}
            <h4 className="panel-title-sm">Task plan</h4>
            {draftTasks.map((t, i) => (
              <div key={i} className="src-filter-row" style={{ flexWrap: 'wrap' }}>
                <input className="input" style={{ width: '9rem' }} placeholder="task-id"
                  value={t.id} onChange={e => setTask(i, { id: e.target.value })} />
                <input className="input" style={{ flex: 1, minWidth: '12rem' }}
                  placeholder="Task objective *" value={t.objective}
                  onChange={e => setTask(i, { objective: e.target.value })} />
                <select className="input" value={t.capability_ref}
                  onChange={e => setTask(i, { capability_ref: e.target.value })}>
                  <option value="">mission default</option>
                  {capOptions.filter(c => c.available).map(c => (
                    <option key={c.ref} value={c.ref}>{c.agent_type}</option>))}
                </select>
                <input className="input" style={{ width: '10rem' }} placeholder="deps: a,b"
                  value={t.dependencies}
                  onChange={e => setTask(i, { dependencies: e.target.value })} />
                {draftTasks.length > 1 && (
                  <button className="icon-btn" title="Remove task"
                    onClick={() => setDraftTasks(ts => ts.filter((_, j) => j !== i))}>×</button>)}
              </div>
            ))}
            <button className="btn" onClick={() =>
              setDraftTasks(ts => [...ts, { id: `step-${ts.length + 1}`, objective: '', capability_ref: '', dependencies: '' }])}>
              + Add task</button>
            {formError && <div className="notice error">{formError}</div>}
            <div className="src-filter-row">
              <button className="btn primary" disabled={busy} onClick={() => void submitCreate()}>
                {busy ? 'Launching…' : 'Review & launch'}</button>
              <button className="btn" onClick={() => setShowCreate(false)}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {agents && (agents.agents.length > 0 || agents.profiles.length > 0) && (
        <details className="workspace-form-card" style={{ marginBottom: '0.75rem' }}>
          <summary className="panel-title-sm" style={{ cursor: 'pointer' }}>
            Agents &amp; capabilities ({agents.agents.length} registered, {agents.profiles.length} profiles)
          </summary>
          <div style={{ marginTop: '0.5rem' }}>
            {agents.agents.map(a => (
              <div key={a.agent_id} className="muted" style={{ fontSize: '0.85rem' }}>
                {a.agent_id} — {a.profile_key} · {a.health}
              </div>
            ))}
            {agents.profiles.map(pf => (
              <div key={pf.profile_key} className="muted" style={{ fontSize: '0.8rem' }}>
                {pf.agent_type}@{pf.profile_key.split('@').pop()} — {(pf.capabilities ?? []).join(', ') || 'no capabilities'}
              </div>
            ))}
          </div>
        </details>
      )}

      <div className="sources-grid">
        <div className="sources-list-panel">
          <div className="src-filter-row">
            <select className="input" value={scopeFilter} onChange={e => setScopeFilter(e.target.value)}>
              <option value="all">All scopes</option>
              <option value="personal">Personal</option>
              <option value="project">Project</option>
            </select>
            <select className="input" value={stateFilter} onChange={e => setStateFilter(e.target.value)}>
              <option value="">All states</option>
              {['queued', 'running', 'succeeded', 'failed', 'partially_succeeded', 'cancelled', 'blocked']
                .map(s => <option key={s} value={s}>{s}</option>)}
            </select>
            <select className="input" value={projectFilter} onChange={e => setProjectFilter(e.target.value)}>
              <option value="">All projects</option>
              {(projects ?? []).map((p: any) => (
                <option key={p.id} value={p.id}>{p.name}</option>))}
            </select>
          </div>
          {listState === 'loading' && <div className="empty-inline">Loading missions…</div>}
          {listState === 'error' && <div className="notice error">{listError}</div>}
          {listState === 'ready' && items.length === 0 && (
            <div className="empty-inline">No missions yet — create one to launch authorized work.</div>)}
          <div className="src-list">
            {items.map(m => {
              const prog = missionProgress(m)
              return (
                <button key={m.mission_id}
                  className={`src-item${selectedId === m.mission_id ? ' active' : ''}`}
                  onClick={() => selectMission(m.mission_id)}>
                  <div className="src-item-title">{missionTitle(m)}</div>
                  <div className="src-meta">
                    <span className={`badge ${stateClass(m.state)}`}>{m.state}</span>
                    <span>{projectName(m.project_id)}</span>
                    {prog.total > 0 && <span>{prog.done}/{prog.total} tasks</span>}
                    <span>{fmtTime(m.updated_at ?? m.created_at)}</span>
                  </div>
                </button>
              )
            })}
          </div>
        </div>

        <div className="sources-detail-panel">
          {!selectedId && <div className="empty-panel">Select a mission to inspect its task graph and state.</div>}
          {selectedId && detailState === 'loading' && <div className="empty-inline">Loading mission…</div>}
          {selectedId && detailState === 'error' && <div className="notice error">{detailError}</div>}
          {selectedId && detail && detailState === 'ready' && (
            <div className="source-card">
              <div className="src-meta">
                <span className={`badge ${stateClass(detail.state)}`}>{detail.state}</span>
                <span>{projectName(detail.project_id)}</span>
                {detail.scope_type === 'project' && detail.project_id && (
                  <a className="link-btn" href={`/projects`}>Open project</a>)}
              </div>
              <h3>{missionTitle(detail)}</h3>
              {detail.objective && <p>{detail.objective}</p>}
              <dl className="src-meta">
                <dt>Mission</dt><dd className="mono">{detail.mission_id}</dd>
                <dt>Created</dt><dd>{fmtTime(detail.created_at)}</dd>
                <dt>Updated</dt><dd>{fmtTime(detail.updated_at)}</dd>
                {detail.created_by && <><dt>Created by</dt><dd className="mono">{detail.created_by}</dd></>}
              </dl>
              {stale && <div className="notice">Showing last known state — refresh failed.</div>}
              <div className="src-filter-row">
                <button className="btn" disabled={busy} onClick={() => void loadDetail(selectedId)}>
                  Refresh</button>
                {NONTERMINAL_MISSION_STATES.has(detail.state) && (
                  <button className="btn" disabled={busy} onClick={() => void doAdvance()}>
                    Advance now</button>)}
                {!TERMINAL.has(detail.state) && (
                  <button className="btn" disabled={busy} onClick={() => void doCancel()}>
                    Cancel mission</button>)}
              </div>
              {detail.orchestration && (
                <div className="notice">
                  Orchestration: {detail.orchestration.status}
                  {detail.orchestration.final_result?.reason
                    ? ` — ${detail.orchestration.final_result.reason}` : ''}
                </div>
              )}
              <h4 className="panel-title-sm">Tasks ({detail.tasks.length})</h4>
              <div className="workspace-record-list">
                {detail.tasks.map(t => (
                  <div key={t.task_id} className="record-card">
                    <div className="src-meta">
                      <span className={`badge ${stateClass(t.state)}`}>{t.state}</span>
                      <span className="mono">{t.task_id}</span>
                      <span className="muted">{t.kind}</span>
                    </div>
                    {taskDeps(t).length > 0 && (
                      <div className="muted">depends on: {taskDeps(t).join(', ')}</div>)}
                    {t.job_id && <div className="muted mono">job {t.job_id}</div>}
                    {t.agent_id && <div className="muted">agent {t.agent_id}</div>}
                    {t.delegation && (
                      <div className="muted">
                        delegated{typeof t.delegation.delegation_depth === 'number'
                          ? ` (depth ${t.delegation.delegation_depth})` : ''}
                        {t.delegation.parent_task_id
                          ? ` from ${t.delegation.parent_task_id}` : ''}
                      </div>)}
                    {t.handoff && (
                      <HandoffReview
                        missionId={detail.mission_id}
                        task={t}
                        onDecided={() => void loadDetail(detail.mission_id, true)}
                      />)}
                    {t.last_error && <div className="muted" style={{color:'var(--danger,#c00)'}}>{t.last_error}</div>}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

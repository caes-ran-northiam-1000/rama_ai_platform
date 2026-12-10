import { useCallback, useEffect, useState } from 'react'
import Markdown from '../chat/Markdown'
import { researchMissions, intakeSources, library, missionId,
         researchEvidence,
         type ResearchMission, type IntakeSource, type ClaimSummary,
         type ClaimLineage, type ClaimEvidenceLink } from '../../lib/intake/intake'
import type { ApiErrorKind } from '../../lib/api/result'
import { useAppActions, useAppState } from '../../lib/store/AppStore'

// FE-04.1 — first-class V5 research workspace over
// /api/v5/research/missions. Scope is explicit: the user picks
// collections; scope is sent as {collection_ids:[...]} and never
// silently widened. Mission create != run; run enqueues the durable
// Sydney job. Status always comes from backend records.

function errText(kind: ApiErrorKind | undefined): string {
  switch (kind) {
    case 'unauthorized': return 'Your session expired — sign in again.'
    case 'forbidden': return 'You do not have permission for this action.'
    case 'not_found': return 'Research missions are not available (feature off).'
    case 'network': return 'Network problem — check your connection and retry.'
    default: return 'The server could not complete the request.'
  }
}

type InspectorState =
  | { status: 'idle' }
  | { status: 'loading'; missionId: string }
  | { status: 'ready'; missionId: string; claims: ClaimSummary[] }
  | { status: 'empty'; missionId: string }
  | { status: 'unavailable'; missionId: string; message: string }

const RUNNABLE = new Set(['draft', 'planned'])

// ---- Plan 12 honest label maps (contract values only — never truth claims) ----
function relationLabel(rel?: string): string {
  switch (rel) {
    case 'supports': return 'Recorded as supporting evidence'
    case 'partially_supports': return 'Recorded as partial support'
    case 'contradicts': return 'Recorded as contradicting evidence'
    case 'qualifies': return 'Recorded as qualifying evidence'
    case 'contextualizes': return 'Recorded as contextual evidence'
    case 'insufficient': return 'Recorded as insufficient evidence'
    case 'irrelevant': return 'Recorded as irrelevant evidence'
    case 'outdated_for_scope': return 'Recorded as outdated for scope'
    case 'duplicate_dependent': return 'Recorded as duplicate/dependent'
    case 'ambiguous': return 'Recorded as ambiguous'
    default: return 'Evidence relationship recorded'
  }
}

function resolutionLabel(res?: string): string {
  switch (res) {
    case 'resolved': return 'Source resolved'
    case 'unresolved': return 'Source unavailable or not accessible'
    case 'no_resolver': return 'This evidence type cannot currently be resolved'
    case 'invalid_urn': return 'Invalid evidence reference'
    default: return 'Resolution status unavailable'
  }
}

function claimStatusLabel(status?: string): string {
  switch (status) {
    case 'asserted': return 'Claim recorded — not yet assessed'
    case 'supported': return 'Recorded as supported'
    case 'contested': return 'Recorded as contested'
    case 'refuted': return 'Recorded as refuted'
    case 'retracted': return 'Claim retracted'
    default: return status ? `Status: ${status}` : 'Status unknown'
  }
}

function formatLocator(loc?: Record<string, unknown>): string | null {
  if (!loc) return null
  const parts: string[] = []
  if (typeof loc.page === 'number') parts.push(`Page ${loc.page}`)
  if (typeof loc.section === 'string') parts.push(loc.section)
  if (typeof loc.timestamp === 'string') parts.push(loc.timestamp)
  if (typeof loc.marker === 'string') parts.push(`marker ${loc.marker}`)
  return parts.length ? parts.join(' · ') : null
}

function EvidenceLinkRow({ link, onOpen }: { link: ClaimEvidenceLink;
    onOpen?: (link: ClaimEvidenceLink) => void }) {
  const title = link.target?.display?.title ?? link.target?.id ??
    link.evidence_id ?? 'Evidence reference'
  const locator = formatLocator(link.locator)
  const openable = !!(link.target?.display?.document_id ??
    (link.target?.kind === 'document' ? link.target.id : undefined))
  return <li className="claim-evidence-row" style={{ marginBottom: 8 }}>
    <div>
      {openable ? <button className="text-button" onClick={() => onOpen?.(link)}>
        {String(title)}</button> : <strong style={{ fontSize: 13 }}>{String(title)}</strong>}{' '}
      <span className="badge">{relationLabel(link.relation)}</span>{' '}
      <span className="badge">{resolutionLabel(link.resolution)}</span>
    </div>
    <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
      {link.evidence_kind ?? 'evidence'}
      {link.target?.version != null && ` · source version ${link.target.version}`}
      {locator && ` · ${locator}`}
      {link.assessment_method
        ? ` · assessment: ${link.assessment_method}${link.assessment_version ? `/${link.assessment_version}` : ''}`
        : ' · no assessment recorded'}
    </div>
    {link.target?.display?.excerpt &&
      <blockquote className="muted" style={{ fontSize: 12, margin: '4px 0 0',
        borderLeft: '2px solid var(--border, #ccc)', paddingLeft: 8 }}>
        {link.target.display.excerpt}
      </blockquote>}
    {link.resolution && link.resolution !== 'resolved' &&
      link.resolution_detail &&
      <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
        {link.resolution_detail}
      </div>}
  </li>
}

function ClaimInspector({ state, lineage, expandedClaim, onToggle, onOpenEvidence }:
    { state: InspectorState; lineage: Record<string, ClaimLineage | 'loading' | 'error'>;
      expandedClaim: string | null; onToggle: (id: string) => void;
      onOpenEvidence?: (link: ClaimEvidenceLink) => void }) {
  if (state.status === 'idle') return null
  return <section aria-label="Claim evidence inspector"
      style={{ marginTop: 16 }}>
    <h3 className="panel-title-sm">Claims &amp; evidence</h3>
    {state.status === 'loading' &&
      <p className="muted">Loading persisted claims…</p>}
    {state.status === 'unavailable' &&
      <div className="notice" role="status">{state.message}{' '}
        <span className="muted">The report above remains available.</span></div>}
    {state.status === 'empty' &&
      <p className="muted">No claims were persisted for this mission.</p>}
    {state.status === 'ready' && <ul className="src-list">
      {state.claims.map(claim => {
        const cid = claim.claim_id
        const open = expandedClaim === cid
        const lin = lineage[cid]
        return <li key={cid}>
          <button type="button" className="src-item"
            aria-expanded={open}
            aria-controls={`claim-evidence-${cid}`}
            onClick={() => onToggle(cid)}>
            <span className="src-item-name">{claim.text ?? cid}</span>
            <span className="src-item-meta">
              {claimStatusLabel(claim.status)}
            </span>
          </button>
          {open && <div id={`claim-evidence-${cid}`}
              style={{ padding: '4px 8px 10px' }}>
            {lin === undefined || lin === 'loading' ?
              <p className="muted">Resolving evidence…</p> :
             lin === 'error' ?
              <p className="form-error">Evidence details could not be loaded.</p> :
             <ClaimEvidenceList lineage={lin} onOpen={onOpenEvidence} />}
          </div>}
        </li>
      })}
    </ul>}
  </section>
}

function ClaimEvidenceList({ lineage, onOpen }: { lineage: ClaimLineage;
    onOpen?: (link: ClaimEvidenceLink) => void }) {
  if (!lineage.links.length)
    return <p className="muted">No evidence links recorded for this claim.</p>
  return <div>
    <p className="muted" style={{ fontSize: 12 }}>
      {lineage.summary.resolved} resolved · {lineage.summary.unresolved} unresolved
      {lineage.summary.no_resolver > 0 && ` · ${lineage.summary.no_resolver} unsupported`}
      {lineage.truncated && ' · showing a bounded subset'}
    </p>
    <ul className="src-snap-list">
      {lineage.links.map(link =>
        <EvidenceLinkRow key={link.link_id ?? link.evidence_id} link={link}
          onOpen={onOpen} />)}
    </ul>
    <p className="muted" style={{ fontSize: 11 }}>
      Resolution shows what the system could verify against authorized
      sources — it is not a truth assessment.
    </p>
  </div>
}

export default function ResearchPage() {
  const app = useAppActions()
  const st = useAppState(s => ({ projects: s.projects }))
  
  const [missions, setMissions] = useState<ResearchMission[] | null>(null)
  const [listErr, setListErr] = useState<string | null>(null)
  const [selected, setSelected] = useState<ResearchMission | null>(null)
  const [jobLink, setJobLink] = useState<Record<string, unknown> | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [docPanel, setDocPanel] = useState<{ id: string; name: string;
    loading: boolean; text?: string; err?: string } | null>(null)
  const [q, setQ] = useState('')
  const [title, setTitle] = useState('')
  const [scopeCols, setScopeCols] = useState<string[]>([])
  const [purpose, setPurpose] = useState('')
  const [region, setRegion] = useState('')
  const [publishedAfter, setPublishedAfter] = useState('')
  const [publishedBefore, setPublishedBefore] = useState('')
  const [excludedDomains, setExcludedDomains] = useState('')
  const [researchMode, setResearchMode] = useState<'quick' | 'deep' | 'historical'>('quick')
  const [targetTime, setTargetTime] = useState('')
  const [includePublicSources, setIncludePublicSources] = useState(true)
  const [collections, setCollections] = useState<{ collection_id: string; name?: string }[]>([])
  const [statusFilter, setStatusFilter] = useState('')

  const load = useCallback(async () => {
    setListErr(null)
    const res = await researchMissions.list(statusFilter || undefined)
    if (res.ok) {
      const b = res.value as Record<string, unknown>
      setMissions((b.missions as ResearchMission[]) ?? [])
    } else setListErr(errText(res.kind))
  }, [statusFilter])

  useEffect(() => { void load() }, [load])
  // bounded refresh while selected mission is non-terminal
  const NONTERMINAL = new Set(['draft', 'planned', 'running', 'queued',
    'evidence_ready', 'extracting', 'synthesizing', 'verifying', 'awaiting_approval'])
  useEffect(() => {
    if (!selected || !NONTERMINAL.has(String(selected.status))) return
    const id = missionId(selected)
    const t = setInterval(() => {
      if (document.visibilityState === 'hidden') return
      void researchMissions.get(id).then(g => {
        if (g.ok) {
          const b = g.value as Record<string, unknown>
          const m = b.mission as ResearchMission
          if (m) setSelected({ ...m, mission_id: missionId(m) })
        }
      })
    }, 4000)
    return () => clearInterval(t)
  }, [selected?.mission_id, selected?.status])
  useEffect(() => {
    void intakeSources.collections().then(r => {
      if (r.ok) setCollections(r.value as { collection_id: string; name?: string }[])
    })
  }, [])

  const select = useCallback(async (m: ResearchMission) => {
    setSelected({ ...m, mission_id: missionId(m) }); setJobLink(null); setNotice(null)
    const [g, jl] = await Promise.all([researchMissions.get(missionId(m)),
      researchMissions.jobLink(missionId(m))])
    if (g.ok) {
      const b = g.value as Record<string, unknown>
      setSelected((b.mission as ResearchMission) ?? m)
    }
    if (jl.ok) setJobLink(jl.value as Record<string, unknown>)
  }, [])

  const create = async () => {
    if (!q.trim()) return
    if (!purpose.trim()) { setNotice('Add a purpose so the research scope is clear.'); return }
    if (researchMode === 'historical' && !targetTime) {
      setNotice('Choose a target date for historical research.'); return
    }
    if (publishedAfter && publishedBefore && publishedAfter > publishedBefore) {
      setNotice('The start date must be on or before the end date.'); return
    }
    if (!includePublicSources && scopeCols.length === 0) {
      setNotice('Choose at least one collection or allow public research sources.'); return
    }
    setBusy('create')
    const scope = { collection_ids: scopeCols,
      include_public_sources: includePublicSources,
      purpose: purpose.trim(), deliverable: 'evidence_report' }
    const extra: Record<string, unknown> = {
      corpus_collection_ids: scopeCols,
      sources: includePublicSources
        ? (scopeCols.length ? 'hybrid' : 'web') : 'corpus',
    }
    if (region.trim()) extra.region = region.trim()
    if (publishedAfter) extra.published_after = publishedAfter
    if (publishedBefore) extra.published_before = publishedBefore
    if (researchMode === 'historical') extra.target_time = targetTime
    const exclusions = excludedDomains.split(/[;,\s]+/).map(x => x.trim()).filter(Boolean)
    if (exclusions.length) extra.excluded_domains = exclusions
    const res = await researchMissions.create(q.trim(), title.trim() || undefined,
      scope, { mode: researchMode, extra })
    setBusy(null)
    if (!res.ok) { setNotice(errText(res.kind)); return }
    const b = res.value as Record<string, unknown>
    const m = b.mission as ResearchMission
    setQ(''); setTitle(''); setPurpose('')
    setNotice(`Mission created (${m?.status ?? 'draft'}).`)
    await load()
    if (m?.mission_id) await select(m)
  }

  const run = async (m: ResearchMission) => {
    setBusy('run'); setNotice(null)
    const res = await researchMissions.run(missionId(m))
    setBusy(null)
    if (!res.ok) { setNotice(errText(res.kind)); return }
    const b = res.value as Record<string, unknown>
    const job = b.job as Record<string, unknown> | undefined
    setNotice(`Run enqueued${job?.job_id ? ` — job ${job.job_id}` : ''}.`)
    await load()
    await select(m)
  }

  const setMissionProject = async (projectId: string | null) => {
    if (!selected) return
    const id = missionId(selected)
    setBusy('project')
    setNotice(null)
    const res = await researchMissions.setProject(id, projectId)
    setBusy(null)
    if (!res.ok) { setNotice(errText(res.kind)); return }

    const body = res.value as Record<string, unknown>
    const returnedMission = (body.mission ?? body) as ResearchMission
    if (returnedMission && (returnedMission.project_id !== undefined || returnedMission.mission_id || returnedMission.id)) {
      setSelected(previous => previous && missionId(previous) === id
        ? { ...previous, ...returnedMission, mission_id: missionId(returnedMission), project_id: returnedMission.project_id ?? projectId }
        : previous)
    } else {
      setSelected(previous => previous && missionId(previous) === id
        ? { ...previous, project_id: projectId }
        : previous)
    }

    const fresh = await researchMissions.get(id)
    if (fresh.ok) {
      const freshMission = ((fresh.value as Record<string, unknown>).mission ?? {}) as ResearchMission
      if (missionId(freshMission)) {
        setSelected({ ...freshMission, mission_id: missionId(freshMission) })
        setMissions(previous => previous?.map(m => missionId(m) === id
          ? { ...m, ...freshMission, mission_id: id }
          : m) ?? previous)
      }
    } else {
      setNotice(`Project ${projectId ? 'link saved' : 'unlink saved'}, but the mission could not be refreshed: ${errText(fresh.kind)}`)
    }
    await load()
    if (fresh.ok) setNotice(projectId ? 'Mission linked to project.' : 'Mission unlinked from project.')
  }

  const result = selected?.result as Record<string, unknown> | undefined
  const citations = (result?.citations ?? result?.sources ?? []) as Record<string, unknown>[]

  // ---- Plan 12 claim → evidence inspector (read-only, failure-isolated) ----
  const [inspector, setInspector] = useState<InspectorState>({ status: 'idle' })
  const [expandedClaim, setExpandedClaim] = useState<string | null>(null)
  const [lineage, setLineage] = useState<Record<string, ClaimLineage | 'loading' | 'error'>>({})
  const openEvidence = useCallback(async (link: ClaimEvidenceLink) => {
    const docId = link.target?.display?.document_id ??
      (link.target?.kind === 'document' ? link.target.id : undefined)
    if (!docId) return
    setDocPanel({ id: docId, name: link.target?.display?.title ?? docId, loading: true })
    const res = await library.documentPreview(docId)
    if (res.ok) {
      const body = res.value as Record<string, unknown>
      setDocPanel({ id: docId, name: link.target?.display?.title ?? docId,
        loading: false, text: String(body.text ?? body.content ?? body.excerpt ??
          JSON.stringify(body).slice(0, 4000)) })
    } else setDocPanel({ id: docId, name: link.target?.display?.title ?? docId,
      loading: false, err: 'Preview unavailable or not authorized.' })
  }, [])

  const selId = selected ? missionId(selected) : ''
  const selStatus = String(selected?.status ?? '')
  useEffect(() => {
    if (!selId || selStatus !== 'completed') {
      setInspector({ status: 'idle' })
      setExpandedClaim(null)
      setLineage({})
      return
    }
    let active = true
    setInspector({ status: 'loading', missionId: selId })
    void researchEvidence.claimsForMission(selId, 100).then(res => {
      if (!active) return
      if (!res.ok) {
        setInspector({ status: 'unavailable', missionId: selId,
          message: 'Claim information is currently unavailable.' })
        return
      }
      setInspector(res.value.length
        ? { status: 'ready', missionId: selId, claims: res.value }
        : { status: 'empty', missionId: selId })
    })
    return () => { active = false }
  }, [selId, selStatus])

  const toggleClaim = useCallback((claimId: string) => {
    setExpandedClaim(cur => {
      const next = cur === claimId ? null : claimId
      if (next && lineage[next] === undefined) {
        setLineage(prev => ({ ...prev, [next]: 'loading' }))
        void researchEvidence.claimLineage(next).then(res => {
          setLineage(prev => ({ ...prev,
            [next]: res.ok ? res.value : 'error' }))
        })
      }
      return next
    })
  }, [lineage])

  return <div className="page research-page">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Durable research</span>
        <h1 className="page-title">Research</h1>
        <p className="page-sub">Ask a question against explicitly selected collections.
          Missions run on the durable job runtime; status always comes from the backend.</p>
      </div>
      <button className="btn" onClick={() => void load()}>Refresh</button>
    </header>

    {listErr && <div className="notice error" role="alert">{listErr}{' '}
      <button className="text-button" onClick={() => void load()}>Retry</button></div>}
    {notice && <div className="notice" role="status">{notice}</div>}

    <section className="sources-grid">
      <div className="sources-list-panel">
        <h2 className="panel-title-sm">New mission</h2>
        <div className="src-register">
          <input className="input" placeholder="Research question…"
            value={q} onChange={e => setQ(e.target.value)} aria-label="Research question" />
          <textarea className="input" placeholder="Purpose: what decision or understanding should this research support?"
            value={purpose} onChange={e => setPurpose(e.target.value)} aria-label="Research purpose" />
          <input className="input" placeholder="Title (optional)"
            value={title} onChange={e => setTitle(e.target.value)} aria-label="Mission title" />
          <label className="muted" style={{ fontSize: 12 }}>Research depth
            <select className="input" value={researchMode}
              onChange={e => setResearchMode(e.target.value as 'quick' | 'deep' | 'historical')}
              aria-label="Research depth">
              <option value="quick">Quick</option><option value="deep">Deep</option>
              <option value="historical">Historical (target date)</option>
            </select>
          </label>
          {researchMode === 'historical' && <label className="muted" style={{ fontSize: 12 }}>
            Historical target date
            <input className="input" type="date" value={targetTime}
              onChange={e => setTargetTime(e.target.value)} aria-label="Historical target date" />
          </label>}
          <input className="input" placeholder="Geography or region (optional)"
            value={region} onChange={e => setRegion(e.target.value)} aria-label="Research geography" />
          <div className="src-actions">
            <label className="muted" style={{ fontSize: 12 }}>Published after
              <input className="input" type="date" value={publishedAfter}
                onChange={e => setPublishedAfter(e.target.value)} aria-label="Published after" />
            </label>
            <label className="muted" style={{ fontSize: 12 }}>Published before
              <input className="input" type="date" value={publishedBefore}
                onChange={e => setPublishedBefore(e.target.value)} aria-label="Published before" />
            </label>
          </div>
          <input className="input" placeholder="Excluded domains (comma separated)"
            value={excludedDomains} onChange={e => setExcludedDomains(e.target.value)}
            aria-label="Excluded domains" />
          <label style={{ fontSize: 13 }}><input type="checkbox" checked={includePublicSources}
            onChange={e => setIncludePublicSources(e.target.checked)} /> Include public research sources</label>
          <div className="src-vis-row" style={{ flexDirection: 'column', alignItems: 'flex-start' }}>
            <span className="muted" style={{ fontSize: 12 }}>Scope — collections included in retrieval:</span>
            {collections.map(c => <label key={c.collection_id} style={{ fontSize: 13 }}>
              <input type="checkbox" checked={scopeCols.includes(c.collection_id)}
                onChange={e => setScopeCols(prev => e.target.checked
                  ? [...prev, c.collection_id] : prev.filter(x => x !== c.collection_id))} />
              {' '}{c.name ?? c.collection_id}
            </label>)}
            {collections.length === 0 && <span className="muted" style={{ fontSize: 12 }}>No collections yet — create one in Sources → Library.</span>}
            {scopeCols.length === 0 && <span className="muted" style={{ fontSize: 12 }}>No collections selected. Only public sources are included when enabled.</span>}
          </div>
          <button className="btn primary" onClick={() => void create()} disabled={busy === 'create' || !q.trim()}>
            {busy === 'create' ? 'Creating…' : 'Create mission'}</button>
        </div>

        <div className="src-filter-row">
          <select className="input" value={statusFilter} aria-label="Filter by status"
            onChange={e => setStatusFilter(e.target.value)}>
            <option value="">All statuses</option>
            {['draft','planned','running','completed','failed','cancelled'].map(s =>
              <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
        {missions === null && !listErr && <p className="muted">Loading missions…</p>}
        {missions !== null && missions.length === 0 &&
          <div className="empty-inline"><strong>No missions yet.</strong>
            <span>Create one above — or <a href="/sources">add sources to your library</a> first.</span></div>}
        <ul className="src-list">
          {(missions ?? []).map(m => <li key={missionId(m)}>
            <button type="button"
              className={`src-item ${missionId(selected ?? {}) === missionId(m) ? 'active' : ''}`}
              onClick={() => void select(m)}>
              <span className="src-item-name">{m.title || m.question || m.mission_id}</span>
              <span className="src-item-meta">{m.status ?? 'unknown'}</span>
            </button>
          </li>)}
        </ul>
      </div>

      <div className="sources-detail-panel">
        {!selected && <div className="empty-inline"><strong>Select a mission.</strong>
          <span>Scope, execution state, citations and report appear here.</span></div>}
        {selected && <>
          <div className="src-detail-head">
            <h2 className="panel-title-sm">{selected.title || selected.mission_id}</h2>
            <span className="badge">{selected.status ?? 'unknown'}</span>
          </div>
          <dl className="src-meta">
            <dt>Question</dt><dd>{selected.question}</dd>
            <dt>Mission</dt><dd className="mono">{missionId(selected)}</dd>
            <dt>Project</dt><dd>{selected.project_id
              ? (st.projects.find(project => project.id === selected.project_id)?.name ?? String(selected.project_id))
              : 'Not linked'}</dd>
            {selected.scope && <><dt>Scope</dt><dd className="mono">{JSON.stringify(selected.scope)}</dd></>}
            {selected.error && <><dt>Error</dt><dd className="form-error">{selected.error}</dd></>}
            {selected.created_at && <><dt>Created</dt><dd>{new Date(selected.created_at).toLocaleString()}</dd></>}
          </dl>
          <label className="src-register">Link to project
            <select className="input" value={String(selected.project_id ?? '')}
              disabled={busy === 'project' || (st.projects.length === 0 && !selected.project_id)}
              onChange={event => void setMissionProject(event.target.value || null)}
              aria-label="Link mission to project">
              <option value="">Not linked</option>
              {Boolean(selected.project_id) && !st.projects.some(project => project.id === selected.project_id) &&
                <option value={String(selected.project_id)}>Unavailable project ({String(selected.project_id)})</option>}
              {st.projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select>
            {busy === 'project' && <span className="muted">Saving project link…</span>}
          </label>
          {jobLink && <p className="muted">Job link: {JSON.stringify(jobLink).slice(0, 300)}</p>}
          {RUNNABLE.has(String(selected.status)) &&
            <button className="btn primary" disabled={busy === 'run'}
              onClick={() => void run(selected)}>
              {busy === 'run' ? 'Enqueueing…' : 'Run mission'}</button>}
          {!RUNNABLE.has(String(selected.status)) && selected.status !== 'completed' &&
            <p className="muted">Status {selected.status} — only draft/planned missions can run.</p>}

          {result && <>
            <h3 className="panel-title-sm">Report</h3>
            {(() => {
              const md = result.markdown ?? result.report ?? result.answer
              return typeof md === 'string' && md.trim()
                ? <div className="msg markdown"><Markdown source={md} lookup={{ open: () => {}, find: () => undefined }} /></div>
                : <div className="src-transient">
                    <pre className="src-transient-body">{JSON.stringify(result, null, 2).slice(0, 6000)}</pre>
                  </div>
            })()}
            {citations.length > 0 && <>
              <h3 className="panel-title-sm">Citations ({citations.length})</h3>
              <ul className="src-snap-list">
                {citations.map((c, i) => {
                  const docId = String(c.document_id ?? '')
                  return <li key={i}>
                    {docId
                      ? <button className="text-button" onClick={async () => {
                          setDocPanel({ id: docId,
                            name: String(c.title ?? c.document_name ?? docId),
                            loading: true })
                          const res = await library.documentPreview(docId)
                          if (res.ok) {
                            const b = res.value as Record<string, unknown>
                            setDocPanel({ id: docId,
                              name: String(c.title ?? c.document_name ?? docId),
                              loading: false,
                              text: String(b.text ?? b.content ?? b.excerpt ??
                                JSON.stringify(b).slice(0, 4000)) })
                          } else setDocPanel({ id: docId,
                            name: String(c.title ?? c.document_name ?? docId),
                            loading: false,
                            err: 'Preview unavailable or not authorized.' })
                        }}>{String(c.title ?? c.document_name ?? c.cite_id ?? `ref ${i + 1}`)}</button>
                      : <span>{String(c.title ?? c.document_name ?? c.cite_id ?? `ref ${i + 1}`)}</span>}
                    <span className="muted">{String(c.quote ?? c.text ?? '').slice(0, 120)}</span>
                  </li>
                })}
              </ul>
            </>}
          </>}
          {(() => {
            // WP-17 advisory verification block (v5.evidence_verification).
            const verification = result?.verification as
              Record<string, unknown> | undefined
            if (!verification) return null
            if (verification.status === 'disabled')
              return <p className="muted" style={{ fontSize: 12 }}>
                Advisory answer verification is disabled for this deployment.</p>
            if (verification.status !== 'completed') return null
            const u = (verification.uncertainty ?? {}) as Record<string, unknown>
            const num = (k: string) => typeof u[k] === 'number' ? u[k] : 0
            return <div className="notice" role="status" style={{ fontSize: 12 }}>
              Advisory verification — uncertainty:{' '}
              <strong>{String(u.level ?? 'unknown')}</strong>
              {' '}· contested {num('contested_claims')}
              {' '}· unsupported {num('unsupported_claims')}
              {' '}· uncited {num('uncited_claims')}
              {' '}· invented citations {num('invented_citations')}
              <div className="muted">
                Rule-based annotations over the retrieved evidence — they
                never alter the answer text.</div>
            </div>
          })()}
          {docPanel && <div className="src-transient" role="dialog"
              aria-label={`Document preview: ${docPanel.name}`}>
            <strong>{docPanel.name} <span className="muted mono">{docPanel.id.slice(0, 12)}</span></strong>
            {docPanel.loading && <p className="muted">Loading preview…</p>}
            {docPanel.err && <p className="form-error">{docPanel.err}</p>}
            {docPanel.text !== undefined &&
              <pre className="src-transient-body">{docPanel.text.slice(0, 4000)}</pre>}
            <button className="btn" onClick={() => setDocPanel(null)}>Close</button>
          </div>}
          {selected.status === 'completed' && !result &&
            <p className="muted">Mission completed — no result payload returned.</p>}
          <ClaimInspector state={inspector} lineage={lineage}
            expandedClaim={expandedClaim} onToggle={toggleClaim}
            onOpenEvidence={openEvidence} />
        </>}
      </div>
    </section>
  </div>
}

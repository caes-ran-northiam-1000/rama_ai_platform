import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Markdown from '../chat/Markdown'
import { researchMissions, intakeSources, library, missionId,
         researchEvidence,
         type ResearchMission, type ClaimSummary,
         type ClaimLineage, type ClaimEvidenceLink } from '../../lib/intake/intake'
import type { ApiErrorKind } from '../../lib/api/result'
import { useAppState } from '../../lib/store/AppStore'
import { copyText } from '../../lib/chat/clipboard'
import TextDiff from '../chat/renderers/TextDiff'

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
const TERMINAL = new Set(['completed', 'failed', 'cancelled'])
const RESEARCH_STATUSES = [
  'draft', 'planned', 'running', 'evidence_ready', 'completed', 'failed', 'cancelled',
]
const PAGE_SIZE = 10

type ResearchForm = {
  q: string; title: string; purpose: string; scopeCols: string[]
  includePublicSources: boolean; researchMode: 'quick' | 'deep' | 'historical'
  targetTime: string; region: string; publishedAfter: string
  publishedBefore: string; excludedDomains: string
}
type SavedPlan = { id: string; name: string; savedAt: string; form: ResearchForm }
type ResearchStep = { step: string; status: string; started_at?: string | number | null
  finished_at?: string | number | null; elapsed_ms?: number | null; error?: string | null }
type ResearchApproval = { id: string; action_type?: string; status?: string
  purpose?: string; consequence?: string; approver_id?: string | null
  requested_by?: string; decided_by?: string | null; decision_note?: string | null
  created_at?: string; decided_at?: string | null }

const userPlansKey = (userId?: string) =>
  userId ? `rama.v1.user.${userId}.research-plans` : null

function isSavedPlan(value: unknown): value is SavedPlan {
  if (!value || typeof value !== 'object') return false
  const plan = value as Record<string, unknown>
  const form = plan.form
  if (!form || typeof form !== 'object') return false
  const fields = form as Record<string, unknown>
  return typeof plan.id === 'string' && typeof plan.name === 'string' &&
    typeof plan.savedAt === 'string' && typeof fields.q === 'string' &&
    typeof fields.title === 'string' && typeof fields.purpose === 'string' &&
    Array.isArray(fields.scopeCols) && fields.scopeCols.every(item => typeof item === 'string') &&
    typeof fields.includePublicSources === 'boolean' &&
    ['quick', 'deep', 'historical'].includes(String(fields.researchMode)) &&
    typeof fields.targetTime === 'string' && typeof fields.region === 'string' &&
    typeof fields.publishedAfter === 'string' && typeof fields.publishedBefore === 'string' &&
    typeof fields.excludedDomains === 'string'
}

function readSavedPlans(key: string | null): { plans: SavedPlan[]; error: string } {
  if (!key) return { plans: [], error: '' }
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return { plans: [], error: '' }
    const value: unknown = JSON.parse(raw)
    if (!Array.isArray(value) || !value.every(isSavedPlan))
      return { plans: [], error: 'Saved research plans are malformed.' }
    return { plans: value, error: '' }
  } catch {
    return { plans: [], error: 'Saved research plans could not be read from this browser.' }
  }
}

function downloadText(filename: string, text: string, mime: string) {
  const url = URL.createObjectURL(new Blob([text], { type: mime }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

function reportText(result: Record<string, unknown> | undefined): string {
  if (!result) return ''
  const value = result.markdown ?? result.report ?? result.answer
  if (typeof value === 'string') return value
  return JSON.stringify(result, null, 2)
}

const safeFilename = (value: string) =>
  (value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'research')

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

function ClaimInspector({ state, lineage, expandedClaim, onToggle, onRetryLineage, onOpenEvidence }:
    { state: InspectorState; lineage: Record<string, ClaimLineage | 'loading' | 'error'>;
      expandedClaim: string | null; onToggle: (id: string) => void;
      onRetryLineage: (id: string) => void;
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
              <p className="form-error">Evidence details could not be loaded.{' '}
                <button className="text-button" onClick={() => onRetryLineage(cid)}>Retry</button>
              </p> :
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
  const st = useAppState(s => ({ projects: s.projects, user: s.user }))
  
  const [missions, setMissions] = useState<ResearchMission[] | null>(null)
  const [listErr, setListErr] = useState<string | null>(null)
  const [listLoading, setListLoading] = useState(false)
  const [selected, setSelected] = useState<ResearchMission | null>(null)
  const selectionRequest = useRef(0)
  const [jobLink, setJobLink] = useState<Record<string, unknown> | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [pollState, setPollState] = useState<{ lastUpdated: number | null;
    error: string; retryMs: number }>({ lastUpdated: null, error: '', retryMs: 4000 })
  const [docPanel, setDocPanel] = useState<{ id: string; name: string;
    loading: boolean; loadingMore?: boolean; text?: string; err?: string;
    hasMore?: boolean; nextOffset?: number } | null>(null)
  const docTrigger = useRef<HTMLElement | null>(null)
  const docClose = useRef<HTMLButtonElement>(null)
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
  const [collectionCounts, setCollectionCounts] = useState<Record<string, number>>({})
  const [collectionsLoading, setCollectionsLoading] = useState(true)
  const [collectionsErr, setCollectionsErr] = useState('')
  const [countsErr, setCountsErr] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [missionSearch, setMissionSearch] = useState('')
  const [missionSort, setMissionSort] = useState<'newest' | 'oldest' | 'title'>('newest')
  const [missionPage, setMissionPage] = useState(0)
  const [compareIds, setCompareIds] = useState<string[]>([])
  const [compareData, setCompareData] = useState<[ResearchMission, ResearchMission] | null>(null)
  const [compareClaims, setCompareClaims] = useState<Record<string, {
    status: 'ready' | 'unavailable'; claims: ClaimSummary[]
  }>>({})
  const [compareErr, setCompareErr] = useState('')
  const [compareBusy, setCompareBusy] = useState(false)
  const [templates, setTemplates] = useState<SavedPlan[]>([])
  const [templateError, setTemplateError] = useState('')
  const [templateName, setTemplateName] = useState('')
  const [templatePicker, setTemplatePicker] = useState('')
  const templateKey = userPlansKey(st.user?.user_id)
  const [approvals, setApprovals] = useState<ResearchApproval[]>([])
  const [approvalsErr, setApprovalsErr] = useState('')
  const [reviewerId, setReviewerId] = useState('')
  const [reviewPurpose, setReviewPurpose] = useState('')
  const [decisionNote, setDecisionNote] = useState('')

  const load = useCallback(async () => {
    setListLoading(true)
    setListErr(null)
    try {
      const res = await researchMissions.list(undefined, 500)
      if (res.ok) {
        const b = res.value as Record<string, unknown>
        setMissions((b.missions as ResearchMission[]) ?? [])
      } else setListErr(errText(res.kind))
    } catch (e) {
      setListErr(e instanceof Error ? e.message : 'Research missions could not be loaded.')
    } finally { setListLoading(false) }
  }, [])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    const saved = readSavedPlans(templateKey)
    setTemplates(saved.plans)
    setTemplateError(saved.error)
  }, [templateKey])

  const loadCollections = useCallback(async () => {
    setCollectionsLoading(true)
    setCollectionsErr('')
    setCountsErr('')
    const [collectionsResult, documentsResult] = await Promise.allSettled([
      intakeSources.collections(), library.allDocuments(),
    ])
    const cr = collectionsResult.status === 'fulfilled' ? collectionsResult.value : null
    const dr = documentsResult.status === 'fulfilled' ? documentsResult.value : null
    if (cr?.ok) {
      setCollections(cr.value as { collection_id: string; name?: string }[])
      setCollectionsErr('')
    } else {
      const reason = collectionsResult.status === 'rejected' ? collectionsResult.reason : cr?.message
      setCollectionsErr(reason instanceof Error ? reason.message : String(reason ?? 'Collections unavailable.'))
    }
    if (dr?.ok) {
      const counts: Record<string, number> = {}
      for (const doc of dr.value as unknown as { collection_id?: string }[])
        if (doc.collection_id) counts[doc.collection_id] = (counts[doc.collection_id] ?? 0) + 1
      setCollectionCounts(counts)
    } else {
      const reason = documentsResult.status === 'rejected' ? documentsResult.reason : dr?.message
      setCountsErr(reason instanceof Error ? reason.message : String(reason ?? 'Document counts unavailable.'))
    }
    setCollectionsLoading(false)
  }, [])
  useEffect(() => { void loadCollections() }, [loadCollections])

  // Poll the selected mission and keep the list row in sync. Back off on errors,
  // but resume the normal cadence after the first successful read.
  const pollingMissionId = selected ? missionId(selected) : ''
  const pollingStatus = String(selected?.status ?? '')
  useEffect(() => {
    if (!pollingMissionId || TERMINAL.has(pollingStatus)) return
    const id = pollingMissionId
    let active = true
    let timer: ReturnType<typeof setTimeout>
    let delay = 4000
    const poll = async () => {
      if (!active) return
      if (document.visibilityState === 'hidden') {
        timer = setTimeout(poll, delay)
        return
      }
      try {
        const response = await researchMissions.get(id)
        if (!active) return
        if (!response.ok) {
          setPollState(previous => ({ ...previous, error: errText(response.kind),
            retryMs: Math.min(30000, delay * 2) }))
          delay = Math.min(30000, delay * 2)
        } else {
          const body = response.value as Record<string, unknown>
          const fresh = body.mission as ResearchMission
          if (fresh) {
            const normalized = { ...fresh, mission_id: missionId(fresh) }
            setSelected(normalized)
            setMissions(previous => previous?.map(item =>
              missionId(item) === id ? { ...item, ...normalized } : item) ?? previous)
            setJobLink((fresh.job_link as Record<string, unknown> | undefined) ?? null)
          }
          setPollState({ lastUpdated: Date.now(), error: '', retryMs: 4000 })
          delay = 4000
        }
      } catch (e) {
        if (!active) return
        setPollState(previous => ({ ...previous,
          error: e instanceof Error ? e.message : 'Mission status could not be refreshed.',
          retryMs: Math.min(30000, delay * 2) }))
        delay = Math.min(30000, delay * 2)
      }
      if (active) timer = setTimeout(poll, delay)
    }
    timer = setTimeout(poll, delay)
    return () => { active = false; clearTimeout(timer) }
  }, [pollingMissionId, pollingStatus])

  const select = useCallback(async (m: ResearchMission) => {
    const requestId = ++selectionRequest.current
    setSelected({ ...m, mission_id: missionId(m) })
    setJobLink(null)
    setPollState({ lastUpdated: null, error: '', retryMs: 4000 })
    setApprovals([])
    setApprovalsErr('')
    setNotice(null)
    const g = await researchMissions.get(missionId(m))
    if (requestId !== selectionRequest.current) return
    if (g.ok) {
      const b = g.value as Record<string, unknown>
      const fresh = (b.mission as ResearchMission) ?? m
      setSelected({ ...fresh, mission_id: missionId(fresh) })
      setJobLink((fresh.job_link as Record<string, unknown> | undefined) ?? null)
      setMissions(previous => previous?.map(item =>
        missionId(item) === missionId(m) ? { ...item, ...fresh } : item) ?? previous)
      setPollState({ lastUpdated: Date.now(), error: '', retryMs: 4000 })
    } else {
      setPollState({ lastUpdated: null, error: errText(g.kind), retryMs: 4000 })
    }
    const approvalResponse = await researchMissions.approvals(missionId(m))
    if (requestId !== selectionRequest.current) return
    if (approvalResponse.ok) {
      const body = approvalResponse.value as Record<string, unknown>
      setApprovals((body.approvals as ResearchApproval[]) ?? [])
      setApprovalsErr('')
    } else setApprovalsErr(errText(approvalResponse.kind))
  }, [])

  const form: ResearchForm = {
    q, title, purpose, scopeCols, includePublicSources, researchMode,
    targetTime, region, publishedAfter, publishedBefore, excludedDomains,
  }
  const applyForm = (value: ResearchForm) => {
    setQ(value.q); setTitle(value.title); setPurpose(value.purpose)
    setScopeCols(value.scopeCols); setIncludePublicSources(value.includePublicSources)
    setResearchMode(value.researchMode); setTargetTime(value.targetTime)
    setRegion(value.region); setPublishedAfter(value.publishedAfter)
    setPublishedBefore(value.publishedBefore); setExcludedDomains(value.excludedDomains)
  }

  const statusCounts = useMemo(() => (missions ?? []).reduce<Record<string, number>>((acc, m) => {
    const status = String(m.status ?? 'unknown')
    acc[status] = (acc[status] ?? 0) + 1
    return acc
  }, {}), [missions])
  const filteredMissions = useMemo(() => {
    const search = missionSearch.trim().toLocaleLowerCase()
    return [...(missions ?? [])]
      .filter(m => !statusFilter || String(m.status ?? 'unknown') === statusFilter)
      .filter(m => !search || `${m.title ?? ''} ${m.question ?? ''} ${missionId(m)}`.toLocaleLowerCase().includes(search))
      .sort((a, b) => missionSort === 'title'
        ? String(a.title ?? a.question ?? '').localeCompare(String(b.title ?? b.question ?? ''))
        : missionSort === 'oldest'
          ? Number(new Date(a.created_at ?? 0)) - Number(new Date(b.created_at ?? 0))
          : Number(new Date(b.created_at ?? 0)) - Number(new Date(a.created_at ?? 0)))
  }, [missions, missionSearch, missionSort, statusFilter])
  const pageCount = Math.max(1, Math.ceil(filteredMissions.length / PAGE_SIZE))
  const currentPage = Math.min(missionPage, pageCount - 1)
  const pageMissions = filteredMissions.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE)

  const toggleCompare = (id: string) => {
    setCompareData(null)
    setCompareErr('')
    setCompareIds(current => current.includes(id)
      ? current.filter(value => value !== id)
      : current.length < 2 ? [...current, id] : [current[1], id])
  }
  const compareSelected = async () => {
    if (compareIds.length !== 2) return
    setCompareBusy(true); setCompareErr('')
    try {
      const values = await Promise.all(compareIds.map(id => researchMissions.get(id)))
      const missing = values.find(value => !value.ok)
      if (missing && !missing.ok) { setCompareErr(errText(missing.kind)); return }
      const missions = values.map(value => {
        if (!value.ok) throw new Error('Comparison mission could not be loaded.')
        const body = value.value as Record<string, unknown>
        return body.mission as ResearchMission
      }) as [ResearchMission, ResearchMission]
      const claimEntries = await Promise.all(missions.map(async mission => {
        const id = missionId(mission)
        try {
          const response = await researchEvidence.claimsForMission(id, 100)
          return [id, response.ok
            ? { status: 'ready' as const, claims: response.value }
            : { status: 'unavailable' as const, claims: [] }] as const
        } catch {
          return [id, { status: 'unavailable' as const, claims: [] }] as const
        }
      }))
      setCompareClaims(Object.fromEntries(claimEntries))
      setCompareData(missions)
    } catch (e) { setCompareErr(e instanceof Error ? e.message : 'Missions could not be compared.') }
    finally { setCompareBusy(false) }
  }

  const saveTemplates = (next: SavedPlan[]) => {
    if (!templateKey) { setTemplateError('Sign in to save private research plans.'); return }
    try {
      localStorage.setItem(templateKey, JSON.stringify(next))
      setTemplates(next); setTemplateError('')
    } catch (e) {
      setTemplateError(e instanceof Error ? e.message : 'Research plan could not be saved in this browser.')
    }
  }
  const saveCurrentPlan = () => {
    const name = templateName.trim()
    if (!name) { setTemplateError('Enter a name before saving this research plan.'); return }
    saveTemplates([...templates, { id: crypto.randomUUID(), name, savedAt: new Date().toISOString(), form }])
    setTemplateName('')
  }
  const loadPlan = (id: string) => {
    const plan = templates.find(item => item.id === id)
    if (plan) { applyForm(plan.form); setNotice(`Loaded research plan “${plan.name}”.`) }
  }
  const deletePlan = (id: string) => saveTemplates(templates.filter(item => item.id !== id))

  const prepareClone = (m: ResearchMission) => {
    const scope = (m.scope ?? {}) as Record<string, unknown>
    const evidence = (m.evidence_requirements ?? {}) as Record<string, unknown>
    const extra = (evidence.extra ?? {}) as Record<string, unknown>
    const rawMode = String(evidence.mode ?? 'quick')
    applyForm({
      q: String(m.question ?? ''),
      title: `${String(m.title ?? 'Research mission')} (copy)`.slice(0, 300),
      purpose: String(scope.purpose ?? ''),
      scopeCols: Array.isArray(scope.collection_ids) ? scope.collection_ids.map(String) : [],
      includePublicSources: scope.include_public_sources !== false,
      researchMode: rawMode === 'deep' || rawMode === 'historical' ? rawMode : 'quick',
      targetTime: String(extra.target_time ?? ''),
      region: String(extra.region ?? ''),
      publishedAfter: String(extra.published_after ?? ''),
      publishedBefore: String(extra.published_before ?? ''),
      excludedDomains: Array.isArray(extra.excluded_domains) ? extra.excluded_domains.map(String).join(', ') : '',
    })
    setNotice('Mission settings copied into the form. Review the scope, then create a new draft.')
    document.getElementById('research-form')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const cancelSelected = async () => {
    if (!selected || TERMINAL.has(String(selected.status))) return
    if (!window.confirm('Cancel this research mission? The durable job will be asked to stop.')) return
    const requestId = selectionRequest.current
    setBusy('cancel')
    try {
      const response = await researchMissions.cancel(missionId(selected), 'Cancelled from the Research workspace.')
      if (requestId !== selectionRequest.current) return
      if (!response.ok) { setNotice(errText(response.kind)); return }
      const body = response.value as Record<string, unknown>
      const fresh = body.mission as ResearchMission
      if (fresh) {
        const normalized = { ...fresh, mission_id: missionId(fresh) }
        setSelected(normalized)
        setMissions(previous => previous?.map(item =>
          missionId(item) === missionId(fresh) ? { ...item, ...normalized } : item) ?? previous)
        setJobLink((fresh.job_link as Record<string, unknown> | undefined) ?? null)
      }
      setNotice('Cancellation requested. The backend remains authoritative for the final job state.')
    } catch (e) {
      if (requestId === selectionRequest.current)
        setNotice(e instanceof Error ? e.message : 'Cancellation could not be requested.')
    }
    finally { setBusy(null) }
  }

  const validation = {
    question: !q.trim() ? 'A research question is required.'
      : q.length > 8000 ? 'Question must be 8,000 characters or fewer.' : '',
    title: title.length > 300 ? 'Title must be 300 characters or fewer.' : '',
    purpose: !purpose.trim() ? 'Describe the decision or understanding this research should support.' : '',
    scope: !includePublicSources && scopeCols.length === 0
      ? 'Select at least one collection or include public research sources.' : '',
    historical: researchMode === 'historical' && !targetTime
      ? 'Choose a historical target date.' : '',
    dateRange: publishedAfter && publishedBefore && publishedAfter > publishedBefore
      ? 'Published after must be on or before Published before.' : '',
  }
  const validationErrors = Object.values(validation).filter(Boolean)
  const canCreate = validationErrors.length === 0 &&
    (!scopeCols.length || (!collectionsLoading && !collectionsErr)) && busy !== 'create'
  const selectedCollections = scopeCols.map(id =>
    collections.find(collection => collection.collection_id === id)?.name ?? id)
  const excludedDomainList = excludedDomains.split(/[;,\s]+/).map(x => x.trim()).filter(Boolean)

  const create = async () => {
    if (!canCreate) return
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
    if (excludedDomainList.length) extra.excluded_domains = excludedDomainList
    try {
      const res = await researchMissions.create(q.trim(), title.trim() || undefined,
        scope, { mode: researchMode, extra })
      if (!res.ok) { setNotice(errText(res.kind)); return }
      const b = res.value as Record<string, unknown>
      const m = b.mission as ResearchMission
      setQ(''); setTitle(''); setPurpose('')
      await load()
      if (m?.mission_id || m?.id) await select(m)
      setNotice(`Mission created (${m?.status ?? 'draft'}).`)
    } catch (e) {
      setNotice(e instanceof Error ? e.message : 'The research mission could not be created.')
    } finally { setBusy(null) }
  }

  const run = async (m: ResearchMission) => {
    const requestId = selectionRequest.current
    setBusy('run'); setNotice(null)
    try {
      const res = await researchMissions.run(missionId(m))
      if (!res.ok) { setNotice(errText(res.kind)); return }
      const b = res.value as Record<string, unknown>
      const job = b.job as Record<string, unknown> | undefined
      await load()
      if (requestId === selectionRequest.current) await select(m)
      setNotice(`Run enqueued${job?.job_id ? ` — job ${job.job_id}` : ''}.`)
    } catch (e) { setNotice(e instanceof Error ? e.message : 'The research run could not be enqueued.') }
    finally { setBusy(null) }
  }

  const refreshSelected = async () => {
    if (!selected) return
    const id = missionId(selected)
    const requestId = selectionRequest.current
    setBusy('refresh')
    try {
      const response = await researchMissions.get(id)
      if (requestId !== selectionRequest.current) return
      if (!response.ok) { setPollState(prev => ({ ...prev, error: errText(response.kind) })); return }
      const body = response.value as Record<string, unknown>
      const fresh = body.mission as ResearchMission
      const normalized = { ...fresh, mission_id: missionId(fresh) }
      setSelected(previous => previous && missionId(previous) === id ? normalized : previous)
      setMissions(previous => previous?.map(item =>
        missionId(item) === missionId(fresh) ? { ...item, ...fresh } : item) ?? previous)
      setJobLink((fresh.job_link as Record<string, unknown> | undefined) ?? null)
      setPollState({ lastUpdated: Date.now(), error: '', retryMs: 4000 })
      await loadApprovals(missionId(fresh))
    } catch (e) {
      if (requestId === selectionRequest.current)
        setPollState(prev => ({ ...prev, error: e instanceof Error ? e.message : 'Refresh failed.' }))
    } finally { setBusy(null) }
  }

  const loadApprovals = async (id: string) => {
    const requestId = selectionRequest.current
    try {
      const response = await researchMissions.approvals(id)
      if (requestId !== selectionRequest.current) return
      if (!response.ok) { setApprovalsErr(errText(response.kind)); return }
      const body = response.value as Record<string, unknown>
      setApprovals((body.approvals as ResearchApproval[]) ?? [])
      setApprovalsErr('')
    } catch (e) {
      if (requestId !== selectionRequest.current) return
      setApprovalsErr(e instanceof Error ? e.message : 'Review requests could not be loaded.')
    }
  }

  const requestReview = async () => {
    if (!selected || String(selected.status) !== 'evidence_ready') return
    const requestId = selectionRequest.current
    setBusy('review')
    try {
      const response = await researchMissions.requestApproval(missionId(selected), {
        action: 'publish',
        purpose: reviewPurpose.trim() || `Review research report: ${selected.title || selected.question || missionId(selected)}`,
        consequence: 'Approval authorizes publishing this research report.',
        ...(reviewerId.trim() ? { approver_id: reviewerId.trim() } : {}),
      })
      if (requestId !== selectionRequest.current) return
      if (!response.ok) { setNotice(errText(response.kind)); return }
      setNotice('Report review requested.')
      setReviewPurpose('')
      await loadApprovals(missionId(selected))
    } catch (e) {
      if (requestId === selectionRequest.current)
        setNotice(e instanceof Error ? e.message : 'Could not request report review.')
    }
    finally { setBusy(null) }
  }

  const decideReview = async (approval: ResearchApproval, decision: 'approve' | 'deny') => {
    const requestId = selectionRequest.current
    setBusy(`approval:${approval.id}`)
    try {
      const response = await researchMissions.decideApproval(
        approval.id, decision, decisionNote.trim() || undefined)
      if (requestId !== selectionRequest.current) return
      if (!response.ok) { setNotice(errText(response.kind)); return }
      setDecisionNote('')
      setNotice(decision === 'approve' ? 'Review approved.' : 'Review denied.')
      if (selected) await loadApprovals(missionId(selected))
    } catch (e) {
      if (requestId === selectionRequest.current)
        setNotice(e instanceof Error ? e.message : 'The review decision could not be saved.')
    }
    finally { setBusy(null) }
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
  const report = reportText(result)
  const selectedSteps = Array.isArray(selected?.steps) ? selected.steps as ResearchStep[] : []
  const activeStep = selectedSteps.find(step => step.status === 'running') ??
    [...selectedSteps].reverse().find(step => step.status === 'completed')
  const jobStatus = String(jobLink?.mission_job_status ?? jobLink?.run_status ?? 'not enqueued')
  const exportBundle = async (format: 'json' | 'markdown') => {
    if (!selected) return
    const filename = safeFilename(String(selected.title ?? selected.question ?? missionId(selected)))
    setBusy('export')
    try {
      const claimsResponse = await researchEvidence.claimsForMission(missionId(selected), 100)
      const claims = claimsResponse.ok ? claimsResponse.value : []
      const evidenceLineage: Record<string, { status: 'resolved' | 'unavailable'; detail?: ClaimLineage }> = {}
      for (let start = 0; start < claims.length; start += 8) {
        await Promise.all(claims.slice(start, start + 8).map(async claim => {
          try {
            const response = await researchEvidence.claimLineage(claim.claim_id)
            evidenceLineage[claim.claim_id] = response.ok
              ? { status: 'resolved', detail: response.value }
              : { status: 'unavailable' }
          } catch { evidenceLineage[claim.claim_id] = { status: 'unavailable' } }
        }))
      }
      const bundle = {
        mission: selected,
        report,
        citations,
        claims,
        claims_status: claimsResponse.ok ? 'available' : 'unavailable',
        evidence_lineage: evidenceLineage,
        approvals,
        exported_at: new Date().toISOString(),
      }
      if (format === 'json') {
        downloadText(`${filename}-research-bundle.json`, JSON.stringify(bundle, null, 2), 'application/json')
      } else {
        const citationLines = citations.map((citation, index) => {
          const quote = String(citation.quote ?? citation.text ?? '')
          const metadata = [
            citation.rank != null && `rank ${String(citation.rank)}`,
            (citation.collection_name ?? citation.collection_id) != null &&
              `collection ${String(citation.collection_name ?? citation.collection_id)}`,
            citation.date != null && `date ${String(citation.date)}`,
            citation.version != null && `version ${String(citation.version)}`,
            citation.document_id != null && `document ${String(citation.document_id)}`,
            (citation.url ?? citation.source_url) != null &&
              `source ${String(citation.url ?? citation.source_url)}`,
            citation.locator != null && `locator ${typeof citation.locator === 'string'
              ? citation.locator : formatLocator(citation.locator as Record<string, unknown>) ?? JSON.stringify(citation.locator)}`,
            citation.resolution != null && `resolution ${String(citation.resolution)}`,
          ].filter(Boolean).join(' · ')
          return `${index + 1}. **${String(citation.title ?? citation.document_name ?? citation.document_id ?? `Source ${index + 1}`)}**` +
            `${metadata ? ` · ${metadata}` : ''}` +
            (quote ? `\n   > ${quote.replace(/\n/g, '\n   > ')}` : '')
        })
        const markdown = `# ${String(selected.title ?? selected.question ?? 'Research report')}\n\n` +
          `- Mission: ${missionId(selected)}\n- Status: ${String(selected.status ?? 'unknown')}\n` +
          `- Scope: ${JSON.stringify(selected.scope ?? {})}\n\n## Report\n\n${report}\n\n` +
          `## Citations and evidence\n\n${citationLines.join('\n\n') || 'No citations recorded.'}\n\n` +
          `## Claims and evidence resolution\n\n\`\`\`json\n${JSON.stringify({
            claims_status: bundle.claims_status, claims, evidence_lineage: evidenceLineage,
          }, null, 2)}\n\`\`\`\n\n## Review decisions\n\n\`\`\`json\n${JSON.stringify(approvals, null, 2)}\n\`\`\`\n`
        downloadText(`${filename}-research-bundle.md`, markdown, 'text/markdown')
      }
    } catch (e) {
      setNotice(e instanceof Error ? e.message : 'The report bundle could not be exported.')
    } finally { setBusy(null) }
  }
  const fetchDocumentPage = useCallback(async (id: string, name: string, offset: number, append: boolean) => {
    setDocPanel(previous => previous?.id === id
      ? { ...previous, loading: !append, loadingMore: append, err: undefined }
      : { id, name, loading: true })
    try {
      const response = await library.documentPreview(id, 50000, offset)
      setDocPanel(previous => {
        if (previous?.id !== id) return previous
        if (!response.ok) return { id, name, loading: false, err: 'Preview unavailable or not authorized.' }
        const body = response.value as Record<string, unknown>
        const pageText = String(body.text ?? body.content ?? body.excerpt ?? JSON.stringify(body))
        const nextOffset = Number(body.next_offset_chars ?? (offset + pageText.length))
        return { ...previous, id, name, loading: false, loadingMore: false,
          text: append ? `${previous.text ?? ''}${pageText}` : pageText,
          hasMore: body.truncated === true, nextOffset }
      })
    } catch (e) {
      setDocPanel(previous => previous?.id === id
        ? { ...previous, loading: false, loadingMore: false,
          err: e instanceof Error ? e.message : 'Preview unavailable.' }
        : previous)
    }
  }, [])
  const openDocumentPreview = useCallback(async (id: string, name: string) => {
    docTrigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setDocPanel({ id, name, loading: true })
    await fetchDocumentPage(id, name, 0, false)
  }, [fetchDocumentPage])

  // ---- Plan 12 claim → evidence inspector (read-only, failure-isolated) ----
  const [inspector, setInspector] = useState<InspectorState>({ status: 'idle' })
  const [expandedClaim, setExpandedClaim] = useState<string | null>(null)
  const [lineage, setLineage] = useState<Record<string, ClaimLineage | 'loading' | 'error'>>({})
  const openEvidence = useCallback(async (link: ClaimEvidenceLink) => {
    const docId = link.target?.display?.document_id ??
      (link.target?.kind === 'document' ? link.target.id : undefined)
    if (!docId) return
    await openDocumentPreview(docId, link.target?.display?.title ?? docId)
  }, [openDocumentPreview])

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
  const retryLineage = (claimId: string) => {
    setLineage(previous => ({ ...previous, [claimId]: 'loading' }))
    void researchEvidence.claimLineage(claimId).then(response => {
      setLineage(previous => ({ ...previous, [claimId]: response.ok ? response.value : 'error' }))
    }).catch(() => setLineage(previous => ({ ...previous, [claimId]: 'error' })))
  }

  const docDialogId = docPanel?.id ?? null
  useEffect(() => {
    if (!docDialogId) { docTrigger.current?.focus(); return }
    docClose.current?.focus()
    const trapFocus = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setDocPanel(null); return }
      if (event.key !== 'Tab') return
      const dialog = document.getElementById('research-document-dialog')
      const focusable = dialog?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')
      if (!focusable?.length) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault(); last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault(); first.focus()
      }
    }
    document.addEventListener('keydown', trapFocus)
    return () => document.removeEventListener('keydown', trapFocus)
  }, [docDialogId])

  return <div className="page research-page">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Durable research</span>
        <h1 className="page-title">Research</h1>
        <p className="page-sub">Ask a question against explicitly selected collections.
          Missions run on the durable job runtime; status always comes from the backend.</p>
      </div>
      <button className="btn" onClick={() => void load()} disabled={listLoading}>
        {listLoading ? 'Refreshing…' : 'Refresh'}
      </button>
    </header>

    {listErr && <div className="notice error" role="alert">{listErr}{' '}
      <button className="text-button" onClick={() => void load()}>Retry</button></div>}
    {notice && <div className="notice" role="status">{notice}</div>}

    <section className="sources-grid research-grid">
      <div className="sources-list-panel">
        <h2 className="panel-title-sm">New mission</h2>
        <div className="research-plan-tools">
          <label className="muted" htmlFor="research-plan-picker">Saved research plans</label>
          <div className="research-inline">
            <select id="research-plan-picker" className="input" value={templatePicker}
              onChange={event => { setTemplatePicker(event.target.value); loadPlan(event.target.value) }}>
              <option value="">Choose a saved plan</option>
              {templates.map(plan => <option key={plan.id} value={plan.id}>{plan.name}</option>)}
            </select>
            <button type="button" className="btn" disabled={!templatePicker}
              onClick={() => { deletePlan(templatePicker); setTemplatePicker('') }}>Delete</button>
          </div>
          <div className="research-inline">
            <input className="input" value={templateName} maxLength={100}
              onChange={event => setTemplateName(event.target.value)}
              placeholder="Name this plan" aria-label="Saved plan name" />
            <button type="button" className="btn" onClick={saveCurrentPlan}
              disabled={!templateName.trim()}>Save plan</button>
          </div>
          {templateError && <p className="form-error" role="alert">{templateError}</p>}
        </div>
        <div className="src-register" id="research-form">
          <input className="input" placeholder="Research question…"
            value={q} maxLength={8000} onChange={e => setQ(e.target.value)}
            aria-label="Research question" aria-invalid={Boolean(validation.question)} />
          {validation.question && <span className="form-error">{validation.question}</span>}
          <textarea className="input" placeholder="Purpose: what decision or understanding should this research support?"
            value={purpose} onChange={e => setPurpose(e.target.value)} aria-label="Research purpose" />
          {validation.purpose && <span className="form-error">{validation.purpose}</span>}
          <input className="input" placeholder="Title (optional)"
            value={title} maxLength={300} onChange={e => setTitle(e.target.value)}
            aria-label="Mission title" aria-invalid={Boolean(validation.title)} />
          {validation.title && <span className="form-error">{validation.title}</span>}
          <label className="muted" style={{ fontSize: 12 }}>Research depth
            <select className="input" value={researchMode}
              onChange={e => setResearchMode(e.target.value as 'quick' | 'deep' | 'historical')}
              aria-label="Research depth">
              <option value="quick">Quick</option><option value="deep">Deep</option>
              <option value="historical">Historical (target date)</option>
            </select>
          </label>
          <p className="research-mode-help">
            {researchMode === 'quick' && 'Quick: a focused initial pass over the selected scope. No fixed runtime or cost is guaranteed.'}
            {researchMode === 'deep' && 'Deep: a broader, more thorough synthesis; it may require more processing than Quick. No fixed runtime or cost is guaranteed.'}
            {researchMode === 'historical' && 'Historical: evaluates evidence relative to the target date below; the date changes the research time frame, not the current date.'}
          </p>
          {researchMode === 'historical' && <label className="muted" style={{ fontSize: 12 }}>
            Historical target date
            <input className="input" type="date" value={targetTime}
              onChange={e => setTargetTime(e.target.value)} aria-label="Historical target date"
              aria-invalid={Boolean(validation.historical)} />
          </label>}
          {validation.historical && <span className="form-error">{validation.historical}</span>}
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
          {validation.dateRange && <span className="form-error">{validation.dateRange}</span>}
          <input className="input" placeholder="Excluded domains (comma separated)"
            value={excludedDomains} onChange={e => setExcludedDomains(e.target.value)}
            aria-label="Excluded domains" />
          <label style={{ fontSize: 13 }}><input type="checkbox" checked={includePublicSources}
            onChange={e => setIncludePublicSources(e.target.checked)} /> Include public research sources</label>
          <fieldset className="research-collections">
            <legend>Collections included in retrieval</legend>
            {collectionsLoading && <p className="muted" role="status">Loading collections…</p>}
            {collectionsErr && <div className="notice error" role="alert">
              <span>Collections could not be loaded: {collectionsErr}</span>
              <button type="button" className="text-button" onClick={() => void loadCollections()}>Retry</button>
            </div>}
            {!collectionsLoading && !collectionsErr && collections.map(c => {
              const count = collectionCounts[c.collection_id]
              return <label key={c.collection_id} className="research-collection-option">
                <input type="checkbox" checked={scopeCols.includes(c.collection_id)}
                  onChange={e => setScopeCols(prev => e.target.checked
                    ? [...prev, c.collection_id] : prev.filter(x => x !== c.collection_id))} />
                <span><strong>{c.name ?? c.collection_id}</strong>
                  <small>{count === undefined ? 'Document count unavailable' : `${count} documents`}
                    {' · '}{count === 0 ? 'Empty' : 'Available'}</small>
                </span>
              </label>
            })}
            {!collectionsLoading && !collectionsErr && collections.length === 0 &&
              <p className="muted">No collections found. Create one in Sources → Library.</p>}
            {countsErr && !collectionsErr && <p className="muted" role="status">
              Document counts unavailable: {countsErr}{' '}
              <button type="button" className="text-button" onClick={() => void loadCollections()}>Retry</button>
            </p>}
          </fieldset>
          {validation.scope && <span className="form-error">{validation.scope}</span>}
          <div className="research-scope-summary" aria-live="polite">
            <strong>Scope summary</strong>
            <span>Collections: {selectedCollections.length ? selectedCollections.join(', ') : 'None selected'}</span>
            <span>Documents: {scopeCols.length
              ? scopeCols.reduce((total, id) => total + (collectionCounts[id] ?? 0), 0)
              : 0}{countsErr ? ' (count unavailable)' : ''}</span>
            <span>Public web: {includePublicSources ? 'Included' : 'Excluded'}</span>
            <span>Excluded domains: {excludedDomainList.length ? excludedDomainList.join(', ') : 'None'}</span>
            <span>Date bounds: {publishedAfter || 'Any'} – {publishedBefore || 'Any'}
              {researchMode === 'historical' && ` · target ${targetTime || 'not set'}`}</span>
          </div>
          <button className="btn primary" onClick={() => void create()} disabled={!canCreate}>
            {busy === 'create' ? 'Creating…' : 'Create mission'}</button>
        </div>

        <div className="src-filter-row">
          <label className="research-list-search">Search missions
            <input className="input" value={missionSearch} onChange={event => setMissionSearch(event.target.value)}
              placeholder="Search title, question, or ID" />
          </label>
          <select className="input" value={statusFilter} aria-label="Filter by status"
            onChange={e => setStatusFilter(e.target.value)}>
            <option value="">All statuses</option>
            {RESEARCH_STATUSES.map(s =>
              <option key={s} value={s}>{s} ({statusCounts[s] ?? 0})</option>)}
          </select>
          <select className="input" value={missionSort} aria-label="Sort missions"
            onChange={event => setMissionSort(event.target.value as typeof missionSort)}>
            <option value="newest">Newest first</option><option value="oldest">Oldest first</option>
            <option value="title">Title A–Z</option>
          </select>
          {(missionSearch || statusFilter) && <button className="text-button" type="button"
            onClick={() => { setMissionSearch(''); setStatusFilter(''); setMissionPage(0) }}>
            Clear filters</button>}
        </div>
        {missions === null && !listErr && <p className="muted">Loading missions…</p>}
        {missions !== null && filteredMissions.length === 0 &&
          <div className="empty-inline"><strong>{missions.length ? 'No matching missions.' : 'No missions yet.'}</strong>
            <span>{missions.length ? 'Try clearing the current search or status filter.' :
              <>Create one above — or <a href="/sources">add sources to your library</a> first.</>}</span></div>}
        {missions && <p className="muted research-list-count" role="status">
          {filteredMissions.length} of {missions.length} missions
          {RESEARCH_STATUSES.filter(status => statusCounts[status]).map(status =>
            <span key={status}> · {status}: {statusCounts[status]}</span>)}
        </p>}
        {compareIds.length > 0 && <div className="research-compare-controls">
          <span>{compareIds.length}/2 completed missions selected</span>
          <button className="btn" disabled={compareIds.length !== 2 || compareBusy}
            onClick={() => void compareSelected()}>{compareBusy ? 'Comparing…' : 'Compare'}</button>
          <button className="text-button" onClick={() => { setCompareIds([]); setCompareData(null) }}>Clear</button>
          {compareErr && <span className="form-error">{compareErr}</span>}
        </div>}
        <ul className="src-list">
          {pageMissions.map(m => <li key={missionId(m)} className="research-mission-list-row">
            <button type="button"
              className={`src-item ${missionId(selected ?? {}) === missionId(m) ? 'active' : ''}`}
              onClick={() => void select(m)}>
              <span className="src-item-name">{m.title || m.question || missionId(m)}</span>
              <span className="src-item-meta">{m.status ?? 'unknown'}</span>
            </button>
            <label className="research-compare-check">
              <input type="checkbox" checked={compareIds.includes(missionId(m))}
                disabled={m.status !== 'completed' && !compareIds.includes(missionId(m))}
                onChange={() => toggleCompare(missionId(m))}
                aria-label={`Select ${m.title || m.question || missionId(m)} for comparison`} />
              Compare
            </label>
          </li>)}
        </ul>
        {filteredMissions.length > PAGE_SIZE && <nav className="research-pagination" aria-label="Mission pages">
          <button className="btn" disabled={currentPage === 0}
            onClick={() => setMissionPage(page => Math.max(0, page - 1))}>Previous</button>
          <span>Page {currentPage + 1} of {pageCount}</span>
          <button className="btn" disabled={currentPage >= pageCount - 1}
            onClick={() => setMissionPage(page => Math.min(pageCount - 1, page + 1))}>Next</button>
        </nav>}
      </div>

      <div className="sources-detail-panel">
        {!selected && <div className="empty-inline"><strong>Select a mission.</strong>
          <span>Scope, execution state, citations and report appear here.</span></div>}
        {selected && <>
          <div className="src-detail-head research-detail-title">
            <div><h2 className="panel-title-sm">{selected.title || missionId(selected)}</h2>
              <span className="badge">{selected.status ?? 'unknown'}</span></div>
            <div className="research-inline">
              <button className="btn" onClick={() => void refreshSelected()}
                disabled={busy === 'refresh'}>{busy === 'refresh' ? 'Refreshing…' : 'Refresh status'}</button>
              <button className="btn" onClick={() => prepareClone(selected)}>Clone / run again</button>
            </div>
          </div>
          <dl className="src-meta">
            <dt>Question</dt><dd>{selected.question}</dd>
            <dt>Mission</dt><dd className="mono">{missionId(selected)}</dd>
            <dt>Project</dt><dd>{selected.project_id
              ? (st.projects.find(project => project.id === selected.project_id)?.name ?? String(selected.project_id))
              : 'Not linked'}</dd>
            {selected.scope && <><dt>Scope</dt><dd>
              {Array.isArray((selected.scope as Record<string, unknown>).collection_ids)
                ? ((selected.scope as Record<string, unknown>).collection_ids as unknown[]).join(', ') || 'No collections'
                : 'No collections'}
              {' · public sources '}
              {(selected.scope as Record<string, unknown>).include_public_sources === false ? 'excluded' : 'included'}
            </dd></>}
            {selected.error && <><dt>Error</dt><dd className="form-error">{selected.error}</dd></>}
            {selected.created_at && <><dt>Created</dt><dd>{new Date(selected.created_at).toLocaleString()}</dd></>}
            {selected.updated_at && <><dt>Updated</dt><dd>{new Date(selected.updated_at).toLocaleString()}</dd></>}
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
          {pollState.error && <div className="notice error" role="alert">
            Status refresh failed: {pollState.error}{' '}
            <button type="button" className="text-button" onClick={() => void refreshSelected()}>Retry now</button>
          </div>}
          <p className="muted">
            {pollState.lastUpdated
              ? `Last successful update ${new Date(pollState.lastUpdated).toLocaleTimeString()}`
              : 'Status has not yet been refreshed.'}
            {pollState.error && ` · retrying with ${Math.ceil(pollState.retryMs / 1000)}s backoff`}
          </p>
          {jobLink && <section className="research-job-summary" aria-label="Execution status">
            <h3 className="panel-title-sm">Execution</h3>
            <dl className="src-meta">
              <dt>Job status</dt><dd><span className="badge">{jobStatus}</span></dd>
              {Boolean(jobLink.mission_job_kind) && <><dt>Job type</dt><dd>{String(jobLink.mission_job_kind)}</dd></>}
              {Boolean(jobLink.mission_job_id) && <><dt>Job ID</dt><dd className="mono">{String(jobLink.mission_job_id)}</dd></>}
              {Boolean(jobLink.run_id) && <><dt>Run ID</dt><dd className="mono">{String(jobLink.run_id)}</dd></>}
              {Boolean(jobLink.run_status) && <><dt>Run status</dt><dd>{String(jobLink.run_status)}</dd></>}
              {activeStep && <><dt>Current step</dt><dd>{activeStep.step} · {activeStep.status}</dd></>}
              {activeStep?.started_at && <><dt>Step started</dt>
                <dd>{new Date(activeStep.started_at).toLocaleString()}</dd></>}
              {activeStep?.finished_at && <><dt>Step finished</dt>
                <dd>{new Date(activeStep.finished_at).toLocaleString()}</dd></>}
            </dl>
            {selectedSteps.length > 0 && <ol className="research-steps">
              {selectedSteps.map(step => <li key={step.step} className={`step-${step.status}`}>
                <span>{step.step}</span><span>{step.status}</span>
                {step.error && <span className="form-error">{step.error}</span>}
              </li>)}
            </ol>}
            {Boolean(jobLink.mission_job_id) && <a className="text-button"
              href={`/api/v5/research/missions/${encodeURIComponent(missionId(selected))}/job-link`}
              target="_blank" rel="noreferrer">Open job details</a>}
          </section>}
          {RUNNABLE.has(String(selected.status)) &&
            <button className="btn primary" disabled={busy === 'run'}
              onClick={() => void run(selected)}>
              {busy === 'run' ? 'Enqueueing…' : 'Run mission'}</button>}
          {selected.status === 'running' && <button className="btn danger"
            disabled={busy === 'cancel'} onClick={() => void cancelSelected()}>
            {busy === 'cancel' ? 'Cancelling…' : 'Cancel run'}</button>}
          {!RUNNABLE.has(String(selected.status)) && selected.status !== 'completed' &&
            selected.status !== 'running' && <p className="muted">
              Status {selected.status} — clone this mission to edit its scope or run it again.</p>}

          {result && <>
            <div className="research-report-head">
              <h3 className="panel-title-sm">Report</h3>
              <div className="research-inline">
                <button className="btn" onClick={() => void copyText(report).then(ok =>
                  setNotice(ok ? 'Report copied.' : 'Report could not be copied.'))}>Copy report</button>
                <button className="btn" disabled={busy === 'export'} onClick={() => void exportBundle('markdown')}>
                  {busy === 'export' ? 'Exporting…' : 'Export Markdown'}
                </button>
                <button className="btn" disabled={busy === 'export'} onClick={() => void exportBundle('json')}>
                  {busy === 'export' ? 'Exporting…' : 'Export JSON bundle'}
                </button>
              </div>
            </div>
            {report.trim()
              ? report.length > 6000
                ? <details className="research-long-report">
                    <summary>Show full report ({report.length.toLocaleString()} characters)</summary>
                    <div className="msg markdown"><Markdown source={report} lookup={{ open: () => {}, find: () => undefined }} /></div>
                  </details>
                : <div className="msg markdown"><Markdown source={report} lookup={{ open: () => {}, find: () => undefined }} /></div>
              : <div className="src-transient"><pre className="src-transient-body">
                  {JSON.stringify(result, null, 2)}</pre></div>}
            {citations.length > 0 && <>
              <h3 className="panel-title-sm">Citations ({citations.length})</h3>
              <ul className="src-snap-list">
                {citations.map((c, i) => {
                  const docId = String(c.document_id ?? '')
                  const name = String(c.title ?? c.document_name ?? c.cite_id ?? `ref ${i + 1}`)
                  const quote = String(c.quote ?? c.text ?? '')
                  const sourceUrl = String(c.url ?? c.source_url ?? '')
                  const safeSourceUrl = /^https?:\/\//i.test(sourceUrl) ? sourceUrl : ''
                  return <li key={i}>
                    {docId
                      ? <button className="text-button" onClick={() => void openDocumentPreview(docId, name)}>{name}</button>
                      : <strong>{name}</strong>}
                    <span className="research-citation-meta">
                      {c.rank != null && <span>Rank {String(c.rank)}</span>}
                      {(c.collection_name ?? c.collection_id) != null &&
                        <span>Collection: {String(c.collection_name ?? c.collection_id)}</span>}
                      {(c.date ?? c.version) != null &&
                        <span>{c.date != null ? `Date: ${String(c.date)}` : `Version: ${String(c.version)}`}</span>}
                      {c.locator != null && <span>Locator: {typeof c.locator === 'string'
                        ? c.locator : formatLocator(c.locator as Record<string, unknown>) ?? JSON.stringify(c.locator)}</span>}
                    </span>
                    {quote && <details className="research-quote">
                      <summary>{quote.slice(0, 240)}{quote.length > 240 ? '…' : ''}</summary>
                      <blockquote>{quote}</blockquote>
                      <button className="text-button" onClick={() => void copyText(quote).then(ok =>
                        setNotice(ok ? 'Citation quote copied.' : 'Citation quote could not be copied.'))}>
                        Copy full quote</button>
                    </details>}
                    {safeSourceUrl && <a href={safeSourceUrl} target="_blank" rel="noreferrer">Open source</a>}
                  </li>
                })}
              </ul>
            </>}
          </>}
          {(() => {
            // WP-17 is explicitly advisory: these lexical checks describe
            // overlap/polarity signals, never semantic entailment or truth.
            const verification = result?.verification as
              Record<string, unknown> | undefined
            if (!verification) return null
            if (verification.status === 'disabled')
              return <p className="muted" style={{ fontSize: 12 }}>
                Advisory answer verification is disabled for this deployment.</p>
            if (verification.status === 'error')
              return <p className="muted" role="status" style={{ fontSize: 12 }}>
                Advisory answer verification could not be completed. The answer was not changed.</p>
            if (verification.status !== 'completed') return null
            const u = (verification.uncertainty ?? {}) as Record<string, unknown>
            const claims = Array.isArray(verification.claims)
              ? verification.claims as Record<string, unknown>[] : []
            const num = (k: string) => typeof u[k] === 'number' ? u[k] : 0
            return <>
              <div className="notice" role="status" style={{ fontSize: 12 }}>
                Advisory verification — uncertainty:{' '}
                <strong>{String(u.level ?? 'unknown')}</strong>
                {' '}· contested {num('contested_claims')}
                {' '}· unsupported {num('unsupported_claims')}
                {' '}· uncited {num('uncited_claims')}
                {' '}· invented citations {num('invented_citations')}
                <div className="muted">
                  Rule-based annotations over retrieved evidence. They do not
                  establish truth and never alter the answer text.</div>
              </div>
              {claims.length > 0 && <details className="research-verification-details">
                <summary>Review claim-level checks ({claims.length})</summary>
                <ol className="research-verification-claims">
                  {claims.map((claim, index) => {
                    const claimId = String(claim.claim_id ?? `C-${index + 1}`)
                    const verdict = String(claim.verdict ?? 'not assessed').replace(/_/g, ' ')
                    const cited = Array.isArray(claim.cited_ids)
                      ? claim.cited_ids.map(String) : []
                    const relations = Array.isArray(claim.relations)
                      ? claim.relations as Record<string, unknown>[] : []
                    return <li key={claimId}>
                      <div><strong>{verdict}</strong> <span className="muted mono">{claimId}</span></div>
                      <p>{String(claim.text ?? 'Claim text unavailable.')}</p>
                      <p className="muted">
                        {cited.length ? `Citation markers: ${cited.join(', ')}` : 'No citation marker recorded.'}
                      </p>
                      {relations.length > 0 && <ul aria-label={`Evidence relationships for ${claimId}`}>
                        {relations.slice(0, 4).map((relation, relationIndex) => {
                          const kind = String(relation.relation ?? 'unclassified')
                            .replace(/_/g, ' ').toLowerCase()
                          const sourceId = String(relation.source_id ?? 'unknown source')
                          const coverage = typeof relation.coverage === 'number' &&
                            Number.isFinite(relation.coverage)
                            ? ` · ${Math.round(relation.coverage * 100)}% lexical term overlap` : ''
                          return <li key={`${claimId}-relation-${relationIndex}`}>
                            {kind} — source {sourceId}{coverage}
                          </li>
                        })}
                      </ul>}
                      {relations.length > 4 && <p className="muted">
                        Showing 4 of {relations.length} source relationships.</p>}
                    </li>
                  })}
                </ol>
                <p className="muted">
                  These are bounded lexical overlap and polarity heuristics, not
                  an independent semantic verification. Review the cited sources
                  before relying on a claim.</p>
              </details>}
            </>
          })()}
          {selected.project_id && <section className="research-review">
            <h3 className="panel-title-sm">Project report review</h3>
            <p className="muted">Review requests and decisions are recorded through the approval service.</p>
            {selected.status === 'evidence_ready' && <div className="research-review-form">
              <input className="input" value={reviewPurpose} onChange={event => setReviewPurpose(event.target.value)}
                placeholder="Review request note (optional)" aria-label="Review request note" />
              <input className="input" value={reviewerId} onChange={event => setReviewerId(event.target.value)}
                placeholder="Reviewer user ID (optional)" aria-label="Reviewer user ID" />
              <button className="btn primary" disabled={busy === 'review'} onClick={() => void requestReview()}>
                {busy === 'review' ? 'Requesting…' : 'Request report review'}
              </button>
            </div>}
            {approvalsErr && <div className="notice error" role="alert">
              {approvalsErr}{' '}
              <button className="text-button" onClick={() => void loadApprovals(missionId(selected))}>Retry</button>
            </div>}
            {approvals.length === 0 && !approvalsErr && <p className="muted">No review decisions recorded.</p>}
            <ul className="research-approval-list">
              {approvals.map(approval => <li key={approval.id}>
                <div><strong>{approval.action_type ?? 'Report review'}</strong>
                  <span className="badge">{approval.status ?? 'unknown'}</span></div>
                <p>{approval.purpose ?? 'No review note.'}</p>
                {approval.approver_id && <p className="muted">Reviewer: {approval.approver_id}</p>}
                {approval.created_at && <p className="muted">Requested {new Date(approval.created_at).toLocaleString()}</p>}
                {approval.decision_note && <blockquote>{approval.decision_note}</blockquote>}
                {approval.decided_at && <p className="muted">Decided {new Date(approval.decided_at).toLocaleString()}
                  {approval.decided_by ? ` by ${approval.decided_by}` : ''}</p>}
                {approval.status === 'pending' && <div className="research-inline">
                  <input className="input" value={decisionNote} onChange={event => setDecisionNote(event.target.value)}
                    placeholder="Decision note" aria-label="Review decision note" />
                  <button className="btn primary" disabled={busy === `approval:${approval.id}`}
                    onClick={() => void decideReview(approval, 'approve')}>Approve</button>
                  <button className="btn danger" disabled={busy === `approval:${approval.id}`}
                    onClick={() => void decideReview(approval, 'deny')}>Deny</button>
                </div>}
              </li>)}
            </ul>
          </section>}
          {compareData && <section className="research-comparison" aria-label="Mission comparison">
            <div className="research-report-head"><h3 className="panel-title-sm">Mission comparison</h3>
              <button className="text-button" onClick={() => setCompareData(null)}>Close comparison</button></div>
            <div className="research-comparison-grid">
              {compareData.map(mission => {
                const missionResult = mission.result as Record<string, unknown> | undefined
                const missionCitations = (missionResult?.citations ?? missionResult?.sources ?? []) as Record<string, unknown>[]
                const missionClaims = Array.isArray(missionResult?.claims) ? missionResult.claims as Record<string, unknown>[] : []
                const persistedClaims = compareClaims[missionId(mission)]
                const verify = missionResult?.verification as Record<string, unknown> | undefined
                const uncertainty = verify?.uncertainty as Record<string, unknown> | undefined
                return <article key={missionId(mission)}>
                  <h4>{mission.title || mission.question || missionId(mission)}</h4>
                  <p><strong>Question:</strong> {mission.question ?? 'Not recorded'}</p>
                  <p><strong>Status:</strong> {String(mission.status ?? 'unknown')}</p>
                  <p><strong>Scope:</strong> {JSON.stringify(mission.scope ?? {})}</p>
                  <p><strong>Sources:</strong> {missionCitations.length}</p>
                  <p><strong>Persisted claims:</strong> {persistedClaims?.status === 'ready'
                    ? persistedClaims.claims.length : 'Unavailable'}
                    {missionClaims.length > 0 && ` · ${missionClaims.length} in report`}</p>
                  <p><strong>Uncertainty:</strong> {String(uncertainty?.level ?? 'Not reported')}</p>
                  <ul>{missionCitations.map((citation, index) =>
                    <li key={`${missionId(mission)}-${index}`}>
                      {String(citation.title ?? citation.document_name ?? citation.document_id ?? `Source ${index + 1}`)}
                    </li>)}</ul>
                  {persistedClaims?.claims.length ? <ul aria-label="Persisted claims">
                    {persistedClaims.claims.map(claim => <li key={claim.claim_id}>
                      {claim.text ?? claim.claim_id} · {claim.status ?? 'status unknown'}
                    </li>)}
                  </ul> : null}
                </article>
              })}
            </div>
            <h4>Report differences</h4>
            <TextDiff before={reportText(compareData[0].result as Record<string, unknown> | undefined)}
              after={reportText(compareData[1].result as Record<string, unknown> | undefined)}
              dark={document.documentElement.dataset.mode === 'dark'} />
          </section>}
          {docPanel && <div className="research-dialog-backdrop" onMouseDown={event => {
            if (event.target === event.currentTarget) setDocPanel(null)
          }}>
            <section id="research-document-dialog" className="research-document-dialog"
              role="dialog" aria-modal="true" aria-labelledby="research-document-title">
              <header><div><h2 id="research-document-title">{docPanel.name}</h2>
                <span className="muted mono">{docPanel.id}</span></div>
                <button ref={docClose} className="btn" onClick={() => setDocPanel(null)}>Close</button></header>
              {docPanel.loading && <p className="muted" role="status">Loading document preview…</p>}
              {docPanel.err && <p className="form-error" role="alert">{docPanel.err}</p>}
              {docPanel.text !== undefined && <>
                <pre className="research-document-content">{docPanel.text}</pre>
                <div className="research-inline">
                  <button className="btn" onClick={() => void copyText(docPanel.text ?? '').then(ok =>
                    setNotice(ok ? 'Loaded document text copied.' : 'Document text could not be copied.'))}>
                    Copy loaded text</button>
                  <button className="btn" onClick={() => void copyText(docPanel.id).then(ok =>
                    setNotice(ok ? 'Document ID copied.' : 'Document ID could not be copied.'))}>
                    Copy document ID</button>
                  {docPanel.hasMore && <button className="btn"
                    disabled={docPanel.loadingMore}
                    onClick={() => void fetchDocumentPage(docPanel.id, docPanel.name,
                      docPanel.nextOffset ?? (docPanel.text?.length ?? 0), true)}>
                    {docPanel.loadingMore ? 'Loading…' : 'Load next 50,000 characters'}
                  </button>}
                  <a href={`/api/knowledge/documents/${encodeURIComponent(docPanel.id)}`}
                    target="_blank" rel="noreferrer">Open source record</a>
                </div>
              </>}
            </section>
          </div>}
          {selected.status === 'completed' && !result &&
            <p className="muted">Mission completed — no result payload returned.</p>}
          <ClaimInspector state={inspector} lineage={lineage}
            expandedClaim={expandedClaim} onToggle={toggleClaim}
            onRetryLineage={retryLineage}
            onOpenEvidence={openEvidence} />
        </>}
      </div>
    </section>
  </div>
}

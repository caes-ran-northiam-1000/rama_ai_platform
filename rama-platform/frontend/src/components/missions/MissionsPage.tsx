// Prompt 10 — Mission & Execution Workbench surface.
// Real backend contract: /api/v5/missions* via lib/missions seam.
// List + create + detail with bounded polling on non-terminal missions.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  missions, missionTitle, missionProgress,
  NONTERMINAL_MISSION_STATES,
  type CapabilityItem, type MissionCreateInput, type MissionDetail,
  type MissionSummary, type MissionTask, type MissionTaskDetail,
} from '../../lib/missions/missions'
import type { ApiErrorKind } from '../../lib/api/result'
import { api } from '../../lib/api/client'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { copyText } from '../../lib/chat/clipboard'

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

interface DraftTask { id: string; objective: string; capability_ref: string; dependencies: string[] }

type MissionTemplate = {
  id: string
  name: string
  saved_at: string
  form: { title: string; objective: string; scopeType: 'personal' | 'project'
    projectId: string; capabilityRef: string }
  tasks: DraftTask[]
  limits: { max_concurrency: number; max_attempts_per_task: number }
}

function makeTaskId(existing: string[] = []): string {
  const taken = new Set(existing)
  let id: string
  do {
    id = `task-${globalThis.crypto?.randomUUID?.().slice(0, 8) ??
      `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`}`
  } while (taken.has(id))
  return id
}

function hasDependencyCycle(tasks: DraftTask[]): boolean {
  const state = new Map<string, 0 | 1 | 2>()
  const byId = new Map(tasks.map(task => [task.id, task]))
  const visit = (id: string): boolean => {
    if (state.get(id) === 1) return true
    if (state.get(id) === 2) return false
    state.set(id, 1)
    for (const dependency of byId.get(id)?.dependencies ?? []) {
      if (byId.has(dependency) && visit(dependency)) return true
    }
    state.set(id, 2)
    return false
  }
  return tasks.some(task => visit(task.id))
}

function missionTemplateKey(userId?: string | null): string | null {
  return userId ? `rama.v1.user.${userId}.mission-templates` : null
}

function downloadTextFile(name: string, content: string, mime: string) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.click()
  URL.revokeObjectURL(url)
}

function missionDag(tasks: MissionTask[]): { levels: string[][]; critical: Set<string> } {
  const byId = new Map(tasks.map(task => [task.task_id, task]))
  const levels = new Map<string, number>()
  const distance = new Map<string, number>()
  const resolve = (id: string, visiting = new Set<string>()): number => {
    if (levels.has(id)) return levels.get(id) ?? 0
    if (visiting.has(id)) return 0
    const next = new Set(visiting).add(id)
    const deps = (byId.get(id)?.dependencies ?? []).filter(dep => byId.has(dep))
    const level = deps.length ? Math.max(...deps.map(dep => resolve(dep, next) + 1)) : 0
    levels.set(id, level)
    distance.set(id, deps.length ? 1 + Math.max(...deps.map(dep => distance.get(dep) ?? 0)) : 1)
    return level
  }
  tasks.forEach(task => resolve(task.task_id))
  const end = tasks.reduce<MissionTask | null>((best, task) =>
    !best || (distance.get(task.task_id) ?? 0) > (distance.get(best.task_id) ?? 0)
      ? task : best, null)
  const critical = new Set<string>()
  let current = end
  while (current) {
    critical.add(current.task_id)
    const deps = current.dependencies.filter(id => byId.has(id))
    current = deps.map(id => byId.get(id)!)
      .find(task => (distance.get(task.task_id) ?? 0) ===
        (distance.get(current!.task_id) ?? 1) - 1) ?? null
  }
  const grouped: string[][] = []
  for (const task of tasks) {
    const level = levels.get(task.task_id) ?? 0
    grouped[level] ??= []
    grouped[level].push(task.task_id)
  }
  return { levels: grouped, critical }
}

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

function MissionDag({ tasks }: { tasks: MissionTask[] }) {
  const { levels, critical } = useMemo(() => missionDag(tasks), [tasks])
  const nodes = new Map(tasks.map(task => [task.task_id, task]))
  const xStep = 220
  const yStep = 92
  const width = Math.max(580, levels.length * xStep + 50)
  const positions = new Map<string, { x: number; y: number }>()
  levels.forEach((ids, level) => ids.forEach((id, row) =>
    positions.set(id, { x: 30 + level * xStep, y: 38 + row * yStep })))
  const height = Math.max(130, ...levels.map(ids => 70 + ids.length * yStep))
  const stateColor = (state: string) => state === 'succeeded' ? '#238636'
    : state === 'failed' || state === 'blocked' ? '#cf222e'
      : state === 'running' ? '#0969da' : '#8c959f'
  return <section className="mission-dag-section" aria-label="Task dependency graph">
    <h4 className="panel-title-sm">Task graph</h4>
    <div className="mission-dag-scroll">
      <svg className="mission-dag" viewBox={`0 0 ${width} ${height}`}
        role="img" aria-label="Mission task dependency graph">
        <defs><marker id="mission-dag-arrow" markerWidth="8" markerHeight="8"
          refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="currentColor" /></marker></defs>
        {tasks.flatMap(task => task.dependencies.flatMap(dep => {
          const from = positions.get(dep)
          const to = positions.get(task.task_id)
          if (!from || !to) return []
          return <path key={`${dep}:${task.task_id}`}
            d={`M ${from.x + 168} ${from.y + 20} C ${from.x + 190} ${from.y + 20}, ${to.x - 20} ${to.y + 20}, ${to.x} ${to.y + 20}`}
            className={critical.has(dep) && critical.has(task.task_id) ? 'is-critical' : ''}
            markerEnd="url(#mission-dag-arrow)" />
        }))}
        {tasks.map(task => {
          const pos = positions.get(task.task_id) ?? { x: 20, y: 20 }
          const failedDeps = task.dependencies.filter(dep => {
            const state = nodes.get(dep)?.state
            return state && ['failed', 'blocked', 'cancelled'].includes(state)
          })
          return <g key={task.task_id} transform={`translate(${pos.x} ${pos.y})`}
            className={`mission-dag-node${critical.has(task.task_id) ? ' is-critical' : ''}`}>
            <rect width="168" height="48" rx="10" stroke={stateColor(task.state)} />
            <circle cx="13" cy="15" r="5" fill={stateColor(task.state)} />
            <text x="25" y="19" className="mission-dag-id">{task.task_id.slice(0, 20)}</text>
            <text x="12" y="37" className="mission-dag-state">{task.state}</text>
            {(failedDeps.length > 0 || task.last_error) && <title>
              {task.last_error || `Blocked by ${failedDeps.join(', ')}`}
            </title>}
          </g>
        })}
      </svg>
    </div>
    {critical.size > 0 && <p className="muted">Critical path: {[...critical].join(' → ')}</p>}
  </section>
}

export default function MissionsPage() {
  const { projects, user } = useAppState(s => ({ projects: s.projects, user: s.user }))
  const a = useAppActions()
  const [items, setItems] = useState<MissionSummary[]>([])
  const [listState, setListState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [listError, setListError] = useState('')
  const [scopeFilter, setScopeFilter] = useState('all')
  const [stateFilter, setStateFilter] = useState('')
  const [projectFilter, setProjectFilter] = useState('')
  const [missionSearch, setMissionSearch] = useState('')
  const [missionSort, setMissionSort] = useState<'updated' | 'created' | 'title' | 'progress'>('updated')
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [compareIds, setCompareIds] = useState<string[]>([])
  const [compareMissions, setCompareMissions] = useState<[MissionDetail, MissionDetail] | null>(null)
  const [compareError, setCompareError] = useState('')
  const [compareBusy, setCompareBusy] = useState(false)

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
  const [lastUpdated, setLastUpdated] = useState<number | null>(null)
  const [pollError, setPollError] = useState('')
  const [pollRetryMs, setPollRetryMs] = useState(POLL_MS)
  const [expandedTask, setExpandedTask] = useState<string | null>(null)
  const [taskDetails, setTaskDetails] = useState<Record<string, MissionTaskDetail>>({})
  const [taskDetailError, setTaskDetailError] = useState<Record<string, string>>({})

  const [showCreate, setShowCreate] = useState(false)
  const [showPreflight, setShowPreflight] = useState(false)
  const [caps, setCaps] = useState<CapabilityItem[] | null>(null)
  const [capsError, setCapsError] = useState('')
  const [capsLoading, setCapsLoading] = useState(false)
  const [agentsError, setAgentsError] = useState('')
  const [agentsLoading, setAgentsLoading] = useState(false)
  const [agents, setAgents] = useState<{
    agents: { agent_id: string; profile_key: string; health: string }[];
    profiles: { profile_key: string; agent_type: string;
      capabilities: string[]; tool_ids: string[] }[];
  } | null>(null)
  const [form, setForm] = useState({
    title: '', objective: '', scopeType: 'personal' as 'personal' | 'project',
    projectId: '', capabilityRef: '',
  })
  const [limits, setLimits] = useState({ max_concurrency: 0, max_attempts_per_task: 0 })
  const [templates, setTemplates] = useState<MissionTemplate[]>([])
  const [templateName, setTemplateName] = useState('')
  const [templateId, setTemplateId] = useState('')
  const [templateError, setTemplateError] = useState('')
  const userTemplateKey = missionTemplateKey(user?.user_id)
  const taskIdCounter = useRef(2)
  const usedTaskIds = useRef(new Set(['task-1']))
  const nextTaskId = useCallback((existing: string[] = []) => {
    let id: string
    do { id = `task-${taskIdCounter.current++}` }
    while (existing.includes(id) || usedTaskIds.current.has(id))
    usedTaskIds.current.add(id)
    return id
  }, [])
  const [draftTasks, setDraftTasks] = useState<DraftTask[]>([
    { id: 'task-1', objective: '', capability_ref: '', dependencies: [] },
  ])
  const [formError, setFormError] = useState('')

  const reqVersion = useRef(0)
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const listRequest = useRef(0)
  const capOptions = useMemo(() => caps ?? [], [caps])
  const implementationMissing = capOptions.filter(
    capability => capability.availability_reason === 'implementation_missing')
  const capLabel = (ref: string) => {
    const c = capOptions.find(x => x.ref === ref)
    return c ? `${c.agent_type} — ${c.description || c.ref}` : ref
  }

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

  const loadList = useCallback(async (cursor?: string, append = false) => {
    const request = ++listRequest.current
    if (!append) {
      setListState('loading')
      setNextCursor(null)
      setHasMore(false)
    } else setLoadingMore(true)
    const r = await missions.list({
      scope: scopeFilter !== 'all' ? scopeFilter : undefined,
      state: stateFilter || undefined,
      project_id: projectFilter || undefined,
      limit: 100,
      cursor,
    })
    if (request !== listRequest.current) return
    if (append) setLoadingMore(false)
    if (r.ok) {
      setItems(previous => append
        ? [...previous, ...r.value.items.filter(item =>
          !previous.some(existing => existing.mission_id === item.mission_id))]
        : r.value.items)
      setNextCursor(r.value.next_cursor)
      setHasMore(Boolean(r.value.has_more && r.value.next_cursor))
      setListState('ready')
      setListError('')
    } else {
      if (!append) setListState('error')
      setListError(errText(r.kind))
    }
  }, [scopeFilter, stateFilter, projectFilter])

  useEffect(() => { void loadList() }, [loadList])

  const loadAgents = useCallback(async () => {
    setAgentsLoading(true)
    setAgentsError('')
    try {
      const result = await api.agents.discovery()
      if (result && typeof result === 'object' && 'agents' in result) {
        setAgents(result as typeof agents)
      } else {
        setAgentsError('Agent discovery returned an unexpected response.')
      }
    } catch (error) {
      setAgentsError(error instanceof Error ? error.message : 'Agent discovery failed.')
    } finally { setAgentsLoading(false) }
  }, [])

  const loadCapabilities = useCallback(async () => {
    setCapsLoading(true)
    setCapsError('')
    const result = await missions.capabilities()
    setCapsLoading(false)
    if (result.ok) setCaps(result.value)
    else {
      setCaps(null)
      setCapsError(errText(result.kind))
    }
  }, [])

  useEffect(() => { void loadAgents() }, [loadAgents])

  useEffect(() => {
    if (!userTemplateKey) { setTemplates([]); return }
    try {
      const value = JSON.parse(localStorage.getItem(userTemplateKey) ?? '[]')
      setTemplates(Array.isArray(value) ? value.filter(x =>
        x && typeof x.id === 'string' && typeof x.name === 'string') : [])
    } catch {
      setTemplates([])
      setTemplateError('Saved templates could not be read; saving a new template will replace invalid data.')
    }
  }, [userTemplateKey])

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
      setPollError('')
      setPollRetryMs(POLL_MS)
      setLastUpdated(Date.now())
      setItems(previous => previous.map(item => item.mission_id === id
        ? { ...item, ...r.value, task_counts: r.value.counts ?? item.task_counts }
        : item))
    } else {
      if (!quiet) {
        setDetailState('error')
        setDetailError(errText(r.kind))
      } else {
        setStale(true)
        setPollError(errText(r.kind))
        setPollRetryMs(delay => Math.min(delay * 2, 60_000))
      }
    }
  }, [])

  useEffect(() => {
    if (selectedId) void loadDetail(selectedId)
    else { setDetail(null); setDetailState('idle') }
    return () => { reqVersion.current += 1 }
  }, [selectedId, loadDetail])

  // Bounded polling backs off during failures and resumes normal cadence after success.
  useEffect(() => {
    if (pollRef.current) { clearTimeout(pollRef.current); pollRef.current = null }
    if (!selectedId || !detail) return
    if (!NONTERMINAL_MISSION_STATES.has(detail.state)) return
    pollRef.current = setTimeout(() => {
      if (document.visibilityState !== 'hidden') void loadDetail(selectedId, true)
    }, pollRetryMs)
    return () => { if (pollRef.current) clearTimeout(pollRef.current) }
  }, [selectedId, detail?.state, lastUpdated, pollRetryMs, loadDetail])

  const openCreate = useCallback(async () => {
    setShowCreate(true)
    setFormError('')
    if (caps === null) await loadCapabilities()
    if (!agents) await loadAgents()
  }, [agents, caps, loadAgents, loadCapabilities])

  const setTask = (i: number, patch: Partial<DraftTask>) =>
    setDraftTasks(ts => ts.map((t, j) => (j === i ? { ...t, ...patch } : t)))

  const validationMessage = useMemo(() => {
    const tasks = draftTasks.filter(t => t.id.trim() || t.objective.trim())
    if (!form.objective.trim()) return 'Objective is required.'
    if (form.title.trim().length > 300) return 'Title must be 300 characters or fewer.'
    if (form.objective.trim().length > 8000) return 'Objective must be 8,000 characters or fewer.'
    if (form.scopeType === 'project' &&
        !(projects ?? []).some((p: any) => p.id === form.projectId)) {
      return 'Choose an available project.'
    }
    if (!tasks.length) return 'Add at least one task.'
    if (tasks.length > 12) return 'A mission can contain at most 12 tasks.'
    if (tasks.some(t => !t.id.trim() || !t.objective.trim())) {
      return 'Every task needs an ID and objective.'
    }
    if (tasks.some(t => t.id.trim().length > 120)) return 'Task IDs must be 120 characters or fewer.'
    if (tasks.some(t => t.objective.trim().length > 4000)) {
      return 'Task objectives must be 4,000 characters or fewer.'
    }
    const ids = tasks.map(t => t.id.trim())
    if (new Set(ids).size !== ids.length) return 'Task IDs must be unique.'
    const idSet = new Set(ids)
    for (const task of tasks) {
      const missing = task.dependencies.filter(dep => !idSet.has(dep))
      if (missing.length) return `${task.id} has unknown dependency: ${missing.join(', ')}.`
      if (task.dependencies.includes(task.id)) return `${task.id} cannot depend on itself.`
    }
    const normalized = tasks.map(t => ({ ...t, id: t.id.trim() }))
    if (hasDependencyCycle(normalized)) return 'Dependencies contain a cycle.'
    const defaultCap = capOptions.find(c => c.ref === form.capabilityRef && c.available)
    if (!defaultCap && tasks.some(t =>
      !capOptions.some(c => c.ref === t.capability_ref && c.available))) {
      return 'Select an available capability for the mission or every task.'
    }
    return ''
  }, [draftTasks, form, projects, capOptions])

  const reviewCreate = () => {
    setFormError(validationMessage)
    if (capsLoading || capsError) return
    if (!capOptions.some(c => c.available)) return
    if (!validationMessage) setShowPreflight(true)
  }

  const saveTemplate = () => {
    setTemplateError('')
    if (!userTemplateKey) {
      setTemplateError('Sign in before saving user-specific templates.')
      return
    }
    const name = templateName.trim()
    if (!name) { setTemplateError('Enter a template name.'); return }
    if (validationMessage) { setTemplateError(validationMessage); return }
    const next = [...templates, {
      id: makeTaskId(templates.map(t => t.id)),
      name,
      saved_at: new Date().toISOString(),
      form: { ...form },
      tasks: draftTasks.map(t => ({ ...t, dependencies: [...t.dependencies] })),
      limits: { ...limits },
    }]
    try {
      localStorage.setItem(userTemplateKey, JSON.stringify(next))
      setTemplates(next)
      setTemplateName('')
    } catch (error) {
      setTemplateError(error instanceof Error ? error.message : 'Could not save this template.')
    }
  }

  const loadTemplate = (id: string) => {
    const template = templates.find(item => item.id === id)
    if (!template) return
    template.tasks.forEach(task => usedTaskIds.current.add(task.id))
    setForm({ ...template.form })
    setDraftTasks(template.tasks.map(t => ({ ...t, dependencies: [...t.dependencies] })))
    setLimits({ ...template.limits })
    setTemplateId(id)
    setTemplateError('')
  }

  const submitCreate = useCallback(async () => {
    setFormError('')
    const objective = form.objective.trim()
    const tasks = draftTasks.map(t => ({ ...t, id: t.id.trim(),
      objective: t.objective.trim() })).filter(t => t.id || t.objective)
    if (validationMessage) { setFormError(validationMessage); return }
    const defaultCap = form.capabilityRef || undefined
    const input: MissionCreateInput = {
      title: form.title.trim(),
      objective,
      scope: form.scopeType === 'project'
        ? { type: 'project', project_id: form.projectId }
        : { type: 'personal' },
      capability_ref: defaultCap,
      limits,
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
      setShowPreflight(false)
      setNotice(`Mission ${missionTitle(r.value)} launched.`)
      setForm({ title: '', objective: '', scopeType: 'personal', projectId: '', capabilityRef: '' })
      setDraftTasks([{ id: nextTaskId(), objective: '', capability_ref: '', dependencies: [] }])
      setLimits({ max_concurrency: 0, max_attempts_per_task: 0 })
      void loadList()
      selectMission(r.value.mission_id)
    } else {
      setFormError(errText(r.kind) + (r.kind === 'validation' ? ` (${r.message})` : ''))
    }
  }, [form, draftTasks, limits, validationMessage, loadList, selectMission, nextTaskId])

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

  const loadTaskDetail = useCallback(async (taskId: string) => {
    if (!selectedId) return
    setExpandedTask(taskId)
    setTaskDetailError(previous => ({ ...previous, [taskId]: '' }))
    const result = await missions.getTask(selectedId, taskId)
    if (result.ok) {
      setTaskDetails(previous => ({ ...previous, [taskId]: result.value }))
    } else {
      setTaskDetailError(previous => ({ ...previous, [taskId]: errText(result.kind) }))
    }
  }, [selectedId])

  const prepareRerun = async (mission: MissionDetail) => {
    if (caps === null) await loadCapabilities()
    setForm({
      title: `${missionTitle(mission)} (copy)`,
      objective: mission.objective ?? '',
      scopeType: mission.scope_type === 'project' ? 'project' : 'personal',
      projectId: mission.project_id ?? '',
      capabilityRef: '',
    })
    const taskIds = new Map<string, string>()
    const allocated: string[] = []
    mission.tasks.forEach(task => {
      const id = nextTaskId(allocated)
      allocated.push(id)
      taskIds.set(task.task_id, id)
    })
    setDraftTasks(mission.tasks.map(task => ({
      id: taskIds.get(task.task_id)!,
      objective: task.objective ?? task.task_id,
      capability_ref: task.capability_ref ?? '',
      dependencies: taskDeps(task).map(id => taskIds.get(id)).filter((id): id is string => Boolean(id)),
    })))
    setLimits({
      max_concurrency: mission.limits?.max_concurrency ?? 0,
      max_attempts_per_task: mission.limits?.max_attempts_per_task ?? 0,
    })
    setShowCreate(true)
    setShowPreflight(false)
    setFormError('')
  }

  const compareSelected = async () => {
    if (compareIds.length !== 2) return
    setCompareBusy(true)
    setCompareError('')
    const [left, right] = await Promise.all(compareIds.map(id => missions.get(id)))
    setCompareBusy(false)
    if (!left.ok || !right.ok) {
      setCompareMissions(null)
      setCompareError(`Could not load both missions: ${!left.ok ? errText(left.kind) : errText((right as {ok:false;kind:ApiErrorKind}).kind)}`)
      return
    }
    setCompareMissions([left.value, right.value])
  }

  const exportComparison = (format: 'json' | 'csv') => {
    if (!compareMissions) return
    const [left, right] = compareMissions
    const rows = [left, right].map(mission => ({
      mission_id: mission.mission_id,
      title: missionTitle(mission),
      state: mission.state,
      scope: mission.scope_type,
      created_at: mission.created_at,
      tasks: mission.tasks.map(task => ({
        task_id: task.task_id, state: task.state,
        objective: task.objective, job_id: task.job_id,
      })),
      final_result: mission.orchestration?.final_result,
    }))
    const content = format === 'json'
      ? JSON.stringify(rows, null, 2)
      : ['mission_id,title,state,scope,created_at,task_id,task_state,objective,job_id',
        ...rows.flatMap(mission => mission.tasks.map(task =>
          [mission.mission_id, mission.title, mission.state, mission.scope,
            mission.created_at ?? '', task.task_id, task.state,
            task.objective ?? '', task.job_id ?? '']
            .map(value => `"${String(value).replaceAll('"', '""')}"`).join(',')))].join('\n')
    downloadTextFile(`mission-comparison.${format}`, content,
      format === 'json' ? 'application/json' : 'text/csv')
  }

  const toggleCompare = (id: string) => setCompareIds(previous => {
    if (previous.includes(id)) return previous.filter(value => value !== id)
    return previous.length < 2 ? [...previous, id] : [previous[1], id]
  })

  const projectName = useMemo(() => {
    const m = new Map((projects ?? []).map((p: any) => [p.id, p.name]))
    return (id: string | null) => (id ? (m.get(id) ?? id.slice(0, 8)) : 'Personal')
  }, [projects])

  const taskDeps = (t: MissionDetail['tasks'][number]) => t.dependencies ?? []
  const visibleItems = useMemo(() => {
    const query = missionSearch.trim().toLocaleLowerCase()
    return items.filter(item => !query ||
      [item.title, item.objective, item.mission_id]
        .some(value => value?.toLocaleLowerCase().includes(query)))
      .sort((left, right) => {
        if (missionSort === 'title') return missionTitle(left).localeCompare(missionTitle(right))
        if (missionSort === 'progress') return (missionProgress(right).pct ?? -1) -
          (missionProgress(left).pct ?? -1)
        const leftTime = Date.parse(missionSort === 'created'
          ? left.created_at ?? '' : left.updated_at ?? left.created_at ?? '')
        const rightTime = Date.parse(missionSort === 'created'
          ? right.created_at ?? '' : right.updated_at ?? right.created_at ?? '')
        return (Number.isFinite(rightTime) ? rightTime : 0) -
          (Number.isFinite(leftTime) ? leftTime : 0)
      })
  }, [items, missionSearch, missionSort])
  const statusCounts = useMemo(() => items.reduce<Record<string, number>>((acc, item) => {
    acc[item.state] = (acc[item.state] ?? 0) + 1
    return acc
  }, {}), [items])
  const usableCapability = capOptions.some(c => c.available)
  const anyTaskCapability = draftTasks.some(task =>
    capOptions.some(capability => capability.ref === task.capability_ref && capability.available))
  const canLaunch = usableCapability &&
    (Boolean(form.capabilityRef && capOptions.some(c =>
      c.ref === form.capabilityRef && c.available)) || anyTaskCapability) &&
    !capsLoading && !capsError &&
    !validationMessage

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
          <div className="src-filter-row mission-form-heading">
            <h3 className="panel-title-sm">Create mission</h3>
            <select className="input" value={templateId}
              aria-label="Load saved mission template"
              onChange={e => loadTemplate(e.target.value)}>
              <option value="">Load a saved template…</option>
              {templates.map(template => <option key={template.id} value={template.id}>{template.name}</option>)}
            </select>
          </div>
          <div className="src-register">
            <input className="input" maxLength={300} placeholder="Title (optional)" value={form.title}
              onChange={e => setForm(f => ({ ...f, title: e.target.value }))} />
            <textarea className="input" rows={2} maxLength={8000}
              placeholder="Objective — what should this mission accomplish? *"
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
            {capsLoading && <div className="notice">Loading execution capabilities…</div>}
            {capsError && <div className="notice error">
              Capability discovery failed: {capsError}
              <button className="link-btn" onClick={() => void loadCapabilities()}>Retry</button>
            </div>}
            {implementationMissing.length > 0 && (
              <div className="notice">
                These registered profiles are not launchable because no production implementation is wired yet: {implementationMissing.map(c => c.agent_type).join(', ')}. They stay out of the launch picker until their execution adapters are shipped.
              </div>)}
            {caps && capOptions.every(c => !c.available) && (
              <div className="notice error">
                No runnable capability is currently available, so launch is disabled. Register a healthy agent for a supported profile, then retry.
              </div>)}
            {agentsLoading && <div className="muted">Checking registered agents…</div>}
            {agentsError && <div className="notice error">
              Agent discovery failed: {agentsError}
              <button className="link-btn" onClick={() => void loadAgents()}>Retry</button>
            </div>}
            <h4 className="panel-title-sm">Task plan</h4>
            {draftTasks.map((t, i) => (
              <div key={t.id} className="mission-draft-task">
                <input className="input" style={{ width: '9rem' }} maxLength={120} placeholder="task-id"
                  value={t.id} onChange={e => setTask(i, { id: e.target.value })} />
                <input className="input" style={{ flex: 1, minWidth: '12rem' }}
                  maxLength={4000} placeholder="Task objective *" value={t.objective}
                  onChange={e => setTask(i, { objective: e.target.value })} />
                <select className="input" value={t.capability_ref}
                  onChange={e => setTask(i, { capability_ref: e.target.value })}>
                  <option value="">mission default</option>
                  {capOptions.filter(c => c.available).map(c => (
                    <option key={c.ref} value={c.ref}>{c.agent_type}</option>))}
                </select>
                <fieldset className="mission-dependency-picker">
                  <legend>Depends on</legend>
                  {draftTasks.filter(candidate => candidate.id !== t.id).map(candidate =>
                    <label key={candidate.id}>
                      <input type="checkbox" checked={t.dependencies.includes(candidate.id)}
                        onChange={e => setTask(i, { dependencies: e.target.checked
                          ? [...t.dependencies, candidate.id]
                          : t.dependencies.filter(id => id !== candidate.id) })} />
                      {candidate.id}
                    </label>)}
                  {draftTasks.length === 1 && <span className="muted">No other tasks</span>}
                </fieldset>
                {draftTasks.length > 1 && (
                  <button className="icon-btn" title="Remove task"
                    onClick={() => setDraftTasks(ts => ts.filter((_, j) => j !== i)
                      .map(task => ({ ...task,
                        dependencies: task.dependencies.filter(id => id !== t.id) })))}>×</button>)}
              </div>
            ))}
            <button className="btn" onClick={() =>
              setDraftTasks(ts => [...ts, { id: nextTaskId(ts.map(task => task.id)),
                objective: '', capability_ref: '', dependencies: [] }])}>
              + Add task</button>
            {validationMessage && <div className="notice error" role="status">{validationMessage}</div>}
            {formError && formError !== validationMessage && <div className="notice error">{formError}</div>}
            <details className="mission-advanced-limits">
              <summary>Execution limits</summary>
              <p className="muted">Zero uses the server default. These limits are persisted with the mission.</p>
              <p className="muted">Runtime and cost budgets are not currently enforced by the mission API.</p>
              <label>Maximum parallel tasks
                <input className="input" type="number" min="0" max="12"
                  value={limits.max_concurrency}
                  onChange={e => setLimits(value => ({ ...value,
                    max_concurrency: Math.max(0, Math.min(12, Number(e.target.value) || 0)) }))} />
              </label>
              <label>Maximum attempts per task
                <input className="input" type="number" min="0" max="10"
                  value={limits.max_attempts_per_task}
                  onChange={e => setLimits(value => ({ ...value,
                    max_attempts_per_task: Math.max(0, Math.min(10, Number(e.target.value) || 0)) }))} />
              </label>
            </details>
            <div className="src-filter-row mission-template-save">
              <input className="input" value={templateName} placeholder="Template name"
                onChange={e => setTemplateName(e.target.value)} />
              <button className="btn" onClick={saveTemplate}>Save template</button>
              {templateError && <span className="notice error">{templateError}</span>}
            </div>
            <div className="src-filter-row">
              <button className="btn primary" disabled={busy || !canLaunch}
                onClick={reviewCreate}>Review &amp; launch</button>
              <button className="btn" onClick={() => { setShowCreate(false); setShowPreflight(false) }}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {showPreflight && (
        <div className="workspace-form-card mission-preflight" role="dialog"
          aria-modal="true" aria-labelledby="mission-preflight-title">
          <h3 className="panel-title-sm" id="mission-preflight-title">Review mission launch</h3>
          <p><strong>Objective:</strong> {form.objective}</p>
          <p><strong>Scope:</strong> {form.scopeType === 'project'
            ? projectName(form.projectId) : 'Personal'}</p>
          <p><strong>Capability:</strong> {form.capabilityRef
            ? capLabel(form.capabilityRef) : 'Selected per task'}</p>
          <p><strong>Task graph:</strong> {draftTasks.length} tasks; dependencies validated with no cycles.</p>
          <ol>{draftTasks.map(task => <li key={task.id}>
            <strong>{task.id}</strong>: {task.objective || 'Missing objective'}
            {task.dependencies.length > 0 && ` — waits for ${task.dependencies.join(', ')}`}
            {task.capability_ref && ` — ${capLabel(task.capability_ref)}`}
          </li>)}</ol>
          <p><strong>Execution limits:</strong> concurrency {limits.max_concurrency || 'server default'},
            {' '}attempts {limits.max_attempts_per_task || 'server default'}.</p>
          {agentsError && <div className="notice error">
            Agent inventory unavailable: {agentsError} (capability availability remains the launch authority).
            <button className="link-btn" onClick={() => void loadAgents()}>Retry</button>
          </div>}
          <p className="muted">Validation passed. Review any capability availability warnings above before creating this durable mission.</p>
          {formError && <div className="notice error">{formError}</div>}
          <div className="src-filter-row">
            <button className="btn primary" disabled={busy} onClick={() => void submitCreate()}>
              {busy ? 'Creating…' : 'Create mission'}</button>
            <button className="btn" disabled={busy} onClick={() => setShowPreflight(false)}>Back to edit</button>
          </div>
        </div>
      )}

      {(agents || agentsError) && (
        <details className="workspace-form-card" style={{ marginBottom: '0.75rem' }}>
          <summary className="panel-title-sm" style={{ cursor: 'pointer' }}>
            Agents &amp; capabilities ({agents?.agents.length ?? 0} registered, {agents?.profiles.length ?? 0} profiles)
          </summary>
          <div style={{ marginTop: '0.5rem' }}>
            {agents?.agents.map(a => (
              <div key={a.agent_id} className="muted" style={{ fontSize: '0.85rem' }}>
                {a.agent_id} — {a.profile_key} · {a.health}
              </div>
            ))}
            {agents?.profiles.map(pf => (
              <div key={pf.profile_key} className="muted" style={{ fontSize: '0.8rem' }}>
                {pf.agent_type}@{pf.profile_key.split('@').pop()} — {(pf.capabilities ?? []).join(', ') || 'no capabilities'}
              </div>
            ))}
            {agentsError && <button className="btn" onClick={() => void loadAgents()}>Retry discovery</button>}
          </div>
        </details>
      )}

      <div className="sources-grid">
        <div className="sources-list-panel">
          <div className="src-filter-row">
            <input className="input" placeholder="Search loaded missions"
              aria-label="Search missions" value={missionSearch}
              onChange={e => setMissionSearch(e.target.value)} />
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
            <select className="input" aria-label="Sort missions" value={missionSort}
              onChange={e => setMissionSort(e.target.value as typeof missionSort)}>
              <option value="updated">Recently updated</option>
              <option value="created">Recently created</option>
              <option value="title">Title</option>
              <option value="progress">Progress</option>
            </select>
            {(scopeFilter !== 'all' || stateFilter || projectFilter || missionSearch) && (
              <button className="btn" onClick={() => {
                setScopeFilter('all'); setStateFilter(''); setProjectFilter('')
                setMissionSearch('')
              }}>Clear filters</button>)}
          </div>
          <div className="mission-status-counts" aria-label="Mission status counts">
            {Object.entries(statusCounts).map(([state, count]) =>
              <span key={state} className={`badge ${stateClass(state)}`}>{state}: {count}</span>)}
            <span className="muted">{items.length}{hasMore ? '+' : ''} loaded</span>
          </div>
          {listState === 'loading' && <div className="empty-inline">Loading missions…</div>}
          {listState === 'error' && <div className="notice error">{listError}</div>}
          {listState === 'ready' && items.length === 0 && (
            <div className="empty-inline">No missions yet — create one to launch authorized work.</div>)}
          {listState === 'ready' && items.length > 0 && visibleItems.length === 0 && (
            <div className="empty-inline">
              No missions match these filters.
              <button className="link-btn" onClick={() => {
                setScopeFilter('all'); setStateFilter(''); setProjectFilter('')
                setMissionSearch('')
              }}>Clear filters</button>
            </div>)}
          <div className="src-list">
            {visibleItems.map(m => {
              const prog = missionProgress(m)
              return (
                <div className="mission-list-row" key={m.mission_id}>
                  <button className={`src-item${selectedId === m.mission_id ? ' active' : ''}`}
                    onClick={() => selectMission(m.mission_id)}>
                    <div className="src-item-title">{missionTitle(m)}</div>
                    <div className="src-meta">
                      <span className={`badge ${stateClass(m.state)}`}>{m.state}</span>
                      <span>{projectName(m.project_id)}</span>
                      <span>{['succeeded', 'failed', 'cancelled', 'pending', 'blocked', 'running']
                        .map(state => `${state} ${m.task_counts[state] ?? 0}`).join(' · ')}</span>
                      <span>{fmtTime(m.updated_at ?? m.created_at)}</span>
                    </div>
                    <div className="mission-progress-track" role="progressbar"
                      aria-valuenow={prog.pct ?? 0} aria-valuemin={0} aria-valuemax={100}>
                      <span style={{ width: `${prog.pct ?? 0}%` }} />
                    </div>
                  </button>
                  <label className="mission-compare-check">
                    <input type="checkbox" checked={compareIds.includes(m.mission_id)}
                      aria-label={`Select ${missionTitle(m)} for comparison`}
                      onChange={() => toggleCompare(m.mission_id)} />
                    Compare
                  </label>
                </div>
              )
            })}
          </div>
          {hasMore && <button className="btn" disabled={loadingMore}
            onClick={() => nextCursor && void loadList(nextCursor, true)}>
            {loadingMore ? 'Loading…' : 'Load more missions'}
          </button>}
          {listError && listState === 'ready' && <div className="notice error">
            More missions could not be loaded: {listError}
          </div>}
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
              <div className="muted">
                Last updated: {lastUpdated ? new Date(lastUpdated).toLocaleTimeString() : 'not yet refreshed'}
              </div>
              {(stale || pollError) && <div className="notice error">
                Showing last known state. {pollError || 'Refresh failed.'}
                <button className="link-btn" onClick={() => void loadDetail(selectedId, true)}>Retry now</button>
              </div>}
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
              <div className="src-filter-row mission-rerun-actions">
                <button className="btn" onClick={() => void prepareRerun(detail)}>Run again as a copy</button>
                <button className="btn" onClick={async () => {
                  const copied = await copyText(detail.mission_id)
                  setNotice(copied ? 'Mission ID copied.' : 'Could not copy mission ID.')
                }}>Copy mission ID</button>
              </div>
              <div className="mission-result-summary">
                <h4 className="panel-title-sm">Mission result</h4>
                {detail.orchestration?.final_result?.answer
                  ? <p>{detail.orchestration.final_result.answer}</p>
                  : <p className="muted">No final result is available yet.</p>}
              </div>
              <h4 className="panel-title-sm">Tasks ({detail.tasks.length})</h4>
              <div className="mission-outcome-counts">
                {['succeeded', 'failed', 'cancelled', 'pending', 'blocked', 'running'].map(state =>
                  <span key={state} className={`badge ${stateClass(state)}`}>
                    {state}: {detail.counts?.[state] ?? detail.task_counts[state] ?? 0}
                  </span>)}
              </div>
              <MissionDag tasks={detail.tasks} />
              <div className="workspace-record-list">
                {detail.tasks.map(t => (
                  <div key={t.task_id} className="record-card">
                    <div className="src-meta">
                      <span className={`badge ${stateClass(t.state)}`}>{t.state}</span>
                      <span className="mono">{t.task_id}</span>
                      <span className="muted">{t.kind}</span>
                      {typeof t.attempts === 'number' && <span className="muted">
                        attempt {t.attempts}{typeof t.max_attempts === 'number' ? ` / ${t.max_attempts}` : ''}
                      </span>}
                    </div>
                    {t.objective && <p>{t.objective}</p>}
                    {taskDeps(t).length > 0 && (
                      <div className="muted">depends on: {taskDeps(t).join(', ')}</div>)}
                    {t.job_id && <div className="src-meta">
                      <span className="muted mono">job {t.job_id}</span>
                      <button className="link-btn" onClick={async () => {
                        const copied = await copyText(t.job_id!)
                        setNotice(copied ? 'Job ID copied.' : 'Could not copy job ID.')
                      }}>Copy job ID</button>
                      <button className="link-btn" onClick={() => void loadTaskDetail(t.task_id)}>
                        {expandedTask === t.task_id ? 'Refresh task details' : 'Inspect output'}
                      </button>
                    </div>}
                    {expandedTask === t.task_id && (
                      <div className="mission-task-output">
                        {taskDetailError[t.task_id] && <div className="notice error">
                          {taskDetailError[t.task_id]}
                          <button className="link-btn" onClick={() => void loadTaskDetail(t.task_id)}>Retry</button>
                        </div>}
                        {taskDetails[t.task_id] && <>
                          <div className="src-meta">
                            <span>{taskDetails[t.task_id].job_status ?? taskDetails[t.task_id].state}</span>
                            <span>Attempts: {taskDetails[t.task_id].attempts ?? '—'}</span>
                            <span>Stage: {taskDetails[t.task_id].stage ?? '—'}</span>
                            <span>Created: {fmtTime(String(taskDetails[t.task_id].created_at ?? ''))}</span>
                            <span>Updated: {fmtTime(String(taskDetails[t.task_id].job_updated_at ??
                              taskDetails[t.task_id].updated_at ?? ''))}</span>
                          </div>
                          {taskDetails[t.task_id].error && <div className="notice error">
                            {taskDetails[t.task_id].error}
                          </div>}
                          <div className="src-filter-row">
                            <strong>Task output</strong>
                            <button className="link-btn" onClick={async () => {
                              const copied = await copyText(JSON.stringify(taskDetails[t.task_id].output ?? null, null, 2))
                              setNotice(copied ? 'Task output copied.' : 'Could not copy task output.')
                            }}>Copy output</button>
                            <button className="link-btn" onClick={() =>
                              downloadTextFile(`task-${t.task_id}.json`,
                                JSON.stringify(taskDetails[t.task_id].output ?? null, null, 2),
                                'application/json')}>Download output</button>
                          </div>
                          <pre className="mission-output">{JSON.stringify(taskDetails[t.task_id].output ?? null, null, 2)}</pre>
                        </>}
                      </div>
                    )}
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
      <section className="workspace-form-card mission-compare-panel">
        <div className="src-filter-row">
          <div>
            <h3 className="panel-title-sm">Compare missions</h3>
            <p className="muted">Select two loaded missions to compare scope, outcomes, task states, and final results.</p>
          </div>
          <button className="btn primary" disabled={compareIds.length !== 2 || compareBusy}
            onClick={() => void compareSelected()}>
            {compareBusy ? 'Loading…' : `Compare ${compareIds.length}/2`}
          </button>
        </div>
        {compareError && <div className="notice error">{compareError}</div>}
        {compareMissions && <div className="mission-compare-results">
          <div className="src-filter-row">
            <button className="btn" onClick={() => exportComparison('json')}>Export JSON</button>
            <button className="btn" onClick={() => exportComparison('csv')}>Export CSV</button>
          </div>
          {compareMissions.map(mission => <article key={mission.mission_id} className="mission-compare-column">
            <h4>{missionTitle(mission)}</h4>
            <dl>
              <dt>State</dt><dd>{mission.state}</dd>
              <dt>Scope</dt><dd>{mission.scope_type === 'project'
                ? projectName(mission.project_id) : 'Personal'}</dd>
              <dt>Created</dt><dd>{fmtTime(mission.created_at)}</dd>
              <dt>Objective</dt><dd>{mission.objective || '—'}</dd>
              <dt>Final result</dt><dd>{mission.orchestration?.final_result?.answer || 'Not available'}</dd>
            </dl>
            <div className="workspace-record-list">
              {mission.tasks.map(task => <div key={task.task_id} className="record-card">
                <strong>{task.task_id}</strong>
                <span className={`badge ${stateClass(task.state)}`}>{task.state}</span>
                <p>{task.objective || 'Objective unavailable'}</p>
                {task.last_error && <div className="notice error">{task.last_error}</div>}
              </div>)}
            </div>
          </article>)}
        </div>}
        <p className="muted mission-capability-note">
          Mission-scoped audit events, durable schedules/event triggers, assigned reviewers, and configurable approval gates are not exposed by the current API; this page does not simulate them in browser-only state.
        </p>
      </section>
    </div>
  )
}

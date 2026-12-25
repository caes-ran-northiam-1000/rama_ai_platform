// Prompt 10 — execution mission workbench domain seam.
// Typed wrappers over api.missions using the shared callApi/ApiResult
// error contract (same pattern as lib/intake/intake.ts).
import { api } from '../api/client'
import { callApi, type ApiResult } from '../api/result'

export type MissionState =
  | 'queued' | 'running' | 'succeeded' | 'failed'
  | 'partially_succeeded' | 'cancelled' | 'blocked'

export const NONTERMINAL_MISSION_STATES: ReadonlySet<string> =
  new Set(['queued', 'running'])

export interface MissionTask {
  task_id: string
  objective?: string
  capability_ref?: string
  kind: string
  state: string
  job_id: string | null
  fingerprint?: string
  last_error?: string | null
  agent_id?: string | null
  delegation?: {
    delegation_id?: string
    parent_task_id?: string
    delegation_depth?: number
  } | null
  handoff?: {
    handoff_id?: string | null
    status?: string | null
    summary?: string | null
    count?: number
    review?: {
      decision?: string | null
      reason?: string | null
      decided_at?: string | null
    } | null
  } | null
  dependencies: string[]
  created_at?: number | string | null
  updated_at?: number | string | null
  attempts?: number | null
  max_attempts?: number | null
  job_status?: string
  output?: unknown
  progress?: number | null
  stage?: string | null
}

export interface MissionSummary {
  mission_id: string
  run_id?: string
  title: string | null
  objective: string | null
  scope?: string
  scope_type: 'personal' | 'project' | string
  project_id: string | null
  state: MissionState | string
  owner_user_id?: string | null
  created_by?: string | null
  created_at?: string | null
  updated_at?: string | null
  task_counts: Record<string, number>
}

export interface MissionDetail extends MissionSummary {
  actor?: unknown
  counts?: Record<string, number>
  tasks: MissionTask[]
  orchestration?: {
    objective?: string
    round?: number
    status?: string
    completion_criteria?: string[]
    final_result?: { answer?: string; reason?: string } | null
  } | null
  limits?: { max_concurrency?: number; max_attempts_per_task?: number }
}

export interface MissionListResponse {
  items: MissionSummary[]
  next_cursor: string | null
  has_more?: boolean
}

export interface MissionTaskDetail {
  task_id: string
  job_id?: string | null
  state: string
  job_status?: string
  attempts?: number | null
  max_attempts?: number | null
  created_at?: number | string | null
  job_updated_at?: number | string | null
  updated_at?: string | null
  stage?: string | null
  progress?: number | null
  output?: unknown
  error?: string | null
}

export interface CapabilityItem {
  ref: string
  agent_type: string
  version: string
  description: string
  capabilities: string[]
  available: boolean
  availability_reason?: 'no_available_agent' | 'implementation_missing' | null
}

export interface MissionCreateInput {
  title: string
  objective: string
  scope: { type: 'personal' } | { type: 'project'; project_id: string }
  capability_ref?: string
  limits?: { max_concurrency: number; max_attempts_per_task: number }
  tasks: Array<{
    id: string
    objective: string
    capability_ref?: string
    dependencies: string[]
  }>
}

const str = (v: unknown): string => (typeof v === 'string' ? v : '')
const strOrNull = (v: unknown): string | null =>
  typeof v === 'string' && v ? v : null

function normHandoff(raw: unknown): MissionTask['handoff'] {
  if (!raw || typeof raw !== 'object') return null
  const h = raw as Record<string, unknown>
  const rv = h.review && typeof h.review === 'object'
    ? h.review as Record<string, unknown> : null
  return {
    handoff_id: strOrNull(h.handoff_id),
    status: strOrNull(h.status),
    summary: strOrNull(h.summary),
    count: typeof h.count === 'number' ? h.count : undefined,
    review: rv ? {
      decision: strOrNull(rv.decision),
      reason: strOrNull(rv.reason),
      decided_at: strOrNull(rv.decided_at),
    } : null,
  }
}

function normTask(t: Record<string, unknown>): MissionTask {
  return {
    task_id: str(t.task_id ?? t.id),
    objective: str(t.objective) || undefined,
    capability_ref: str(t.capability_ref) || undefined,
    kind: str(t.kind) || 'task',
    state: str(t.state) || 'pending',
    job_id: strOrNull(t.job_id),
    last_error: strOrNull(t.last_error),
    agent_id: strOrNull(t.agent_id),
    delegation: (t.delegation && typeof t.delegation === 'object'
      ? t.delegation as MissionTask['delegation'] : null),
    handoff: normHandoff(t.handoff),
    fingerprint: strOrNull(t.fingerprint) ?? undefined,
    dependencies: Array.isArray(t.dependencies)
      ? t.dependencies.map(String) : [],
  }
}

export function normMissionSummary(raw: Record<string, unknown>): MissionSummary {
  const counts = (raw.task_counts ?? raw.counts ?? {}) as Record<string, unknown>
  return {
    mission_id: str(raw.mission_id ?? raw.id),
    run_id: strOrNull(raw.run_id) ?? undefined,
    title: strOrNull(raw.title),
    objective: strOrNull(raw.objective),
    scope: strOrNull(raw.scope) ?? undefined,
    scope_type: str(raw.scope_type) || 'personal',
    project_id: strOrNull(raw.project_id),
    state: str(raw.state) || 'queued',
    owner_user_id: strOrNull(raw.owner_user_id),
    created_by: strOrNull(raw.created_by),
    created_at: strOrNull(raw.created_at),
    updated_at: strOrNull(raw.updated_at),
    task_counts: Object.fromEntries(
      Object.entries(counts).map(([k, v]) => [k, Number(v) || 0])),
  }
}

export function normMissionDetail(raw: Record<string, unknown>): MissionDetail {
  const base = normMissionSummary(raw)
  const tasks = Array.isArray(raw.tasks)
    ? raw.tasks.map(t => normTask(t as Record<string, unknown>)) : []
  return {
    ...base,
    actor: raw.actor,
    counts: raw.counts as Record<string, number> | undefined,
    tasks,
    orchestration: (raw.orchestration as MissionDetail['orchestration']) ?? null,
    limits: raw.limits as MissionDetail['limits'],
  }
}

function unwrap<T>(r: ApiResult<Record<string, unknown>>, map: (d: Record<string, unknown>) => T): ApiResult<T> {
  return r.ok ? { ok: true, value: map(r.value) } : r
}

export const missions = {
  list: async (params?: { scope?: string; state?: string; project_id?: string;
      limit?: number; cursor?: string }): Promise<ApiResult<MissionListResponse>> =>
    callApi(() => api.missions.list(params)).then(r =>
      unwrap(r, d => ({
        items: (Array.isArray(d.items) ? d.items : [])
          .map(i => normMissionSummary(i as Record<string, unknown>)),
        next_cursor: strOrNull(d.next_cursor),
        has_more: Boolean(d.has_more),
      }))),

  capabilities: (): Promise<ApiResult<CapabilityItem[]>> =>
    callApi(() => api.missions.capabilities()).then(r =>
      unwrap(r, d => (Array.isArray(d.items) ? d.items : []).map(i => {
        const it = i as Record<string, unknown>
        return {
          ref: str(it.ref),
          agent_type: str(it.agent_type),
          version: str(it.version),
          description: str(it.description),
          capabilities: Array.isArray(it.capabilities)
            ? it.capabilities.map(String) : [],
          available: Boolean(it.available),
        }
      }))),

  create: (input: MissionCreateInput): Promise<ApiResult<MissionDetail>> =>
    callApi(() => api.missions.create({
      title: input.title,
      objective: input.objective,
      scope: input.scope,
      capability_ref: input.capability_ref,
      tasks: input.tasks,
      limits: input.limits,
    })).then(r => unwrap(r, normMissionDetail)),

  get: (id: string): Promise<ApiResult<MissionDetail>> =>
    callApi(() => api.missions.get(id)).then(r => unwrap(r, normMissionDetail)),

  getTask: (id: string, taskId: string): Promise<ApiResult<MissionTaskDetail>> =>
    callApi(() => api.missions.getTask(id, taskId)).then(r =>
      unwrap(r, body => body.task as MissionTaskDetail)),

  advance: (id: string): Promise<ApiResult<MissionDetail>> =>
    callApi(() => api.missions.advance(id)).then(r => unwrap(r, normMissionDetail)),

  cancel: (id: string): Promise<ApiResult<Record<string, unknown>>> =>
    callApi(() => api.missions.cancel(id)),

  reviewHandoff: (id: string, handoffId: string,
      decision: 'accept' | 'reject', reason?: string):
      Promise<ApiResult<Record<string, unknown>>> =>
    callApi(() => api.missions.reviewHandoff(
      id, handoffId, decision, reason)),
}

export function missionTitle(m: MissionSummary | MissionDetail): string {
  return m.title || m.objective?.slice(0, 80) || m.mission_id
}

export function missionProgress(m: MissionSummary | MissionDetail): {
  done: number; total: number; pct: number | null
} {
  const counts: Record<string, number> =
    ('tasks' in m ? {} : {}) as Record<string, number>
  const c: Record<string, number> = m.task_counts ?? {}
  const total = Object.values(c).reduce((a: number, b) => a + (Number(b) || 0), 0)
  const done = (c.succeeded ?? 0) + (c.failed ?? 0) + (c.cancelled ?? 0)
  void counts
  return { done, total, pct: total ? Math.round((done / total) * 100) : null }
}

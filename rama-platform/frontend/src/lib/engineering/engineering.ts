// V5 Engineering slice — typed wrappers over /api/v5/eng/* using the
// shared callApi/ApiResult error contract (same pattern as lib/shelf).
// Flag-gated server-side (v5.eng_workspace → 404 while off); every call
// surfaces the real backend status — no mock states.
import { ramaRequest } from '../api/ramaAdapter'
import { callApi, type ApiResult } from '../api/result'

// ------------------------------------------------------------------ types

export interface EngRepo {
  id: string
  name: string
  path: string
  owner_id: string
  is_git: boolean
  head_commit: string | null
  created_at: string
  /** persisted intel snapshot (parsed server-side) */
  last_intel?: EngRepoIntel | null
  intel_at?: string | null
  enabled: boolean
}

export interface EngIntelEntryPoint {
  path: string
  language: string
  kind: string
  evidence: string
}

export interface EngRepoIntel {
  root: string
  generated_at: string
  is_git?: boolean
  head_commit?: string | null
  branch?: string | null
  dirty?: boolean
  files_scanned: number
  dirs_skipped?: number
  walk_capped?: boolean
  tree_truncated?: boolean
  file_tree: string[]
  language_stats: Record<string, { files: number; bytes: number }>
  entry_points: EngIntelEntryPoint[]
  /** present only on error results (endpoint maps to 422) */
  error?: string
}

export interface EngIntelResult {
  repo_id: string
  intel: EngRepoIntel
  cache: Record<string, unknown>
}

/** Review lifecycle: proposed → in_review → approved|rejected|withdrawn */
export type EngPatchState =
  | 'proposed' | 'in_review' | 'approved' | 'rejected' | 'withdrawn'
  | string

/** Apply axis (independent of review state):
 *  none → pending_approval → verified → promote_pending → applied
 *  failures land on 'failed'. */
export type EngApplyState =
  | 'none' | 'pending_approval' | 'verified' | 'promote_pending'
  | 'applied' | 'failed'
  | string

export interface EngApplyResult {
  ok?: boolean
  stage?: string
  error?: string | null
  stdout?: string
  [key: string]: unknown
}

export interface EngPatch {
  id: string
  repo_id: string
  repo_path: string
  base_commit: string | null
  title: string | null
  files_changed: string[]
  diff_sha256: string
  diff: string
  rationale: string | null
  verification_plan: string[]
  state: EngPatchState
  workspace_id: string | null
  reviewed_by: string | null
  reviewed_at: string | null
  review_note: string | null
  apply_approval_id: string | null
  apply_state: EngApplyState
  apply_result?: EngApplyResult | null
  applied_by: string | null
  applied_at: string | null
  created_by: string
  created_at: string
  updated_at: string
  version: number
  /** present on request_apply/request_promote responses */
  approval?: Record<string, unknown>
}

export interface EngPatchCreateInput {
  files_changed: string[]
  diff: string
  title?: string
  rationale?: string
  verification_plan?: string[]
  base_commit?: string
  workspace_id?: string
}

export interface EngTestRun {
  id: string
  patch_id: string
  command: string
  argv: string[]
  cwd: string
  exec_mode: string
  patch_state?: string
  apply_state?: string
  base_commit?: string | null
  diff_sha256?: string
  exit_code: number | null
  duration_ms: number
  timed_out: boolean
  truncated: boolean
  error: string | null
  stdout_sha256: string
  stdout_bytes: number
  stderr_sha256: string
  stderr_bytes: number
  created_by?: string
  created_at?: string
}

export interface EngTestManifest {
  patch_id: string
  cwd: string
  exec_mode: string
  runs: EngTestRun[]
  catalog: string[]
  schema_version: string
}

/** v4 approval row (shape owned by v4 approval service — read
 *  defensively). */
export interface EngApproval {
  id: string
  action_type?: string
  status?: string
  state?: string
  decision?: string
  decided_by?: string
  decided_at?: string
  expires_at?: string | null
  [key: string]: unknown
}

// ------------------------------------------------------------------ helpers

const BASE = '/api/v5/eng'
const enc = encodeURIComponent

function list<T>(r: ApiResult<Record<string, unknown>>, key: string):
    ApiResult<{ items: T[]; schema_version: string }> {
  return r.ok
    ? { ok: true, value: {
        items: (Array.isArray(r.value[key]) ? r.value[key] : [])
          .map(i => i as unknown as T),
        schema_version: String(r.value.schema_version ?? ''),
      } }
    : r
}

function unwrap<T>(key: string) {
  return (r: ApiResult<Record<string, unknown>>): ApiResult<T> =>
    r.ok ? { ok: true, value: r.value[key] as unknown as T } : r
}

const unwrapRepo = unwrap<EngRepo>('repo')
const unwrapPatch = unwrap<EngPatch>('patch')

// ------------------------------------------------------------------ client

export const engineering = {
  // ------------------------------------------------------------ repos
  listRepos: async (): Promise<ApiResult<{ items: EngRepo[]; schema_version: string }>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/repos`))
      .then(r => list<EngRepo>(r, 'items')),

  registerRepo: async (path: string, name?: string):
      Promise<ApiResult<EngRepo>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/repos`, {
      method: 'POST',
      body: { path, ...(name ? { name } : {}) },
    })).then(unwrapRepo),

  getRepo: async (repoId: string): Promise<ApiResult<EngRepo>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/repos/${enc(repoId)}`)).then(unwrapRepo),

  repoIntel: async (repoId: string, refresh = false):
      Promise<ApiResult<EngIntelResult>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/repos/${enc(repoId)}/intel${refresh ? '?refresh=true' : ''}`))
      .then(r => r.ok
        ? { ok: true as const, value: {
            repo_id: String(r.value.repo_id ?? ''),
            intel: r.value.intel as unknown as EngRepoIntel,
            cache: (r.value.cache ?? {}) as Record<string, unknown>,
          } }
        : r),

  // ----------------------------------------------------------- patches
  createPatch: async (repoId: string, input: EngPatchCreateInput):
      Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/repos/${enc(repoId)}/patches`, {
        method: 'POST', body: input,
      })).then(unwrapPatch),

  listPatches: async (params?: { repo_id?: string; state?: string }):
      Promise<ApiResult<{ items: EngPatch[]; schema_version: string }>> => {
    const qs = new URLSearchParams()
    if (params?.repo_id) qs.set('repo_id', params.repo_id)
    if (params?.state) qs.set('state', params.state)
    const s = qs.toString()
    const path = s ? `${BASE}/patches?${s}` : `${BASE}/patches`
    return callApi(() => ramaRequest<Record<string, unknown>>(path))
      .then(r => list<EngPatch>(r, 'items'))
  },

  getPatch: async (patchId: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}`)).then(unwrapPatch),

  submitForReview: async (patchId: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/submit`, { method: 'POST' }))
      .then(unwrapPatch),

  reviewPatch: async (patchId: string,
      decision: 'approve' | 'reject', note?: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/review`, {
        method: 'POST',
        body: { decision, ...(note ? { note } : {}) },
      })).then(unwrapPatch),

  withdrawPatch: async (patchId: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/withdraw`, { method: 'POST' }))
      .then(unwrapPatch),

  requestApply: async (patchId: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/request-apply`, { method: 'POST' }))
      .then(unwrapPatch),

  applyPatch: async (patchId: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/apply`, { method: 'POST' }))
      .then(unwrapPatch),

  requestPromote: async (patchId: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/request-promote`, { method: 'POST' }))
      .then(unwrapPatch),

  promotePatch: async (patchId: string): Promise<ApiResult<EngPatch>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/promote`, { method: 'POST' }))
      .then(unwrapPatch),

  runTests: async (patchId: string):
      Promise<ApiResult<EngTestManifest>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/patches/${enc(patchId)}/run-tests`, { method: 'POST' }))
      .then(r => {
        if (!r.ok) return r
        const result = (r.value.result ?? {}) as Record<string, unknown>
        return { ok: true as const, value: {
          patch_id: String(result.patch_id ?? ''),
          cwd: String(result.cwd ?? ''),
          exec_mode: String(result.exec_mode ?? ''),
          runs: (Array.isArray(result.runs) ? result.runs : [])
            .map(x => x as unknown as EngTestRun),
          catalog: (Array.isArray(result.catalog) ? result.catalog : [])
            .map(x => String(x)),
          schema_version: String(r.value.schema_version ?? ''),
        } }
      }),

  // --------------------------------------------------------- approvals
  getApproval: async (approvalId: string): Promise<ApiResult<EngApproval>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/approvals/${enc(approvalId)}`))
      .then(r => r.ok
        ? { ok: true as const,
            value: r.value.approval as unknown as EngApproval }
        : r),

  decideApproval: async (approvalId: string,
      decision: 'approve' | 'deny', note?: string):
      Promise<ApiResult<EngApproval>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/approvals/${enc(approvalId)}/decide`, {
        method: 'POST',
        body: { decision, ...(note ? { note } : {}) },
      }))
      .then(r => r.ok
        ? { ok: true as const,
            value: r.value.approval as unknown as EngApproval }
        : r),
}

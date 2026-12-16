// Final monolith Phase 3 — V5 Compute domain seam.
// Typed wrappers over /api/v5/compute/* using the shared
// callApi/ApiResult error contract (same pattern as lib/missions +
// lib/shelf). Flag-gated server-side (v5.data_compute → 404 while off);
// every call surfaces the real backend status — no mock states.
//
// Contract notes (backend/rama_server/routers/v5_compute.py):
//   GET  /ops                  op catalog (allowlist + arg shapes)
//   POST /run                  submit → {result} (sync executor) OR
//                              {job, sydney_job, queued:true} (durable path)
//   GET  /runs/{result_id}     persisted ComputeResult artifact
//   GET  /api/v5/tasks/{job_id} best-effort durable-job status (admin-only
//                              server-side — members get 403/404, surfaced
//                              honestly by the caller)
//   GET/POST /datasets*        owner-scoped dataset registry
import { ramaRequest, authApi } from '../api/ramaAdapter'
import { callApi, type ApiResult } from '../api/result'

const BASE = '/api/v5/compute'
const enc = encodeURIComponent

// ------------------------------------------------------------- contracts

export type ComputeOpName = 'describe' | 'aggregate' | 'correlate' | string

export interface ComputeOpInfo {
  name: string
  summary: string
  inputs: { min?: number; max?: number }
  /** arg name → human description (from the server catalog) */
  args: Record<string, string>
}

export interface ComputeDataset {
  dataset_id: string
  name: string
  owner_id: string | null
  sha256: string
  version: string
  size_bytes: number
  row_count: number
  format: string
  blob?: string
  created_at?: number
}

export interface ComputePreview {
  dataset_id: string
  name: string
  format: string
  row_count: number
  columns: { name: string; type: string; non_empty: number; empty: number }[]
  rows: Record<string, string>[]
  sample_limit: number
  truncated: boolean
  truncated_cells: number
}

export interface ComputeInputRef {
  uri: string
  name?: string
  expected_sha256?: string
}

export interface ComputeJobSpec {
  op: ComputeOpName
  args: Record<string, unknown>
}

/** ComputationJob contract as echoed back by POST /run (queued path). */
export interface ComputeJob {
  job_id: string
  owner_id?: string | null
  input_refs?: ComputeInputRef[]
  transformation_spec?: ComputeJobSpec
  params?: Record<string, unknown>
  code_hash?: string
  status?: string
  created_at?: string
}

/** SydneyJobRuntime job row (Job.as_dict) returned on the queued path. */
export interface SydneyJobRow {
  job_id: string
  kind?: string
  status: string
  attempts?: number
  max_attempts?: number
  stage?: string | null
  progress?: number | null
  cancel_requested?: boolean
  idempotency_key?: string | null
}

export interface InputProvenance {
  uri: string
  resolved_path: string
  sha256: string
  size_bytes: number
  row_count?: number | null
  format?: string | null
  dataset_id?: string | null
}

export interface ProvenanceManifest {
  job_id: string
  status: string
  code_hash: string
  executor_version: string
  transformation_spec?: ComputeJobSpec
  params?: Record<string, unknown>
  inputs: InputProvenance[]
  env?: Record<string, unknown>
  reproducibility?: string
  created_at?: string
}

export interface ComputeResult {
  result_id: string
  job_id: string
  owner_id?: string | null
  status: string
  output: Record<string, unknown> | null
  manifest: ProvenanceManifest
  error: { code?: string; detail?: string; [k: string]: unknown } | null
  duration_ms: number
  created_at?: string
  schema_version?: string
}

/** POST /run discriminated response. */
export type ComputeRunOutcome =
  | { kind: 'result'; result: ComputeResult }
  | { kind: 'queued'; job: ComputeJob | null; sydneyJob: SydneyJobRow | null }

/** /api/v5/tasks/{id} normalized view (admin-only endpoint). */
export interface ComputeTaskView {
  job_id: string
  status: string
  state: string
  terminal: boolean
  cancelable: boolean
  result: Record<string, unknown> | null
  error: unknown
  kind?: string
}

// ------------------------------------------------------------- helpers

const str = (v: unknown): string => (typeof v === 'string' ? v : '')
const num = (v: unknown): number => (typeof v === 'number' ? v : Number(v) || 0)

function normDataset(raw: Record<string, unknown>): ComputeDataset {
  return {
    dataset_id: str(raw.dataset_id),
    name: str(raw.name) || str(raw.dataset_id),
    owner_id: typeof raw.owner_id === 'string' ? raw.owner_id : null,
    sha256: str(raw.sha256),
    version: str(raw.version),
    size_bytes: num(raw.size_bytes),
    row_count: num(raw.row_count),
    format: str(raw.format),
    blob: str(raw.blob) || undefined,
    created_at: typeof raw.created_at === 'number' ? raw.created_at : undefined,
  }
}

function normResult(raw: Record<string, unknown>): ComputeResult {
  const m = (raw.manifest ?? {}) as Record<string, unknown>
  return {
    result_id: str(raw.result_id),
    job_id: str(raw.job_id),
    owner_id: typeof raw.owner_id === 'string' ? raw.owner_id : null,
    status: str(raw.status) || 'unknown',
    output: (raw.output && typeof raw.output === 'object'
      ? raw.output as Record<string, unknown> : null),
    manifest: {
      job_id: str(m.job_id),
      status: str(m.status),
      code_hash: str(m.code_hash),
      executor_version: str(m.executor_version),
      transformation_spec: m.transformation_spec as ComputeJobSpec | undefined,
      params: (m.params && typeof m.params === 'object'
        ? m.params as Record<string, unknown> : {}),
      inputs: Array.isArray(m.inputs)
        ? (m.inputs as Record<string, unknown>[]).map(i => ({
            uri: str(i.uri),
            resolved_path: str(i.resolved_path),
            sha256: str(i.sha256),
            size_bytes: num(i.size_bytes),
            row_count: typeof i.row_count === 'number' ? i.row_count : null,
            format: typeof i.format === 'string' ? i.format : null,
            dataset_id: typeof i.dataset_id === 'string' ? i.dataset_id : null,
          }))
        : [],
      env: (m.env && typeof m.env === 'object'
        ? m.env as Record<string, unknown> : {}),
      reproducibility: str(m.reproducibility) || undefined,
      created_at: typeof m.created_at === 'string' ? m.created_at : undefined,
    },
    error: (raw.error && typeof raw.error === 'object'
      ? raw.error as ComputeResult['error'] : null),
    duration_ms: num(raw.duration_ms),
    created_at: typeof raw.created_at === 'string' ? raw.created_at : undefined,
    schema_version: str(raw.schema_version) || undefined,
  }
}

function unwrapResult(r: ApiResult<Record<string, unknown>>): ApiResult<ComputeResult> {
  return r.ok
    ? { ok: true, value: normResult((r.value.result ?? {}) as Record<string, unknown>) }
    : r
}

// ------------------------------------------------------------- client

export const compute = {
  /** GET /api/v5/compute/ops — the executable allowlist + arg shapes. */
  ops: async (): Promise<ApiResult<ComputeOpInfo[]>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/ops`)).then(r =>
      r.ok
        ? { ok: true as const,
            value: (Array.isArray(r.value.ops) ? r.value.ops : [])
              .map(o => {
                const it = o as Record<string, unknown>
                const inputs = (it.inputs ?? {}) as Record<string, unknown>
                return {
                  name: str(it.name),
                  summary: str(it.summary),
                  inputs: {
                    min: typeof inputs.min === 'number' ? inputs.min : undefined,
                    max: typeof inputs.max === 'number' ? inputs.max : undefined,
                  },
                  args: (it.args && typeof it.args === 'object'
                    ? it.args as Record<string, unknown> : {}) as Record<string, string>,
                }
              }) }
        : r),

  /** GET /api/v5/compute/datasets — caller's datasets, newest first. */
  listDatasets: async (): Promise<ApiResult<ComputeDataset[]>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/datasets`)).then(r =>
      r.ok
        ? { ok: true as const,
            value: (Array.isArray(r.value.datasets) ? r.value.datasets : [])
              .map(d => normDataset(d as Record<string, unknown>)) }
        : r),

  /** GET /api/v5/compute/datasets/{id} — owner only; foreign → 404. */
  getDataset: async (id: string): Promise<ApiResult<ComputeDataset>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/datasets/${enc(id)}`)).then(r =>
      r.ok
        ? { ok: true as const,
            value: normDataset((r.value.dataset ?? {}) as Record<string, unknown>) }
        : r),

  /** GET /api/v5/compute/datasets/{id}/preview — bounded rows + full-column validation. */
  previewDataset: async (id: string, limit = 25): Promise<ApiResult<ComputePreview>> => {
    const safeLimit = Math.max(1, Math.min(100, Math.trunc(limit) || 25))
    return callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/datasets/${enc(id)}/preview?limit=${safeLimit}`)).then(r =>
      r.ok
        ? {
            ok: true as const,
            value: {
              dataset_id: str(r.value.dataset_id),
              name: str(r.value.name),
              format: str(r.value.format),
              row_count: num(r.value.row_count),
              columns: Array.isArray(r.value.columns)
                ? (r.value.columns as Record<string, unknown>[]).map(column => ({
                    name: str(column.name),
                    type: str(column.type),
                    non_empty: num(column.non_empty),
                    empty: num(column.empty),
                  }))
                : [],
              rows: Array.isArray(r.value.rows)
                ? (r.value.rows as Record<string, unknown>[]).map(row =>
                    Object.fromEntries(Object.entries(row).map(([key, value]) => [key, str(value)])))
                : [],
              sample_limit: num(r.value.sample_limit),
              truncated: r.value.truncated === true,
              truncated_cells: num(r.value.truncated_cells),
            },
          }
        : r)
  },

  /**
   * POST /api/v5/compute/datasets — multipart upload (CSV/TSV/JSONL).
   * ramaRequest JSON-encodes bodies, so this mirrors the intake upload
   * path: raw fetch + FormData + X-CSRF-Token (token resolved via
   * /api/auth/me, same session credential the adapter uses).
   */
  registerUpload: async (file: File, name?: string):
      Promise<ApiResult<ComputeDataset>> => {
    const fd = new FormData()
    fd.append('file', file)
    if (name) fd.append('name', name)
    return callApi(async () => {
      let csrf: string | null = null
      try {
        const me = await authApi.me()
        csrf = me.csrf_token ?? null
      } catch { /* proceed without — server decides */ }
      const res = await fetch(`${BASE}/datasets`, {
        method: 'POST', credentials: 'same-origin',
        headers: {
          'X-Rama-Client': 'web',
          ...(csrf ? { 'X-CSRF-Token': csrf } : {}),
        },
        body: fd,
      })
      const data = await res.json().catch(() => ({})) as Record<string, unknown>
      if (!res.ok) {
        const detail = data?.detail
        const msg = typeof detail === 'string' ? detail
          : detail && typeof detail === 'object' && 'detail' in detail
            ? String((detail as Record<string, unknown>).detail ?? res.statusText)
            : res.statusText || `HTTP ${res.status}`
        const err = new Error(msg) as Error & { status?: number }
        err.status = res.status
        throw err
      }
      return data
    }).then(r =>
      r.ok
        ? { ok: true as const,
            value: normDataset((r.value.dataset ?? {}) as Record<string, unknown>) }
        : r)
  },

  /** POST /api/v5/compute/datasets/local — register an existing file path. */
  registerLocal: async (path: string, name?: string):
      Promise<ApiResult<ComputeDataset>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/datasets/local`, {
      method: 'POST',
      body: { path, ...(name ? { name } : {}) },
    })).then(r =>
      r.ok
        ? { ok: true as const,
            value: normDataset((r.value.dataset ?? {}) as Record<string, unknown>) }
        : r),

  /**
   * POST /api/v5/compute/run — submit a computation.
   * Sync executor → {kind:'result'}; durable runtime → {kind:'queued'}
   * with the sydney job row (poll via getTask — admin-only server-side).
   */
  run: async (op: ComputeOpName, inputs: ComputeInputRef[],
      args: Record<string, unknown> = {}, params: Record<string, unknown> = {}):
      Promise<ApiResult<ComputeRunOutcome>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/run`, {
      method: 'POST',
      body: {
        op,
        inputs: inputs.map(i => ({
          uri: i.uri,
          ...(i.name ? { name: i.name } : {}),
          ...(i.expected_sha256 ? { expected_sha256: i.expected_sha256 } : {}),
        })),
        args,
        params,
      },
    })).then(r => {
      if (!r.ok) return r
      if (r.value.result) {
        return { ok: true as const,
                 value: { kind: 'result' as const,
                          result: normResult(r.value.result as Record<string, unknown>) } }
      }
      if (r.value.queued) {
        return { ok: true as const,
                 value: { kind: 'queued' as const,
                          job: (r.value.job ?? null) as ComputeJob | null,
                          sydneyJob: (r.value.sydney_job ?? null) as SydneyJobRow | null } }
      }
      // Contract drift — surface honestly rather than guessing.
      return { ok: false as const, kind: 'server' as const,
               message: 'Unexpected run response shape from the compute API.' }
    }),

  /** GET /api/v5/compute/runs/{result_id} — persisted artifact, owner-scoped. */
  getRun: async (resultId: string): Promise<ApiResult<ComputeResult>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/runs/${enc(resultId)}`)).then(unwrapResult),

  /**
   * GET /api/v5/tasks/{job_id} — durable-job status for the queued path.
   * Admin-only server-side; non-admin callers get 403/404 which the page
   * renders as "status polling unavailable" — never faked.
   */
  getTask: async (jobId: string): Promise<ApiResult<ComputeTaskView>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `/api/v5/tasks/${enc(jobId)}`)).then(r => {
      if (!r.ok) return r
      const t = (r.value.task ?? {}) as Record<string, unknown>
      const status = str(t.status) || str(t.state) || 'unknown'
      return { ok: true as const, value: {
        job_id: str(t.job_id) || jobId,
        status,
        state: str(t.state) || status,
        terminal: Boolean(t.terminal),
        cancelable: Boolean(t.cancelable),
        result: (t.result && typeof t.result === 'object'
          ? t.result as Record<string, unknown> : null),
        error: t.error ?? null,
        kind: str(t.kind) || undefined,
      } }
    }),
}

// ------------------------------------------------------------- display helpers

export const TERMINAL_RESULT_STATES = new Set(['succeeded', 'failed', 'rejected'])

export function datasetUri(d: ComputeDataset): string {
  return `rama://dataset/${d.dataset_id}`
}

export function fmtBytes(n: number | undefined): string {
  if (n === undefined || !Number.isFinite(n)) return '—'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

export function fmtTime(ts: number | string | undefined): string {
  if (ts === undefined || ts === null || ts === '') return ''
  try {
    const d = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts)
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString()
  } catch { return '' }
}

export function shortHash(h: string | undefined, len = 12): string {
  return h ? (h.length > len ? `${h.slice(0, len)}…` : h) : '—'
}

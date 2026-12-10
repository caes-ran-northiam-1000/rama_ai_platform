// FE-03.1 — V5 intake sources domain boundary.
// Backend owns the durable source registry and lifecycle
// (/api/v5/intake/sources*). This module is the typed frontend seam —
// ApiResult classification so callers never collapse 404(feature-off)/
// 403/network into one generic failure. Distinct from
// lib/sources/sources.ts (citation-backed knowledge documents).
import { api } from '../api/client'
import { callApi, type ApiResult } from '../api/result'

export interface IntakeSource {
  source_id: string
  kind: string
  uri: string
  name: string
  owner_id?: string
  visibility?: string
  status: string
  version: number
  snapshot_count?: number
  collection_id?: string | null
  document_id?: string | null
  last_error?: string | null
  /** Backend-derived lifecycle phase: registered|captured|imported|
   *  indexed|failed — preferred over recomputing from status. */
  phase?: string
  created_at?: string
  updated_at?: string
}

export interface IntakeSnapshot {
  snapshot_id: string
  source_id: string
  version: number
  content_hash?: string | null
  bytes?: number
  method?: string
  fetched_at?: string
}

export interface IntakeActionResult {
  action?: string
  source?: IntakeSource
  snapshot?: IntakeSnapshot
  transient?: boolean
  ok?: boolean
  status?: string
  error?: string
  document_id?: string
  document_status?: string
  ingest?: Record<string, unknown>
  queued?: boolean
  job?: Record<string, unknown>
  [key: string]: unknown
}

/** Per-action result shapes — the lifecycle actions are distinct, so
 *  their results are too (browse/inspect probes vs durable actions). */
export type BrowseResult = IntakeActionResult & { action?: 'browse' }
export type InspectResult = IntakeActionResult & { action?: 'inspect' }
export type ContentResult = IntakeActionResult & {
  action?: 'content'; text?: string; snapshot?: Record<string, unknown> }
export type CaptureResult = IntakeActionResult & {
  action?: 'capture'; provenance?: Record<string, unknown> }
export type ImportResult = IntakeActionResult & {
  action?: 'import'; collection_id?: string }
export type IndexResult = IntakeActionResult & {
  action?: 'index'; queued?: boolean; sydney_job?: Record<string, unknown> }

const unwrap = <T>(r: ApiResult<Record<string, unknown>>, pick: (b: Record<string, unknown>) => T): ApiResult<T> =>
  r.ok ? { ok: true, value: pick(r.value) } : r

export const intakeSources = {
  list: (q?: string, includeArchived?: boolean): Promise<ApiResult<IntakeSource[]>> =>
    callApi(() => api.intake.list(q, includeArchived)).then(r => unwrap(r,
      b => (b.sources as IntakeSource[]) ?? [])),

  /** Soft-hide/show — snapshots and the imported document are kept. */
  archive: (id: string, archived: boolean): Promise<ApiResult<IntakeSource>> =>
    callApi(() => api.intake.archive(id, archived)).then(r => unwrap(r,
      b => (b.source ?? b) as IntakeSource)),

  register: (body: { kind: string; uri: string; name?: string;
      visibility?: string }): Promise<ApiResult<IntakeSource>> =>
    callApi(() => api.intake.register(body)).then(r => unwrap(r,
      b => (b.source ?? b) as IntakeSource)),

  /** Owner-scoped display-name update (PATCH). */
  rename: (id: string, name: string): Promise<ApiResult<IntakeSource>> =>
    callApi(() => api.intake.update(id, { name })).then(r => unwrap(r,
      b => (b.source ?? b) as IntakeSource)),

  /** Extracted text of a captured snapshot (default latest) — durable
   *  evidence, never a refetch. Returns status/text/provenance. */
  content: (id: string, opts?: { snapshot_id?: string; max_chars?: number }) =>
    callApi(() => api.intake.content(id, opts)),

  get: (id: string): Promise<ApiResult<IntakeSource>> =>
    callApi(() => api.intake.get(id)).then(r => unwrap(r,
      b => (b.source ?? b) as IntakeSource)),

  remove: (id: string): Promise<ApiResult<Record<string, unknown>>> =>
    callApi(() => api.intake.remove(id)),

  snapshots: (id: string): Promise<ApiResult<IntakeSnapshot[]>> =>
    callApi(() => api.intake.snapshots(id)).then(r => unwrap(r,
      b => (b.snapshots as IntakeSnapshot[]) ?? [])),

  /** Transient reachability probe — result is NOT persisted. */
  browse: (id: string): Promise<ApiResult<BrowseResult>> =>
    callApi(() => api.intake.browse(id)),

  /** Transient extraction probe — result is NOT persisted. */
  inspect: (id: string): Promise<ApiResult<InspectResult>> =>
    callApi(() => api.intake.inspect(id)),

  /** Versioned immutable snapshot. */
  capture: (id: string): Promise<ApiResult<CaptureResult>> =>
    callApi(() => api.intake.capture(id)),

  /** Import snapshot into an explicitly selected collection. */
  importSource: (id: string, collectionId: string):
    Promise<ApiResult<ImportResult>> =>
    callApi(() => api.intake.importSource(id, collectionId)),

  /** Index the imported document; may return a queued job. */
  index: (id: string): Promise<ApiResult<IndexResult>> =>
    callApi(() => api.intake.index(id)),

  /** Multipart upload -> durable intake source (kind=local_doc). */
  upload: (file: File, opts?: { name?: string; visibility?: string }) =>
    callApi(() => api.intake.upload(file, opts)).then(r => unwrap(r,
      b => (b.source ?? b) as IntakeSource)),

  /** Unified v5 activity feed (domain events + jobs) — read-only,
   *  owner/workspace-scoped. Used to drive event-based refreshes. */
  activity: (params?: { limit?: number; source?: string }) =>
    callApi(() => api.intake.activity(params)),

  /** Knowledge collections the principal may import into. */
  collections: (): Promise<ApiResult<{ collection_id: string;
      name?: string; description?: string; documents?: number;
      chunks?: number }[]>> =>
    callApi(() => api.intake.collections()).then(r =>
      r.ok ? { ok: true, value: (r.value as unknown as
        { collection_id: string; name?: string; description?: string;
          documents?: number; chunks?: number }[]) ?? [] } : r),
}

// ---- FE-03.2 library + FE-04.1 research wrappers ----
export interface KnowledgeCollection { collection_id: string; name?: string;
  description?: string; scope?: string; owner_id?: string }
export interface KnowledgeDocument { document_id: string; name?: string;
  filename?: string; kind?: string; status?: string; collection_id?: string;
  created_at?: number; size?: number; chunks?: number }
export interface SearchResult { cite_id?: string; document_id?: string;
  document_name?: string; collection_id?: string; text?: string;
  relevance?: number; [k: string]: unknown }
/** Canonical mission identity — backend serializes `id`, older code used
 * `mission_id`. One helper, used everywhere. */
export function missionId(m: { mission_id?: string; id?: string } |
    string | null | undefined): string {
  if (typeof m === 'string') return m
  return String(m?.mission_id ?? m?.id ?? '')
}

export interface ResearchMission { mission_id: string; question?: string;
  title?: string; status?: string; project_id?: string | null; scope?: Record<string, unknown>;
  result?: Record<string, unknown>; error?: string; created_at?: string;
  updated_at?: string; [k: string]: unknown }

export const library = {
  createCollection: (name: string, description?: string) =>
    callApi(() => api.library.createCollection({ name, description,
      scope: 'personal' })),
  deleteCollection: (collectionId: string) =>
    callApi(() => api.library.deleteCollection(collectionId)),
  documents: (collectionId: string) =>
    callApi(() => api.library.documents(collectionId)),
  /** Flat document list across all visible collections — one request
   *  instead of the per-collection N+1. Rows carry collection_id. */
  allDocuments: () =>
    callApi(() => api.library.allDocuments()),
  document: (documentId: string) =>
    callApi(() => api.library.getDocument(documentId)),
  documentPreview: (documentId: string, maxChars?: number, offsetChars?: number) =>
    callApi(() => api.library.documentPreview(documentId, maxChars, offsetChars)),
  search: (query: string, collectionIds?: string[]) =>
    callApi(() => api.library.search({ query, collection_ids: collectionIds,
      limit: 10 })),
}

const normMission = (m: ResearchMission): ResearchMission =>
  ({ ...m, mission_id: missionId(m) })

export const researchMissions = {
  create: (question: string, title?: string,
      scope?: Record<string, unknown>,
      evidence_requirements?: Record<string, unknown>) =>
    callApi(() => api.research.createMission({ question, title, scope,
      evidence_requirements }))
      .then(r => r.ok
        ? { ok: true as const, value: { ...(r.value as Record<string, unknown>),
            mission: normMission((r.value as Record<string, unknown>).mission as ResearchMission) } }
        : r),
  list: (status?: string, limit = 500) =>
    callApi(() => api.research.listMissions({ status, limit }))
      .then(r => r.ok
        ? { ok: true as const, value: { ...(r.value as Record<string, unknown>),
            missions: ((r.value as Record<string, unknown>).missions as ResearchMission[] ?? [])
              .map(normMission) } }
        : r),
  get: (id: string) => callApi(() => api.research.getMission(id))
      .then(r => r.ok
        ? { ok: true as const, value: { ...(r.value as Record<string, unknown>),
            mission: normMission((r.value as Record<string, unknown>).mission as ResearchMission) } }
        : r),
  jobLink: (id: string) => callApi(() => api.research.jobLink(id)),
  setProject: (id: string, projectId: string | null) =>
    callApi(() => api.research.setProject(id, projectId)),
  run: (id: string) => callApi(() => api.research.run(id)),
  cancel: (id: string, note?: string) =>
    callApi(() => api.research.cancel(id, note)),
  approvals: (id: string, status?: string) =>
    callApi(() => api.research.approvals(id, status)),
  requestApproval: (id: string, body: {
    action: 'publish' | 'export'; purpose: string; consequence: string;
    approver_id?: string
  }) => callApi(() => api.research.requestApproval(id, body)),
  decideApproval: (id: string, decision: 'approve' | 'deny', note?: string) =>
    callApi(() => api.research.decideApproval(id, decision, note)),
}

// ---- Plan 12 — claim → evidence inspector (read-only) ----
export type EvidenceResolution =
  'resolved' | 'unresolved' | 'no_resolver' | 'invalid_urn' | string

export interface ClaimEvidenceTarget {
  kind?: string
  id?: string
  version?: number | null
  content_hash?: string | null
  display?: {
    title?: string | null
    document_id?: string | null
    citation_id?: string | null
    source_id?: string | null
    source_urn?: string | null
    collection_id?: string | null
    excerpt?: string | null
  } | null
}

export interface ClaimEvidenceLink {
  link_id?: string
  claim_id?: string
  evidence_id?: string
  evidence_kind?: string
  evidence_domain?: string
  relation?: string
  scope?: string | null
  support_kind?: string | null
  rationale?: string | null
  assessor?: string | null
  assessor_kind?: string | null
  assessment_method?: string | null
  assessment_version?: string | null
  confidence?: number | null
  locator?: Record<string, unknown>
  provenance?: Record<string, unknown>
  resolution?: EvidenceResolution
  resolution_detail?: string | null
  target?: ClaimEvidenceTarget | null
  target_id?: string | null
  target_kind?: string | null
  created_at?: string
  updated_at?: string
}

export interface ClaimLineage {
  claim: {
    claim_id: string
    text?: string
    claim_type?: string
    status?: string
    materiality?: string
    risk_level?: string | null
    origin?: string
    research_artifact_id?: string | null
    asserted_by?: string
    asserted_at?: string
    created_at?: string
  }
  links: ClaimEvidenceLink[]
  summary: {
    total: number
    resolved: number
    unresolved: number
    no_resolver: number
    invalid_urn: number
  }
  truncated: boolean
}

export interface ClaimSummary {
  claim_id: string
  text?: string
  claim_type?: string
  status?: string
  materiality?: string
  research_artifact_id?: string | null
  created_at?: string
}

export const researchEvidence = {
  /** Claims persisted for one research mission (owner-scoped server-side). */
  claimsForMission: (missionIdValue: string, limit = 100) =>
    callApi(() => api.evidence.listClaims(
      { research_artifact_id: missionIdValue, limit }))
      .then(r => r.ok
        ? { ok: true as const,
            value: ((r.value as Record<string, unknown>).claims ??
              []) as ClaimSummary[] }
        : r),

  /** Claim → evidence → resolved source, read-only and allowlisted. */
  claimLineage: (claimId: string) =>
    callApi(() => api.evidence.claimLineage(claimId))
      .then(r => r.ok
        ? { ok: true as const,
            value: r.value as unknown as ClaimLineage }
        : r),
}

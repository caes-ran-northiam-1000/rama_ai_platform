// RG-I.1.3 — Sources/knowledge domain boundary.
// Backend owns durable knowledge truth (/api/knowledge/* collections
// and documents, /api/v4/evidence annotations, scoped chat for
// source-scoped asks). This module is the typed frontend seam —
// ApiResult classification so callers never collapse 404/403/network
// into one generic failure. The v5 intake lifecycle
// (register/capture/import/index) has NO frontend consumer yet —
// it is backend/E2E surface only and is intentionally not wrapped here.
import type { Source, SourceAnnotation } from '../../types'
import { api } from '../api/client'
import { callApi, type ApiResult } from '../api/result'

export type { ApiResult }

export const knowledgeSources = {
  /** Composite: GET /api/knowledge/collections then per-collection
   *  documents (N+1 — backend has no flat documents endpoint). */
  list: (): Promise<ApiResult<Source[]>> => callApi(() => api.sources.list()),

  /** GET /api/knowledge/documents/{id} + preview; falls back to the
   *  stream-registered record for cite_id sources. */
  get: (id: string): Promise<ApiResult<Source>> => callApi(() => api.sources.get(id)),

  /** Source-scoped ask via the canonical chat stream (collection-
   *  scoped retrieval). Returns the streamed answer text. */
  ask: (sourceId: string, question: string):
    Promise<ApiResult<{ answer: string }>> =>
    callApi(() => api.sources.ask(sourceId, question)),

  /** POST /api/v4/evidence/entries — append-only annotation ledger. */
  annotate: (sourceId: string, annotation: Omit<SourceAnnotation, 'id' | 'createdAt'>):
    Promise<ApiResult<SourceAnnotation>> =>
    callApi(() => api.sources.annotate(sourceId, annotation)),
}

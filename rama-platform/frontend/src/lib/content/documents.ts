// Plan 11 RG-00 — canonical content document seam.
// Typed wrappers over api.documents using the shared callApi/ApiResult
// contract (same pattern as lib/missions/missions.ts).
import { api } from '../api/client'
import { callApi, type ApiResult } from '../api/result'

export interface ContentDocumentSummary {
  document_id: string
  title: string
  scope_type: 'personal' | 'project' | string
  project_id: string | null
  revision: number
  schema_version: string
  meta: Record<string, unknown>
  block_count: number
  created_at: number
  updated_at: number
}

export interface ContentDocument extends ContentDocumentSummary {
  blocks: Array<Record<string, unknown>>
}

export interface DocumentListResponse {
  items: ContentDocumentSummary[]
  has_more?: boolean
  next_offset?: number | null
}

export interface DocumentBlockInput {
  block_id?: string
  type: string
  schema_version?: string
  state?: string
  text?: string
  data?: Record<string, unknown>
  provenance?: Record<string, unknown>
}

const DOCS = api.documents

export const documentsApi = {
  list: (params?: { project_id?: string; limit?: number;
      offset?: number }): Promise<ApiResult<DocumentListResponse>> =>
    callApi(() => DOCS.list(params) as unknown as Promise<DocumentListResponse>),
  create: (body: { title: string; blocks?: DocumentBlockInput[];
      project_id?: string | null;
      meta?: Record<string, unknown> }):
      Promise<ApiResult<ContentDocument>> =>
    callApi(() => DOCS.create(body) as unknown as Promise<ContentDocument>),
  get: (id: string): Promise<ApiResult<ContentDocument>> =>
    callApi(() => DOCS.get(id) as unknown as Promise<ContentDocument>),
  save: (id: string, body: { title?: string;
      blocks?: DocumentBlockInput[];
      meta?: Record<string, unknown> }):
      Promise<ApiResult<ContentDocument>> =>
    callApi(() => DOCS.save(id, body) as unknown as Promise<ContentDocument>),
  remove: (id: string): Promise<ApiResult<{ deleted: boolean }>> =>
    callApi(() => DOCS.remove(id) as unknown as Promise<{ deleted: boolean }>),
  exportUrl: (id: string, format: string): string =>
    DOCS.exportUrl(id, format),
  revisions: (id: string): Promise<ApiResult<{ document_id: string;
      revisions: Array<{ revision: number; title: string;
        saved_at: number }> }>> =>
    callApi(() => DOCS.revisions(id) as unknown as Promise<{
      document_id: string;
      revisions: Array<{ revision: number; title: string;
        saved_at: number }> }>),
  getRevision: (id: string, revision: number):
      Promise<ApiResult<ContentDocument>> =>
    callApi(() => DOCS.getRevision(id, revision) as unknown as
      Promise<ContentDocument>),
  restore: (id: string, revision: number):
      Promise<ApiResult<ContentDocument>> =>
    callApi(() => DOCS.restore(id, revision) as unknown as
      Promise<ContentDocument>),
}

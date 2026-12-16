/**
 * v5 content documents (Plan 11 RG-00) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { rama } from '../http'

export const documentApi = {
  async listDocuments(params?: { project_id?: string; limit?: number;
      offset?: number }): Promise<Record<string, unknown>> {
    const q = new URLSearchParams()
    if (params?.project_id) q.set('project_id', params.project_id)
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.offset) q.set('offset', String(params.offset))
    const qs = q.toString()
    return rama(`/api/v5/documents${qs ? `?${qs}` : ''}`)
  },
  async createDocument(body: Record<string, unknown>): Promise<Record<string, unknown>> {
    return rama('/api/v5/documents', { method: 'POST', body })
  },
  async getDocument(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/documents/${encodeURIComponent(id)}`)
  },
  async saveDocument(id: string, body: Record<string, unknown>): Promise<Record<string, unknown>> {
    return rama(`/api/v5/documents/${encodeURIComponent(id)}`,
      { method: 'PUT', body })
  },
  async deleteDocument(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/documents/${encodeURIComponent(id)}`,
      { method: 'DELETE' })
  },
  documentExportUrl(id: string, format: string): string {
    return `/api/v5/documents/${encodeURIComponent(id)}/export?format=${encodeURIComponent(format)}`
  },
  async listDocumentRevisions(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/documents/${encodeURIComponent(id)}/revisions`)
  },
  async getDocumentRevision(id: string, revision: number): Promise<Record<string, unknown>> {
    return rama(`/api/v5/documents/${encodeURIComponent(id)}/revisions/${revision}`)
  },
  async restoreDocumentRevision(id: string, revision: number): Promise<Record<string, unknown>> {
    return rama(`/api/v5/documents/${encodeURIComponent(id)}/restore/${revision}`,
      { method: 'POST' })
  },

}

/**
 * knowledge library (FE-03.2) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { LONG_TIMEOUT_MS, ensureCsrf, getCsrfToken, rama, timedFetch } from '../http'

export const knowledgeApi = {
  async createCollection(body: { name: string; description?: string;
      scope?: string }): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/collections', { method: 'POST', body })
  },
  async deleteCollection(collectionId: string): Promise<Record<string, unknown>> {
    return rama(`/api/knowledge/collections/${encodeURIComponent(collectionId)}`,
      { method: 'DELETE' })
  },
  async listCollectionDocuments(collectionId: string):
      Promise<Record<string, unknown>[]> {
    return rama(`/api/knowledge/collections/${encodeURIComponent(collectionId)}/documents`)
  },
  async listKnowledgeDocuments(): Promise<Record<string, unknown>[]> {
    return rama('/api/knowledge/documents')
  },
  async getKnowledgeDocument(documentId: string): Promise<Record<string, unknown>> {
    return rama(`/api/knowledge/documents/${encodeURIComponent(documentId)}`)
  },
  async getDocumentPreview(documentId: string, maxChars?: number,
      offsetChars?: number):
      Promise<Record<string, unknown>> {
    const qs = new URLSearchParams()
    if (maxChars != null) qs.set('max_chars', String(maxChars))
    if (offsetChars != null) qs.set('offset_chars', String(offsetChars))
    const query = qs.toString()
    return rama(`/api/knowledge/documents/${encodeURIComponent(documentId)}/preview${query ? `?${query}` : ''}`)
  },
  async deleteKnowledgeDocument(documentId: string): Promise<Record<string, unknown>> {
    return rama(`/api/knowledge/documents/${encodeURIComponent(documentId)}`,
      { method: 'DELETE' })
  },
  async uploadKnowledgeDocument(collectionId: string, file: File,
      opts?: { name?: string }): Promise<Record<string, unknown>> {
    if (!getCsrfToken()) await ensureCsrf()
    const qs = new URLSearchParams()
    if (opts?.name) qs.set('name', opts.name)
    const res = await timedFetch(
      `/api/knowledge/collections/${encodeURIComponent(collectionId)}/documents?${qs}`,
      { method: 'POST', credentials: 'same-origin',
        headers: getCsrfToken() ? { 'X-CSRF-Token': getCsrfToken() ?? '' } : {},
        body: (() => { const fd = new FormData(); fd.append('file', file); return fd })() },
      LONG_TIMEOUT_MS)
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const err = new Error(String((data as Record<string, unknown>)?.detail ?? `HTTP ${res.status}`)) as Error & { status?: number }
      err.status = res.status
      throw err
    }
    return data as Record<string, unknown>
  },
  async knowledgeFormats(): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/formats')
  },
  async knowledgeStats(): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/stats')
  },
  async vectorStoreStatus(): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/vector-store/status')
  },
  async generateVectorStore(body: { knowledge_folder: string; model: string;
      dimensions: number }): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/vector-store/generate',
      { method: 'POST', body, timeoutMs: LONG_TIMEOUT_MS })
  },
  async activateVectorStore(model: string): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/vector-store/activate',
      { method: 'POST', body: { model } })
  },
  async searchActiveVectorStore(query: string): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/search',
      { method: 'POST', body: { query, limit: 10 } })
  },
  async reindexEmbeddings(): Promise<Record<string, unknown>> {
    return rama('/api/knowledge/reindex-embeddings', { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async knowledgeSearch(body: { query: string; collection_ids?: string[];
      limit?: number }): Promise<Record<string, unknown>> {
    return rama('/api/v3/knowledge/search', { method: 'POST', body })
  },
}

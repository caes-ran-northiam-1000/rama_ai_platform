/**
 * v5 intake sources (FE-03.1 Sources & Library) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { LONG_TIMEOUT_MS, ensureCsrf, getCsrfToken, rama, timedFetch } from '../http'

export const intakeApi = {
  async listIntakeSources(q?: string, includeArchived?: boolean):
      Promise<Record<string, unknown>> {
    const qs = new URLSearchParams()
    if (q?.trim()) qs.set('q', q.trim())
    if (includeArchived) qs.set('include_archived', 'true')
    const s = qs.toString()
    return rama(`/api/v5/intake/sources${s ? `?${s}` : ''}`)
  },
  async archiveIntakeSource(id: string, archived: boolean):
      Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/archive`,
      { method: 'POST', body: { archived } })
  },
  async registerIntakeSource(body: { kind: string; uri: string;
      name?: string; visibility?: string }): Promise<Record<string, unknown>> {
    return rama('/api/v5/intake/sources', { method: 'POST', body })
  },
  async updateIntakeSource(id: string, body: { name: string }):
      Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}`,
      { method: 'PATCH', body })
  },
  async intakeSourceContent(id: string, opts?: { snapshot_id?: string;
      max_chars?: number }): Promise<Record<string, unknown>> {
    const qs = new URLSearchParams()
    if (opts?.snapshot_id) qs.set('snapshot_id', opts.snapshot_id)
    if (opts?.max_chars) qs.set('max_chars', String(opts.max_chars))
    const q = qs.toString()
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/content${q ? `?${q}` : ''}`)
  },
  async getIntakeSource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}`)
  },
  async listIntakeSnapshots(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/snapshots`)
  },
  async deleteIntakeSource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}`, { method: 'DELETE' })
  },
  async browseIntakeSource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/browse`,
      { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async inspectIntakeSource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/inspect`,
      { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async captureIntakeSource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/capture`,
      { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async importIntakeSource(id: string, collectionId: string):
      Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/import`,
      { method: 'POST', body: { collection_id: collectionId }, timeoutMs: LONG_TIMEOUT_MS })
  },
  async indexIntakeSource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/intake/sources/${encodeURIComponent(id)}/index`,
      { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async uploadIntakeSource(file: File, opts?: { name?: string;
      visibility?: string }): Promise<Record<string, unknown>> {
    if (!getCsrfToken()) await ensureCsrf()
    const qs = new URLSearchParams()
    if (opts?.name) qs.set('name', opts.name)
    if (opts?.visibility) qs.set('visibility', opts.visibility)
    const res = await timedFetch(`/api/v5/intake/sources/upload?${qs}`,
      { method: 'POST', credentials: 'same-origin',
        headers: getCsrfToken() ? { 'X-CSRF-Token': getCsrfToken() ?? '' } : {},
        body: (() => { const fd = new FormData(); fd.append('file', file); return fd })() },
      LONG_TIMEOUT_MS)
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const err = new Error(String(data?.detail ?? `HTTP ${res.status}`)) as Error & { status?: number }
      err.status = res.status
      throw err
    }
    return data as Record<string, unknown>
  },
  async listKnowledgeCollections(): Promise<Record<string, unknown>[]> {
    return rama('/api/knowledge/collections')
  },
  async v5Activity(params?: { limit?: number; source?: string }):
      Promise<Record<string, unknown>> {
    const qs = new URLSearchParams()
    if (params?.limit) qs.set('limit', String(params.limit))
    if (params?.source) qs.set('source', params.source)
    const s = qs.toString()
    return rama(`/api/v5/activity${s ? `?${s}` : ''}`)
  },
  async cancelTask(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/tasks/${encodeURIComponent(id)}/cancel`,
      { method: 'POST', body: {} })
  },
  async retryTask(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/tasks/${encodeURIComponent(id)}/retry`,
      { method: 'POST', body: {} })
  },

}

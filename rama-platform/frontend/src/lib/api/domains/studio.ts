/**
 * studio resources (durable drafts; flag v5.studio_resources) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { rama } from '../http'

export const studioApi = {
  async listStudioResources(params?: { type?: string; pinned?: boolean }): Promise<Record<string, unknown>> {
    const q = new URLSearchParams()
    if (params?.type) q.set('type', params.type)
    if (params?.pinned !== undefined) q.set('pinned', String(params.pinned))
    const qs = q.toString()
    return rama(`/api/v5/studio/resources${qs ? `?${qs}` : ''}`)
  },
  async createStudioResource(body: Record<string, unknown>): Promise<Record<string, unknown>> {
    return rama('/api/v5/studio/resources', { method: 'POST', body })
  },
  async getStudioResource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/studio/resources/${encodeURIComponent(id)}`)
  },
  async updateStudioResource(id: string, body: Record<string, unknown>): Promise<Record<string, unknown>> {
    return rama(`/api/v5/studio/resources/${encodeURIComponent(id)}`, { method: 'PATCH', body })
  },
  async deleteStudioResource(id: string): Promise<void> {
    return rama(`/api/v5/studio/resources/${encodeURIComponent(id)}`, { method: 'DELETE' })
  },
  async pinStudioResource(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/studio/resources/${encodeURIComponent(id)}/pin`, { method: 'POST' })
  },

}

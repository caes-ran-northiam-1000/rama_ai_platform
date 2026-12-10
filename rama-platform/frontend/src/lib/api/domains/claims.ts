/**
 * v5 claim → evidence lineage (Plan 12 inspector) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { rama } from '../http'

export const claimApi = {
  async getClaimLineage(claimId: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/claims/${encodeURIComponent(claimId)}/lineage`)
  },
  async listClaims(params?: { research_artifact_id?: string;
      status?: string; limit?: number }): Promise<Record<string, unknown>> {
    const q = new URLSearchParams()
    if (params?.research_artifact_id) q.set('research_artifact_id', params.research_artifact_id)
    if (params?.status) q.set('status', params.status)
    if (params?.limit) q.set('limit', String(params.limit))
    const qs = q.toString()
    return rama(`/api/v5/claims${qs ? `?${qs}` : ''}`)
  },

}

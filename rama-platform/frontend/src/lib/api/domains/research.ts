/**
 * v5 research missions (FE-04.1) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { LONG_TIMEOUT_MS, rama } from '../http'

export const researchApi = {
  async createResearchMission(body: { question: string; title?: string;
      scope?: Record<string, unknown>; evidence_requirements?: Record<string, unknown>;
      project_id?: string }): Promise<Record<string, unknown>> {
    return rama('/api/v5/research/missions', { method: 'POST', body })
  },
  async listResearchMissions(params?: { status?: string; limit?: number }):
      Promise<Record<string, unknown>> {
    const q = new URLSearchParams()
    if (params?.status) q.set('status', params.status)
    if (params?.limit) q.set('limit', String(params.limit))
    const qs = q.toString()
    return rama(`/api/v5/research/missions${qs ? `?${qs}` : ''}`)
  },
  async getResearchMission(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/research/missions/${encodeURIComponent(id)}`)
  },
  async researchMissionJobLink(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/research/missions/${encodeURIComponent(id)}/job-link`)
  },
  async setResearchMissionProject(id: string, projectId: string | null): Promise<Record<string, unknown>> {
    return rama(`/api/v5/research/missions/${encodeURIComponent(id)}/project`,
      { method: 'PATCH', body: { project_id: projectId } })
  },
  async runResearchMission(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/research/missions/${encodeURIComponent(id)}/run`,
      { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async cancelResearchMission(id: string, note?: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/research/missions/${encodeURIComponent(id)}/cancel`,
      { method: 'POST', body: { note } })
  },
  async listResearchApprovals(id: string, status?: string): Promise<Record<string, unknown>> {
    const query = status ? `?status=${encodeURIComponent(status)}` : ''
    return rama(`/api/v5/research/missions/${encodeURIComponent(id)}/approvals${query}`)
  },
  async requestResearchApproval(id: string, body: {
    action: 'publish' | 'export'
    purpose: string
    consequence: string
    approver_id?: string
  }): Promise<Record<string, unknown>> {
    return rama(`/api/v5/research/missions/${encodeURIComponent(id)}/approvals`,
      { method: 'POST', body })
  },
  async decideResearchApproval(id: string, decision: 'approve' | 'deny',
      note?: string): Promise<Record<string, unknown>> {
    return rama(`/api/v4/approvals/${encodeURIComponent(id)}/decide`,
      { method: 'POST', body: { decision, note } })
  },

}

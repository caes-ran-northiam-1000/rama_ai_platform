/**
 * v5 execution missions (Prompt 10 workbench) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { rama } from '../http'

export const missionApi = {
  async listMissions(params?: { scope?: string; state?: string;
      project_id?: string; limit?: number; cursor?: string }):
      Promise<Record<string, unknown>> {
    const q = new URLSearchParams()
    if (params?.scope) q.set('scope', params.scope)
    if (params?.state) q.set('state', params.state)
    if (params?.project_id) q.set('project_id', params.project_id)
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.cursor) q.set('cursor', params.cursor)
    const qs = q.toString()
    return rama(`/api/v5/missions${qs ? `?${qs}` : ''}`)
  },
  async missionCapabilities(): Promise<Record<string, unknown>> {
    return rama('/api/v5/missions/capabilities')
  },
  async createMission(body: Record<string, unknown>): Promise<Record<string, unknown>> {
    return rama('/api/v5/missions', { method: 'POST', body })
  },
  async getMission(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/missions/${encodeURIComponent(id)}`)
  },
  async getMissionTask(id: string, taskId: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/missions/${encodeURIComponent(id)}/tasks/${encodeURIComponent(taskId)}`)
  },
  async advanceMission(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/missions/${encodeURIComponent(id)}/advance`,
      { method: 'POST', body: {} })
  },
  async cancelMission(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/missions/${encodeURIComponent(id)}/cancel`,
      { method: 'POST', body: {} })
  },
  async listMissionHandoffs(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/v5/missions/${encodeURIComponent(id)}/handoffs`)
  },
  async reviewMissionHandoff(id: string, handoffId: string,
      decision: 'accept' | 'reject', reason?: string):
      Promise<Record<string, unknown>> {
    return rama(`/api/v5/missions/${encodeURIComponent(id)}/handoffs/` +
      `${encodeURIComponent(handoffId)}/${decision}`,
      { method: 'POST', body: decision === 'reject' ? { reason } : {} })
  },

  async listAgentDiscovery(): Promise<Record<string, unknown>> {
    return rama('/api/v5/agents/discovery')
  },

}

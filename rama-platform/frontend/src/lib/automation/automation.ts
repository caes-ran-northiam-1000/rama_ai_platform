import { rama } from '../api/http'

export type AutomationWorkflow = {
  workflow_id: string
  name: string
  enabled: boolean
  definition?: Record<string, unknown>
  trigger?: Record<string, unknown>
  actions?: Array<Record<string, unknown>>
}

export const automationApi = {
  async list(): Promise<AutomationWorkflow[]> {
    const response = await rama<{ items?: AutomationWorkflow[] }>(
      '/api/v4/automation/workflows?limit=100')
    return Array.isArray(response.items) ? response.items : []
  },
  async create(definition: Record<string, unknown>): Promise<AutomationWorkflow> {
    return rama('/api/v4/automation/workflows', { method: 'POST', body: definition })
  },
  async setEnabled(id: string, enabled: boolean): Promise<AutomationWorkflow> {
    return rama(`/api/v4/automation/workflows/${encodeURIComponent(id)}/${enabled ? 'enable' : 'disable'}`,
      { method: 'POST', body: {} })
  },
  async run(id: string, payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    return rama(`/api/v4/automation/workflows/${encodeURIComponent(id)}/run`,
      { method: 'POST', body: { payload, force: true } })
  },
  async runs(id: string): Promise<Array<Record<string, unknown>>> {
    const response = await rama<{ items?: Array<Record<string, unknown>> }>(
      `/api/v4/automation/workflows/${encodeURIComponent(id)}/runs?limit=10`)
    return Array.isArray(response.items) ? response.items : []
  },
}

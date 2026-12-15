/**
 * model management (/api/models, admin) — extracted from ramaAdapter; composes on the shared HTTP layer.
 */
import { LONG_TIMEOUT_MS, rama } from '../http'

export const modelApi = {
  async modelCapabilities(): Promise<{ schema_version: string; capabilities: CapabilitySummary[]; providers: ProviderSummary[]; counts: Record<string, number> }> {
    return rama('/api/v5/capabilities')
  },
  async modelStatus(): Promise<Record<string, unknown>> {
    return rama('/api/models/status')
  },
  async modelProviderHealth(): Promise<{ providers: Array<Record<string, unknown>> }> {
    return rama('/api/models/providers/health')
  },
  async probeModelProvider(providerId: string): Promise<Record<string, unknown>> {
    return rama(`/api/models/providers/${encodeURIComponent(providerId)}/probe`, {
      method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS,
    })
  },
  async activateModel(body: { backend: string; config: Record<string, unknown>;
      save_as?: string; make_default?: boolean }): Promise<Record<string, unknown>> {
    return rama('/api/models/activate', { method: 'POST', body, timeoutMs: LONG_TIMEOUT_MS })
  },
  async activateDefaultModel(): Promise<Record<string, unknown>> {
    return rama('/api/models/default', { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async testModel(): Promise<Record<string, unknown>> {
    return rama('/api/models/test', { method: 'POST', body: {}, timeoutMs: LONG_TIMEOUT_MS })
  },
  async liveTestModel(body: { backend: string; model: string; prompt: string;
      system_instructions?: string; base_url?: string; generation?: Record<string, unknown>; timeout_seconds?: number }): Promise<Record<string, unknown>> {
    return rama('/api/models/live-test', { method: 'POST', body,
      timeoutMs: Math.max(LONG_TIMEOUT_MS, (body.timeout_seconds ?? 180) * 1000 + 5000) })
  },
  async modelProfiles(): Promise<Record<string, unknown>[]> {
    return rama('/api/models/profiles')
  },
  async modelOptions(): Promise<Array<{ profile_id: string; name: string; backend: string; model: string; loaded: boolean; health: string; locality: string; supports_images: boolean; max_images_per_request?: number | null }>> {
    return rama('/api/models/options')
  },
  async providerCredentials(): Promise<Record<string, unknown>[]> {
    return rama('/api/models/credentials')
  },
  async saveProviderCredential(body: { provider: string; api_key: string; base_url: string }): Promise<Record<string, unknown>> {
    return rama('/api/models/credentials', { method: 'PUT', body, timeoutMs: LONG_TIMEOUT_MS })
  },
  async removeProviderCredential(provider: string): Promise<Record<string, unknown>> {
    return rama(`/api/models/credentials/${encodeURIComponent(provider)}`, { method: 'DELETE' })
  },
  async discoverProviderModels(body: { provider: string; base_url: string; api_key?: string }): Promise<Record<string, unknown>[]> {
    return rama('/api/models/discover', { method: 'POST', body, timeoutMs: LONG_TIMEOUT_MS })
  },
  async activateProfile(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/models/profiles/${encodeURIComponent(id)}/activate`, { method: 'POST', body: {} })
  },
  async deleteProfile(id: string): Promise<Record<string, unknown>> {
    return rama(`/api/models/profiles/${encodeURIComponent(id)}`, { method: 'DELETE' })
  },
  async setEmbedder(body: { backend?: string; config?: Record<string, unknown> }):
      Promise<Record<string, unknown>> {
    return rama('/api/models/embedder', { method: 'POST', body, timeoutMs: LONG_TIMEOUT_MS })
  },
  async daemonConnect(socket?: string): Promise<Record<string, unknown>> {
    return rama('/api/models/daemon/connect', { method: 'POST', body: { socket } })
  },
  async daemonDisconnect(): Promise<Record<string, unknown>> {
    return rama('/api/models/daemon/disconnect', { method: 'POST', body: {} })
  },
}

export type CapabilitySummary = {
  id: string; kind: string; provider: string; status: string
  locality: string; data_class_ceiling: string; enabled?: boolean | null
}
export type ProviderSummary = {
  name: string; source: string; locality: string; health: string
  capabilities: string[]
}

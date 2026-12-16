/**
 * Artifacts domain — /api/v5/artifact-store CRUD. Extracted from
 * ramaAdapter; composes on the shared `rama()` HTTP layer.
 */
import { rama } from '../http'
import type { Artifact } from '../../../types'

export const artifactApi = {
  async listArtifacts(params?: { appId?: string; limit?: number; offset?: number }): Promise<Artifact[]> {
    const query = new URLSearchParams()
    if (params?.appId) query.set('app_id', params.appId)
    if (params?.limit !== undefined) query.set('limit', String(params.limit))
    if (params?.offset !== undefined) query.set('offset', String(params.offset))
    const qs = query.toString()
    const res = await rama<{ artifacts?: Artifact[] }>(`/api/v5/artifact-store${qs ? `?${qs}` : ''}`)
    return Array.isArray(res.artifacts) ? res.artifacts : []
  },
  async createArtifact(title: string, kind: Artifact['kind'], content: string,
    spec?: Record<string, unknown>): Promise<Artifact> {
    const now = new Date().toISOString()
    const res = await rama<{ artifact: Artifact }>('/api/v5/artifact-store', {
      method: 'POST',
      body: {
        title,
        kind,
        content,
        spec: spec ?? {},
        updatedAt: now,
        versions: [{ content, savedAt: now }],
      },
    })
    return res.artifact
  },
  async upsertArtifact(artifact: Artifact): Promise<Artifact> {
    const res = await rama<{ artifact: Artifact }>('/api/v5/artifact-store', { method: 'POST', body: artifact })
    return res.artifact
  },
  async saveArtifactVersion(artifactId: string, content: string, label?: string): Promise<Artifact> {
    const res = await rama<{ artifact: Artifact }>(`/api/v5/artifact-store/${encodeURIComponent(artifactId)}/versions`, {
      method: 'POST',
      body: { content, label: label ?? null },
    })
    return res.artifact
  },
  async deleteArtifact(artifactId: string): Promise<void> {
    await rama(`/api/v5/artifact-store/${encodeURIComponent(artifactId)}`, { method: 'DELETE' })
  },
  /** Mint a read-only public share link for an artifact. */
  async shareArtifact(artifactId: string, expiresAt?: string): Promise<{ token: string; artifact_id: string; title: string }> {
    const res = await rama<{ share: { token: string; artifact_id: string; title: string } }>(
      `/api/v5/artifact-store/${encodeURIComponent(artifactId)}/share`,
      { method: 'POST', body: { expires_at: expiresAt ?? null } })
    return res.share
  },
  async listArtifactShares(artifactId: string): Promise<{ token: string; created_at: string; expires_at: string | null; revoked_at: string | null }[]> {
    const res = await rama<{ shares: { token: string; created_at: string; expires_at: string | null; revoked_at: string | null }[] }>(
      `/api/v5/artifact-store/${encodeURIComponent(artifactId)}/shares`)
    return res.shares
  },
  async revokeArtifactShare(artifactId: string, token: string): Promise<void> {
    await rama(`/api/v5/artifact-store/${encodeURIComponent(artifactId)}/shares/${encodeURIComponent(token)}/revoke`, { method: 'POST', body: {} })
  },
  /** Public resolve — no auth; used by the /share/:token page. */
  async getSharedArtifact(token: string): Promise<Artifact & { shared?: boolean }> {
    const res = await rama<{ artifact: Artifact & { shared?: boolean } }>(
      `/api/v5/share/${encodeURIComponent(token)}`, { auth: false })
    return res.artifact
  },
}

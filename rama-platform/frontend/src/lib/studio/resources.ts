// Studio resource layer — durable backend contract with localStorage fallback.
// Backend: /api/v5/studio/resources (flag v5.studio_resources, owner-scoped).
// When the flag/API is off or unreachable, falls back to browser drafts —
// durable:false marks those honestly. Resource shape is stable either way.

import { api } from '../api/client'
import { authApi } from '../api/ramaAdapter'
import { callApi, type ApiResult } from '../api/result'

export type ResourceType =
  | 'directions' | 'suggestions' | 'code blocks' | 'code templates'
  | 'recipes' | 'prompts' | 'templates' | 'guides' | 'examples'
  | 'checklists' | 'workflows' | 'reports' | 'research notes'
  | 'knowledge resources'

export interface StudioResource {
  id: string
  type: ResourceType
  title: string
  description: string
  content: string
  language?: string
  tags: string[]
  createdAt: string
  updatedAt: string
  pinned: boolean
  durable: boolean
}

interface BackendRow {
  id: string; type: string; title: string; description: string
  content: string; language: string | null; tags: string[]
  pinned: boolean; durable: boolean; created_at: number; updated_at: number
}

// local drafts are user-scoped like the rest of the workspace — resolved
// lazily from the session so User A's drafts can never surface for User B.
let uidCache: string | null | undefined
async function storageKey(): Promise<string> {
  if (uidCache === undefined) {
    try {
      const session = await authApi.me()
      uidCache = session?.user?.user_id ?? null
    } catch { uidCache = null }
  }
  return uidCache ? `rama.v1.user.${uidCache}.studio.resources` : 'rama.v1.guest.studio.resources'
}
const iso = (t: number) => new Date(t * 1000).toISOString()
const toRes = (r: BackendRow): StudioResource => ({
  id: r.id, type: r.type as ResourceType, title: r.title,
  description: r.description, content: r.content,
  language: r.language ?? undefined, tags: r.tags ?? [],
  createdAt: iso(r.created_at), updatedAt: iso(r.updated_at),
  pinned: r.pinned, durable: r.durable !== false,
})

async function loadLocal(): Promise<StudioResource[]> {
  try { return JSON.parse(localStorage.getItem(await storageKey()) ?? '[]') } catch { return [] }
}
async function saveLocal(items: StudioResource[]) {
  try { localStorage.setItem(await storageKey(), JSON.stringify(items)) } catch { /* quota */ }
}

async function backendList(type?: ResourceType): Promise<StudioResource[] | null> {
  const r = await callApi(() => api.studio.listResources(type ? { type } : undefined) as Promise<{ items?: BackendRow[] }>)
  if (!r.ok) return null
  return (r.value.items ?? []).map(toRes)
}

export const resourcesApi = {
  async list(type?: ResourceType): Promise<StudioResource[]> {
    const remote = await backendList(type)
    if (remote !== null) return remote
    const all = await loadLocal()
    return type ? all.filter(r => r.type === type) : all
  },
  async get(id: string): Promise<StudioResource | undefined> {
    const r = await callApi(() => api.studio.getResource(id) as unknown as Promise<BackendRow>)
    if (r.ok) return toRes(r.value)
    return (await loadLocal()).find(x => x.id === id)
  },
  async create(input: Omit<StudioResource, 'id' | 'createdAt' | 'updatedAt' | 'durable'>): Promise<StudioResource> {
    const body = { type: input.type, title: input.title, description: input.description,
      content: input.content, language: input.language ?? null, tags: input.tags }
    const r = await callApi(() => api.studio.createResource(body) as unknown as Promise<BackendRow>)
    if (r.ok) return toRes(r.value)
    // fallback: local draft
    const res: StudioResource = { ...input, id: `local_${Date.now().toString(36)}`,
      createdAt: new Date().toISOString(), updatedAt: new Date().toISOString(), durable: false }
    saveLocal([res, ...(await loadLocal())])
    return res
  },
  async update(id: string, patch: Partial<StudioResource>): Promise<StudioResource | undefined> {
    if (id.startsWith('local_')) {
      const all = await loadLocal(); const i = all.findIndex(r => r.id === id)
      if (i < 0) return undefined
      all[i] = { ...all[i], ...patch, id, durable: false, updatedAt: new Date().toISOString() }
      saveLocal(all); return all[i]
    }
    const cur = await this.get(id); if (!cur) return undefined
    const merged = { ...cur, ...patch }
    const body = { type: merged.type, title: merged.title, description: merged.description,
      content: merged.content, language: merged.language ?? null, tags: merged.tags }
    const r = await callApi(() => api.studio.updateResource(id, body) as unknown as Promise<BackendRow>)
    if (r.ok) return toRes(r.value)
    return undefined
  },
  async remove(id: string): Promise<boolean> {
    if (id.startsWith('local_')) { saveLocal((await loadLocal()).filter(r => r.id !== id)); return true }
    const r = await callApi(() => api.studio.deleteResource(id) as Promise<unknown>)
    return r.ok
  },
  async togglePin(id: string): Promise<void> {
    if (id.startsWith('local_')) {
      const all = await loadLocal(); const i = all.findIndex(r => r.id === id)
      if (i >= 0) { all[i].pinned = !all[i].pinned; saveLocal(all) }
      return
    }
    await api.studio.pinResource(id)
  },
  async duplicate(id: string): Promise<StudioResource | undefined> {
    const r = await this.get(id); if (!r) return undefined
    return this.create({ ...r, title: `${r.title} (copy)`, pinned: false })
  },
}

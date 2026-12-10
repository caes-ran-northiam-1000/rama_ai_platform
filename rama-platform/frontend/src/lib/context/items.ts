import { ramaRequest } from '../api/ramaAdapter'
import { callApi, type ApiResult } from '../api/result'

export interface PersonalContextItem {
  context_id: string
  content: string
  kind: string
  scope: string
  source: string
  epistemic?: string
  status: string
  confidence?: number | null
  version: number
  project_id?: string | null
  created_at?: string
  updated_at?: string
  evidence?: unknown[]
}
export interface PersonalContextRevision {
  version: number
  content: string
  changed_by?: string
  change_reason?: string
  changed_at?: string
}

const base = '/api/v5/context/items'
const enc = encodeURIComponent
const unwrapItem = (r: ApiResult<Record<string, unknown>>): ApiResult<PersonalContextItem> =>
  r.ok ? { ok: true, value: r.value.item as PersonalContextItem } : r

export const personalContext = {
  list: (query = ''): Promise<ApiResult<PersonalContextItem[]>> => {
    const params = new URLSearchParams({ scope: 'user', include_proposed: 'true',
      include_all_status: 'true', limit: '1000' })
    if (query.trim()) params.set('q', query.trim())
    return callApi(() => ramaRequest<Record<string, unknown>>(`${base}?${params}`)).then(r =>
      r.ok ? { ok: true as const,
        value: (Array.isArray(r.value.items) ? r.value.items : []) as PersonalContextItem[] } : r)
  },
  get: (id: string) => callApi(() => ramaRequest<Record<string, unknown>>(
    `${base}/${enc(id)}?include_proposed=true&include_all_status=true`)).then(unwrapItem),
  revisions: (id: string) => callApi(() => ramaRequest<Record<string, unknown>>(
    `${base}/${enc(id)}/revisions`)).then(r => r.ok
      ? { ok: true as const,
        value: (Array.isArray(r.value.revisions) ? r.value.revisions : []) as PersonalContextRevision[] }
      : r),
  update: (id: string, content: string, reason: string) =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${base}/${enc(id)}`, {
      method: 'PATCH', body: { content, reason } })).then(unwrapItem),
  confirm: (id: string) => callApi(() => ramaRequest<Record<string, unknown>>(
    `${base}/${enc(id)}/confirm`, { method: 'POST', body: {} })).then(unwrapItem),
  reject: (id: string) => callApi(() => ramaRequest<Record<string, unknown>>(
    `${base}/${enc(id)}/reject`, { method: 'POST', body: {} })).then(unwrapItem),
  dispute: (id: string) => callApi(() => ramaRequest<Record<string, unknown>>(
    `${base}/${enc(id)}/dispute`, { method: 'POST', body: {} })).then(unwrapItem),
  remove: (id: string) => callApi(() => ramaRequest<Record<string, unknown>>(
    `${base}/${enc(id)}`, { method: 'DELETE' })),
  memoryEnabled: () => callApi(() => ramaRequest<Record<string, unknown>>(
    '/api/account/preferences')).then(r => r.ok
      ? { ok: true as const, value: Boolean(r.value.memory_enabled) } : r),
  setMemoryEnabled: (enabled: boolean) => callApi(() => ramaRequest<Record<string, unknown>>(
    '/api/account/preferences', { method: 'PATCH', body: { memory_enabled: enabled } })).then(r =>
      r.ok ? { ok: true as const, value: Boolean(r.value.memory_enabled) } : r),
}

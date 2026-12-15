// Extra Prompt 03 — V5 Shelf Notes domain seam.
// Typed wrappers over /api/v5/shelf/notes* using the shared
// callApi/ApiResult error contract (same pattern as lib/missions).
// Flag-gated server-side (v5.shelf_notes → 404 while off); every call
// surfaces the real backend status — no mock states.
import { ramaRequest } from '../api/ramaAdapter'
import { callApi, type ApiResult } from '../api/result'
import { offline, type OutboxItem } from './offline'

export type ShelfNoteStatus = 'draft' | 'published' | 'archived'
export type ShelfNoteOrigin = 'manual' | 'capture' | 'promotion' | string

export interface ShelfNoteProvenance {
  kind: string
  [key: string]: unknown
}

export interface ShelfNotePromotion {
  status: 'active' | 'revoked' | string
  collection_id?: string | null
  revision?: number
  promoted_by?: string
  at?: number
  revoked_by?: string
  revoked_at?: number
  rationale?: string
  /** computed server-side: promoted revision != current revision */
  stale?: boolean
}

export interface ShelfFolder {
  folder_id: string
  owner_id: string
  name: string
  parent_id: string | null
  created_at: number
  updated_at: number
}

export interface ShelfCollection {
  collection_id: string
  name: string
  created_at: number
  updated_at: number
  notes: Array<Pick<ShelfNote, 'note_id' | 'title' | 'status' | 'folder_id' | 'icon' | 'current_revision'> & { body?: string | null }>
}

export interface ShelfNote {
  note_id: string
  owner_id: string | null
  scope: 'personal' | 'global' | string
  title: string
  status: ShelfNoteStatus | string
  tags: string[]
  origin: ShelfNoteOrigin
  provenance: ShelfNoteProvenance[]
  promotion: ShelfNotePromotion | null
  folder_id?: string | null
  sort_order?: number
  icon?: string | null
  shared_with?: string[]
  current_revision: number
  created_by: string
  created_at: number
  updated_at: number
  body?: string
}

export interface ShelfNoteRevision {
  revision: number
  parent_revision: number | null
  title: string
  author_id: string
  origin: string
  change_summary: string
  created_at: number
  body?: string
}

export interface ShelfComment {
  comment_id: string
  note_id: string
  author_id: string
  body: string
  created_at: number
  edited_at: number | null
}

export interface ShelfActivityEvent {
  kind: 'revision' | 'comment' | string
  at: number
  actor: string
  summary: string
  revision?: number
  origin?: string
  comment_id?: string
}

export interface ShelfAttachment {
  att_id: string
  note_id: string
  name: string
  kind: 'file' | 'link' | 'image' | string
  path?: string | null
  url?: string | null
  content_type?: string | null
  size: number
  created_by: string
  created_at: number
}

export interface ShelfStats {
  total: number
  by_status: Record<string, number>
  top_tags: Array<{ tag: string; count: number }>
  created_last_30d: Array<{ day: string; count: number }>
  revisions_total: number
  promoted_active: number
}

export interface ShelfNoteListResponse {
  items: ShelfNote[]
  count: number
  schema_version: string
}

export interface NoteCreateInput {
  title: string
  body?: string
  tags?: string[]
  scope?: 'personal' | 'global'
  change_summary?: string
  folder_id?: string
  icon?: string
}

export interface NoteUpdateInput {
  title?: string
  body?: string
  tags?: string[]
  icon?: string
  change_summary?: string
  /** optimistic concurrency — server 409s on mismatch */
  expected_revision?: number
}

export interface NoteCaptureInput {
  title: string
  body?: string
  tags?: string[]
  source?: Record<string, unknown> | string | null
  captured_by?: string
}

export interface PromoteEvidenceInput {
  evidence: unknown
  title: string
  body?: string
  tags?: string[]
  collection_id?: string
  rationale?: string
}

const BASE = '/api/v5/shelf/notes'
const enc = encodeURIComponent

// Queue a mutation for replay when the network returns. Returns true when
// the caller should treat the op as "accepted offline".
async function queueIfOffline(op: Omit<OutboxItem, 'id' | 'queued_at'>,
                               r: { ok: boolean; kind?: string }): Promise<boolean> {
  if (r.ok || r.kind !== 'network') return false
  await offline.enqueue(op)
  return true
}

/** Pull latest server state into the offline cache. Returns the fresh
 * list on success, null when offline/unavailable. */
export async function syncDown(): Promise<ShelfNote[] | null> {
  const r = await callApi(() => ramaRequest<Record<string, unknown>>(
    `${BASE}?limit=1000`))
  if (!r.ok) return null
  const items = (Array.isArray(r.value.items) ? r.value.items : [])
    .map(i => i as unknown as ShelfNote)
  await offline.cacheList(items)
  for (const n of items) await offline.cacheNote(n as unknown as Record<string, unknown>)
  return items
}

/** Replay queued mutations in order. Stops on the first failure
 * (keeps it + everything after queued); drops successes.
 * Returns the number of items still queued. */
export async function flushOutbox(): Promise<number> {
  const items = await offline.outbox()
  const remaining: OutboxItem[] = []
  let stopped = false
  for (const it of items) {
    if (stopped) { remaining.push(it); continue }
    let path = '', init: { method?: string; body?: unknown } = { method: 'POST' }
    if (it.op === 'create') { path = BASE; init = { method: 'POST', body: it.payload } }
    else if (it.op === 'update') { path = `${BASE}/${enc(it.noteId!)}`; init = { method: 'PATCH', body: it.payload } }
    else if (it.op === 'remove') { path = `${BASE}/${enc(it.noteId!)}`; init = { method: 'DELETE' } }
    else if (it.op === 'transition') { path = `${BASE}/${enc(it.noteId!)}/transition`; init = { method: 'POST', body: it.payload } }
    try {
      await ramaRequest<Record<string, unknown>>(path, init)
    } catch { remaining.push(it); stopped = true }
  }
  await offline.setOutbox(remaining)
  return remaining.length
}

function unwrapNote(r: ApiResult<Record<string, unknown>>): ApiResult<ShelfNote> {
  return r.ok
    ? { ok: true, value: r.value.note as unknown as ShelfNote }
    : r
}

export const shelfNotes = {
  listCollections: async (): Promise<ApiResult<ShelfCollection[]>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/collections`)).then(r =>
      r.ok ? { ok: true as const,
        value: (Array.isArray(r.value.collections) ? r.value.collections : []) as ShelfCollection[] } : r),

  createCollection: async (name: string, note_ids: string[]): Promise<ApiResult<ShelfCollection>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/collections`, {
      method: 'POST', body: { name, note_ids } })).then(r =>
      r.ok ? { ok: true as const, value: r.value.collection as ShelfCollection } : r),

  updateCollection: async (collectionId: string, patch: { name?: string; note_ids?: string[] }): Promise<ApiResult<ShelfCollection>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/collections/${enc(collectionId)}`, {
      method: 'PATCH', body: patch })).then(r =>
      r.ok ? { ok: true as const, value: r.value.collection as ShelfCollection } : r),

  list: async (params?: { status?: string; tag?: string;
      tags?: string[]; tags_mode?: 'and' | 'or';
      include_archived?: boolean; search?: string;
      created_after?: number; created_before?: number;
      sort?: 'updated' | 'created' | 'title' | 'manual';
      limit?: number; offset?: number }):
      Promise<ApiResult<ShelfNoteListResponse>> => {
    const qs = new URLSearchParams()
    if (params?.status) qs.set('status', params.status)
    if (params?.tag) qs.set('tag', params.tag)
    if (params?.tags && params.tags.length > 0) qs.set('tags', params.tags.join(','))
    if (params?.tags_mode) qs.set('tags_mode', params.tags_mode)
    if (params?.include_archived) qs.set('include_archived', 'true')
    if (params?.search) qs.set('search', params.search)
    if (params?.created_after) qs.set('created_after', String(params.created_after))
    if (params?.created_before) qs.set('created_before', String(params.created_before))
    if (params?.sort) qs.set('sort', params.sort)
    if (params?.limit) qs.set('limit', String(params.limit))
    if (params?.offset) qs.set('offset', String(params.offset))
    const s = qs.toString()
    const path = s ? `${BASE}?${s}` : BASE
    const r = await callApi(() => ramaRequest<Record<string, unknown>>(path))
    if (r.ok) {
      const items = (Array.isArray(r.value.items) ? r.value.items : [])
        .map(i => i as unknown as ShelfNote)
      void offline.cacheList(items)
      for (const n of items) void offline.cacheNote(n as unknown as Record<string, unknown>)
      return { ok: true as const,
               value: { items, count: Number(r.value.count) || items.length,
                        schema_version: String(r.value.schema_version ?? '') } }
    }
    // Offline fallback: serve the last cached list rather than nothing.
    if (r.kind === 'network') {
      const cached = await offline.cachedList<ShelfNote>()
      if (cached) return { ok: true as const,
        value: { items: cached, count: cached.length,
                 schema_version: 'offline-cache' } }
    }
    return r
  },

  get: async (id: string): Promise<ApiResult<ShelfNote>> => {
    const r = await callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}`))
    if (r.ok) {
      const note = r.value.note as unknown as ShelfNote
      void offline.cacheNote(note as unknown as Record<string, unknown>)
      return { ok: true, value: note }
    }
    if (r.kind === 'network') {
      const cached = await offline.cachedNote<ShelfNote>(id)
      if (cached) return { ok: true, value: cached }
    }
    return r
  },

  revisions: async (id: string, withBody = false):
      Promise<ApiResult<ShelfNoteRevision[]>> => {
    const qs = withBody ? '?with_body=true' : ''
    return callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/revisions${qs}`)).then(r =>
      r.ok
        ? { ok: true as const,
            value: (Array.isArray(r.value.revisions) ? r.value.revisions : [])
              .map(v => v as unknown as ShelfNoteRevision) }
        : r)
  },

  create: async (input: NoteCreateInput): Promise<ApiResult<ShelfNote>> => {
    const r = await callApi(() => ramaRequest<Record<string, unknown>>(BASE, {
      method: 'POST', body: input }))
    await queueIfOffline({ op: 'create', payload: input as unknown as Record<string, unknown> }, r)
    return r.ok ? { ok: true, value: r.value.note as unknown as ShelfNote } : r
  },

  capture: async (input: NoteCaptureInput): Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/capture`, {
      method: 'POST', body: input })).then(unwrapNote),

  promoteEvidence: async (input: PromoteEvidenceInput):
      Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/promote-evidence`, { method: 'POST', body: input }))
      .then(unwrapNote),

  update: async (id: string, input: NoteUpdateInput):
      Promise<ApiResult<ShelfNote>> => {
    const r = await callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}`, {
      method: 'PATCH', body: input }))
    if (r.ok) {
      const note = r.value.note as unknown as ShelfNote
      void offline.cacheNote(note as unknown as Record<string, unknown>)
      return { ok: true, value: note }
    }
    await queueIfOffline({ op: 'update', noteId: id,
      payload: input as unknown as Record<string, unknown> }, r)
    return r
  },

  transition: async (id: string, status: ShelfNoteStatus | string):
      Promise<ApiResult<ShelfNote>> => {
    const r = await callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/transition`, {
        method: 'POST', body: { status } }))
    await queueIfOffline({ op: 'transition', noteId: id,
      payload: { status } as Record<string, unknown> }, r)
    return r.ok ? { ok: true, value: r.value.note as unknown as ShelfNote } : r
  },

  restore: async (id: string, revision: number,
      opts?: { change_summary?: string; expected_revision?: number }):
      Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/restore`, {
        method: 'POST',
        body: { revision, ...(opts ?? {}) } })).then(unwrapNote),

  promote: async (id: string, opts?: { collection_id?: string;
      rationale?: string }): Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/promote`, {
        method: 'POST', body: opts ?? {} })).then(unwrapNote),

  revoke: async (id: string): Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/revoke`, { method: 'POST' })).then(unwrapNote),

  remove: async (id: string): Promise<ApiResult<{ deleted: boolean }>> => {
    const r = await callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}`, { method: 'DELETE' }))
    if (r.ok) void offline.dropNote(id)
    await queueIfOffline({ op: 'remove', noteId: id, payload: {} }, r)
    return r.ok ? { ok: true as const,
              value: { deleted: Boolean(r.value.deleted) } } : r
  },

  // Folder management
  createFolder: async (name: string, parent_id?: string): Promise<ApiResult<ShelfFolder>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/folders`, {
      method: 'POST', body: { name, parent_id } })).then(r =>
      r.ok ? { ok: true as const, value: r.value.folder as unknown as ShelfFolder } : r),

  listFolders: async (opts?: { parent_id?: string; flat?: boolean }):
      Promise<ApiResult<ShelfFolder[]>> => {
    const qs = new URLSearchParams()
    if (opts?.parent_id) qs.set('parent_id', opts.parent_id)
    if (opts?.flat) qs.set('flat', 'true')
    const s = qs.toString()
    return callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/folders${s ? `?${s}` : ''}`)).then(r =>
      r.ok ? { ok: true as const,
              value: (Array.isArray(r.value.folders) ? r.value.folders : [])
                .map(f => f as unknown as ShelfFolder) } : r)
  },

  updateFolder: async (id: string, name?: string, parent_id?: string): Promise<ApiResult<ShelfFolder>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/folders/${enc(id)}`, {
      method: 'PATCH', body: { name, parent_id } })).then(r =>
      r.ok ? { ok: true as const, value: r.value.folder as unknown as ShelfFolder } : r),

  deleteFolder: async (id: string): Promise<ApiResult<{ deleted: boolean }>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/folders/${enc(id)}`, { method: 'DELETE' })).then(r =>
      r.ok ? { ok: true as const,
              value: { deleted: Boolean(r.value.deleted) } } : r),

  moveNoteToFolder: async (id: string, folder_id: string | null, sort_order?: number): Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/move`, {
      method: 'POST', body: { folder_id, sort_order } })).then(unwrapNote),

  // References & graph
  getReferences: async (id: string): Promise<ApiResult<{ note_id: string; references: Array<{ note_id: string; title: string; status: string }> }>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/references`)).then(r =>
      r.ok ? { ok: true as const, value: {
        note_id: r.value.note_id as string,
        references: (Array.isArray(r.value.references) ? r.value.references : [])
          .map((ref: any) => ({ note_id: ref.note_id, title: ref.title, status: ref.status }))
      } } : r),

  getBacklinks: async (id: string): Promise<ApiResult<{ note_id: string; backlinks: Array<{ note_id: string; title: string; status: string }> }>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/backlinks`)).then(r =>
      r.ok ? { ok: true as const, value: {
        note_id: r.value.note_id as string,
        backlinks: (Array.isArray(r.value.backlinks) ? r.value.backlinks : [])
          .map((ref: any) => ({ note_id: ref.note_id, title: ref.title, status: ref.status }))
      } } : r),

  getStats: async (): Promise<ApiResult<ShelfStats>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/stats`)).then(r =>
      r.ok ? { ok: true as const,
              value: {
                total: Number(r.value.total) || 0,
                by_status: (r.value.by_status ?? {}) as Record<string, number>,
                top_tags: (Array.isArray(r.value.top_tags) ? r.value.top_tags : [])
                  .map((t: any) => ({ tag: String(t.tag), count: Number(t.count) || 0 })),
                created_last_30d: (Array.isArray(r.value.created_last_30d) ? r.value.created_last_30d : [])
                  .map((d: any) => ({ day: String(d.day), count: Number(d.count) || 0 })),
                revisions_total: Number(r.value.revisions_total) || 0,
                promoted_active: Number(r.value.promoted_active) || 0,
              } } : r),

  // Collaboration: comments, activity, sharing
  listComments: async (id: string): Promise<ApiResult<ShelfComment[]>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/comments`)).then(r =>
      r.ok ? { ok: true as const,
              value: (Array.isArray(r.value.comments) ? r.value.comments : [])
                .map(c => c as unknown as ShelfComment) } : r),

  addComment: async (id: string, body: string): Promise<ApiResult<ShelfComment>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/comments`, {
      method: 'POST', body: { body } })).then(r =>
      r.ok ? { ok: true as const, value: r.value.comment as unknown as ShelfComment } : r),

  deleteComment: async (id: string, commentId: string): Promise<ApiResult<{ deleted: boolean }>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/comments/${enc(commentId)}`, { method: 'DELETE' })).then(r =>
      r.ok ? { ok: true as const, value: { deleted: Boolean(r.value.deleted) } } : r),

  activity: async (id: string): Promise<ApiResult<ShelfActivityEvent[]>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/activity`)).then(r =>
      r.ok ? { ok: true as const,
              value: (Array.isArray(r.value.activity) ? r.value.activity : [])
                .map(e => e as unknown as ShelfActivityEvent) } : r),

  share: async (id: string, userId: string): Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/share`, {
      method: 'POST', body: { user_id: userId } })).then(unwrapNote),

  unshare: async (id: string, userId: string): Promise<ApiResult<ShelfNote>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/unshare`, {
      method: 'POST', body: { user_id: userId } })).then(unwrapNote),

  // Attachments
  listAttachments: async (id: string): Promise<ApiResult<ShelfAttachment[]>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/${enc(id)}/attachments`)).then(r =>
      r.ok ? { ok: true as const,
              value: (Array.isArray(r.value.attachments) ? r.value.attachments : [])
                .map(a => a as unknown as ShelfAttachment) } : r),

  uploadAttachment: async (id: string, file: File): Promise<ApiResult<ShelfAttachment>> => {
    const fd = new FormData()
    fd.append('file', file)
    return callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/attachments`, { method: 'POST', body: fd })
    ).then(r =>
      r.ok ? { ok: true as const, value: r.value.attachment as unknown as ShelfAttachment } : r)
  },

  addLinkAttachment: async (id: string, name: string, url: string): Promise<ApiResult<ShelfAttachment>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(id)}/attachments/link`, {
        method: 'POST', body: { name, url } })).then(r =>
      r.ok ? { ok: true as const, value: r.value.attachment as unknown as ShelfAttachment } : r),

  deleteAttachment: async (noteId: string, attId: string): Promise<ApiResult<{ deleted: boolean }>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(
      `${BASE}/${enc(noteId)}/attachments/${enc(attId)}`, { method: 'DELETE' })).then(r =>
      r.ok ? { ok: true as const, value: { deleted: Boolean(r.value.deleted) } } : r),

  getGraph: async (): Promise<ApiResult<{ nodes: Array<{ id: string; title: string; status: string; folder_id?: string }>; edges: Array<{ from: string; to: string; type: string }> }>> =>
    callApi(() => ramaRequest<Record<string, unknown>>(`${BASE}/graph`)).then(r =>
      r.ok ? { ok: true as const, value: {
        nodes: (Array.isArray(r.value.nodes) ? r.value.nodes : [])
          .map((n: any) => ({ id: n.id, title: n.title, status: n.status, folder_id: n.folder_id })),
        edges: (Array.isArray(r.value.edges) ? r.value.edges : [])
          .map((e: any) => ({ from: e.from, to: e.to, type: e.type }))
      } } : r),
}

const REVISION_RETRIES = 3

function isRevisionConflict(result: ApiResult<ShelfNote>): boolean {
  return !result.ok && result.kind === 'validation' &&
    /note is at revision \d+; expected \d+/i.test(result.message)
}

function nextRevisionSummary(summary: string | undefined, revision: number): string | undefined {
  if (!summary) return summary
  return summary.replace(/^(Canvas|Shelf) edit · rev \d+$/i, `$1 edit · rev ${revision}`)
}

/**
 * Retry a stale editor save against the latest revision. The original edit is
 * retained as its own appended revision instead of being silently discarded.
 */
export async function saveShelfNoteRevision(
  noteId: string,
  input: NoteUpdateInput,
): Promise<ApiResult<ShelfNote>> {
  let result = await shelfNotes.update(noteId, input)
  for (let attempt = 0; attempt < REVISION_RETRIES && isRevisionConflict(result); attempt += 1) {
    if (input.expected_revision === undefined) return result
    const latest = await shelfNotes.get(noteId)
    if (!latest.ok) return latest
    if (latest.value.current_revision <= input.expected_revision) return result
    const expectedRevision = latest.value.current_revision
    result = await shelfNotes.update(noteId, {
      ...input,
      expected_revision: expectedRevision,
      change_summary: nextRevisionSummary(input.change_summary, expectedRevision + 1),
    })
  }
  return result
}

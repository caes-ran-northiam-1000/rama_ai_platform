# Frontend document sync

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Runtime schemas, reducer, SSE reconciliation, drafts and conflicts.

## Rama integration review
Frontend state is transient; server revisions authoritative. Reuse existing adapter/state. Preserve drafts on 409/network errors. Test duplicate/out-of-order events, gaps, rapid typing and account changes.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
4. Frontend sync layer: schemas, reducer, hook
ts
// src/lib/docs/schema.ts
import { z } from 'zod'
export const Author = z.enum(['user', 'rama', 'agent'])
export const Block = z.object({ id: z.string(), type: z.enum(['paragraph', 'heading', 'code', 'quote']),
  text: z.string(), author: Author, rev: z.number().int() })
export const Op = z.discriminatedUnion('op', [
  z.object({ op: z.literal('insert'), block: Block, after: z.string().nullable() }),
  z.object({ op: z.literal('replace'), id: z.string(), text: z.string(), base_rev: z.number().int() }),
  z.object({ op: z.literal('delete'), id: z.string(), base_rev: z.number().int() }),
])
export const Suggestion = z.object({ id: z.string(), author: Author, ops: z.array(Op), rationale: z.string() })
export const Doc = z.object({ id: z.string(), title: z.string(), version: z.number().int(),
  blocks: z.array(Block), suggestions: z.array(Suggestion) })
export const OpsEvent = z.object({ version: z.number().int(), author: Author, ops: z.array(Op) })
export type Doc = z.infer<typeof Doc>
export type Block = z.infer<typeof Block>
export type Op = z.infer<typeof Op>
export type Suggestion = z.infer<typeof Suggestion>
ts
// src/lib/docs/reducer.ts
import type { Doc, Block, Op } from './schema'
import type { z } from 'zod'
import type { OpsEvent } from './schema'

export interface DocState {
  doc: Doc | null
  drafts: Record<string, string>      // unsent local text per block: what the user sees while typing
  conflicts: string[]                 // blocks whose save was rejected; the draft is kept, never discarded
  needsReload: boolean
  error: number | null
}
export const initial: DocState = { doc: null, drafts: {}, conflicts: [], needsReload: false, error: null }

export type Action =
  | { t: 'loaded'; doc: Doc } | { t: 'remote'; ev: z.infer<typeof OpsEvent> }
  | { t: 'draft'; id: string; text: string } | { t: 'sent'; id: string; text: string }
  | { t: 'conflict'; id: string } | { t: 'failed'; status: number }

function applyRemote(blocks: Block[], ops: Op[], version: number, author: Block['author']): Block[] {
  let out = blocks.slice()
  for (const o of ops) {
    if (o.op === 'insert') {
      const at = o.after === null ? 0 : out.findIndex((b) => b.id === o.after) + 1
      out.splice(at, 0, { ...o.block, author, rev: version })
    } else if (o.op === 'replace') {
      out = out.map((b) => (b.id === o.id ? { ...b, text: o.text, author, rev: version } : b))
    } else out = out.filter((b) => b.id !== o.id)
  }
  return out
}

export function docReducer(s: DocState, a: Action): DocState {
  switch (a.t) {
    case 'loaded':
      return { ...s, doc: a.doc, needsReload: false, error: null, conflicts: s.conflicts.filter((id) => id in s.drafts) }
    case 'remote': {
      if (!s.doc || a.ev.version <= s.doc.version) return s               // duplicate or old: ignore
      if (a.ev.version !== s.doc.version + 1) return { ...s, needsReload: true }   // gap: resync, never guess
      return { ...s, doc: { ...s.doc, version: a.ev.version, blocks: applyRemote(s.doc.blocks, a.ev.ops, a.ev.version, a.ev.author) } }
    }
    case 'draft':
      return { ...s, drafts: { ...s.drafts, [a.id]: a.text }, conflicts: s.conflicts.filter((c) => c !== a.id) }
    case 'sent': {
      if (s.drafts[a.id] !== a.text) return s                            // user kept typing: keep the newer draft
      const { [a.id]: _gone, ...rest } = s.drafts
      return { ...s, drafts: rest }
    }
    case 'conflict': return { ...s, conflicts: [...new Set([...s.conflicts, a.id])] }
    case 'failed': return { ...s, error: a.status }
  }
}
export const textOf = (s: DocState, b: Block) => s.drafts[b.id] ?? b.text
ts
// src/lib/docs/useDocSync.ts
import { useCallback, useEffect, useReducer, useRef } from 'react'
import { z } from 'zod'
import { api, ApiError } from '../api/client'
import { Doc, OpsEvent } from './schema'
import { docReducer, initial } from './reducer'

const Ack = z.object({ version: z.number() })

export function useDocSync(docId: string) {
  const [s, dispatch] = useReducer(docReducer, initial)
  const ref = useRef(s); ref.current = s
  const timers = useRef(new Map<string, number>())
  const inflight = useRef(new Set<string>())

  const reload = useCallback(async () => {
    try { dispatch({ t: 'loaded', doc: await api(`/api/v5/docs/${docId}`, Doc) }) }
    catch (e) { dispatch({ t: 'failed', status: e instanceof ApiError ? e.status : 0 }) }
  }, [docId])

  useEffect(() => {
    void reload()
    const es = new EventSource(`/api/v5/docs/${docId}/events`)    // GET: the browser resumes with Last-Event-ID
    es.addEventListener('ops', (m) => {
      const p = OpsEvent.safeParse(JSON.parse((m as MessageEvent).data))
      if (p.success) dispatch({ t: 'remote', ev: p.data })
    })
    es.addEventListener('suggestions', () => void reload())
    const t = timers.current
    return () => { es.close(); t.forEach(clearTimeout); t.clear() }
  }, [docId, reload])

  useEffect(() => { if (s.needsReload) void reload() }, [s.needsReload, reload])

  const flush = useCallback(async (id: string) => {
    if (inflight.current.has(id)) return
    const { doc, drafts } = ref.current
    const text = drafts[id], block = doc?.blocks.find((b) => b.id === id)
    if (text === undefined || !block) return
    inflight.current.add(id)
    try {
      await api(`/api/v5/docs/${docId}/ops`, Ack, { method: 'POST',
        json: { ops: [{ op: 'replace', id, text, base_rev: block.rev }], idem_key: crypto.randomUUID() } })
      dispatch({ t: 'sent', id, text })
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) { dispatch({ t: 'conflict', id }); void reload() }
    } finally {
      inflight.current.delete(id)
      if (ref.current.drafts[id] !== undefined && !ref.current.conflicts.includes(id)) {
        timers.current.set(id, window.setTimeout(() => void flush(id), 300))   // typed more while saving
      }
    }
  }, [docId, reload])

  const edit = useCallback((id: string, text: string) => {
    dispatch({ t: 'draft', id, text })
    window.clearTimeout(timers.current.get(id))
    timers.current.set(id, window.setTimeout(() => void flush(id), 500))
  }, [flush])

  const post = (path: string) => api(`/api/v5/docs/${docId}/${path}`, z.unknown(), { method: 'POST' })
  return {
    state: s, edit,
    accept: async (sid: string) => { try { await post(`suggestions/${sid}/accept`) } finally { void reload() } },
    reject: async (sid: string) => { try { await post(`suggestions/${sid}/reject`) } finally { void reload() } },
    reload,
  }
}

Your own saves come back over SSE, and the reducer dedupes them by version. A stale accept returns 409. Show "The document changed, ask Rama again" in that case, and never force the change.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

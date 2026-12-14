/**
 * Chat transport kit — stream event types, source registry, message/thread
 * mappers and the SSE `streamChat` pump shared by the chat and sources
 * domains. Extracted from ramaAdapter; composes on ./http + ./sse.
 */
import type {
  BranchOption, ChatMessage, ChatThread, ChatTelemetry, Citation, GuardReport,
  MessageAttachment, MessageContext, MessageStatus, Role, Source, SourceAnnotation,
} from '../../types'
import { RichReducer, type ContentBlock, type StreamEvent } from '../rich/protocol'
import { stripThinkBlocks, stripThinkFromBlocks, ThinkTagFilter } from '../chat/thinkFilter'
import { drainSseBlocks, parseSsePayload, mergeTokenReplay } from './sse'
import { uiCapabilities } from '../chat/capabilities'
import {
  rama, timedFetch, authHeaders, parseError, handleUnauthorized, ensureCsrf,
  getCsrfToken, setCsrfToken, API_TIMEOUT_MS, LONG_TIMEOUT_MS,
} from './http'

export interface RamaConversationEntry {
  id: string; title: string; updatedAt: number
  message_count?: number; pinned?: boolean; folder?: string
  project_id?: string; schema_v?: number
}
export interface RamaMessage {
  id?: string; parent_id?: string | null; schema_v?: number
  role: 'user' | 'assistant' | 'error' | 'system'
  text?: string; question?: string; createdAt?: number; error?: unknown
  data?: {
    model?: string
    sources?: RamaSourceRecord[]
    citations?: string[]
    follow_ups?: string[]
    blocks?: ContentBlock[]
    telemetry?: Record<string, unknown>
    evaluation?: Record<string, unknown>
    grounding?: Record<string, unknown>
    context?: import('../../types').MessageContext
    guard?: import('../../types').GuardReport
    attachments?: unknown
    retrieval?: Record<string, unknown>
    lineage?: { regenerated_from?: string; supersedes_message_id?: string }
  }
}
export interface RamaConversationTree {
  messages?: RamaMessage[]
  active_leaf_id?: string | null
}
export interface RamaSourceRecord {
  cite_id: string; document_id?: string; document_name?: string
  page?: number | null; heading?: string | null; text?: string; display_text?: string
  source_type?: string
}
export interface RamaDoneEvent {
  answer?: string; cancelled?: boolean; error?: string | null
  citations?: string[]; follow_ups?: string[]
  citation_status?: string; citation_trail_added?: boolean
  telemetry?: Record<string, unknown>
  evaluation?: Record<string, unknown>
  grounding?: Record<string, unknown>
  guard?: import('../../types').GuardReport
  context?: import('../../types').MessageContext
  sydney?: {
    citation_report?: Record<string, unknown>
    conflicts?: { a?: string; b?: string; signal?: string; note?: string }[]
    shadow_source_ids?: string[]
    shadow_ms?: number
    shadow_pending?: boolean
    advisory?: boolean
  }
}
export type RamaStreamEvent =
  | { type: 'start'; request_id: string; conversation_id: string | null }
  | { type: 'plan'; plan?: unknown }
  | { type: 'sources'; records?: RamaSourceRecord[] }
  | { type: 'token'; text: string }
  | { type: 'replace'; text: string }
  | ({ type: 'done' } & RamaDoneEvent)
  | { type: 'sydney_shadow'; sydney?: { conflicts?: { a?: string; b?: string; signal?: string; note?: string }[]; shadow_source_ids?: string[]; shadow_ms?: number; advisory?: boolean } }
  | { type: 'error'; error: string }
  | { type: 'saved'; conversation_id?: string; title?: string; updatedAt?: number; error?: string }
  | { type: string; [k: string]: unknown }

type ReplacementReplayEvent = { type: 'replace'; text?: string }

function isReplacementReplayEvent(
  event: StreamEvent | ReplacementReplayEvent,
): event is ReplacementReplayEvent {
  return event.type === 'replace' && !('seq' in event)
}

// ---------------------------------------------------------------------------
// source registry — stream records and knowledge documents share one map so
// citation chips can resolve titles/excerpts for ids that are not document ids.
// ---------------------------------------------------------------------------

export const sourceRegistry = new Map<string, Source>()
// cite_id -> knowledge document_id, for stream sources that came from a doc.
export const citeDocIds = new Map<string, string>()
// sourceId -> collection_id, resolved lazily for per-source Q&A scoping.
export const sourceCollections = new Map<string, string>()

export function registerSource(s: Source): Source {
  sourceRegistry.set(s.id, s)
  return s
}

// Identity boundary: cite_id -> document/collection mappings are only
// meaningful within one user's session. Cleared on user switch/logout so
// a colliding cite_id can never resolve another user's source.
export function resetSourceRegistry(): void {
  sourceRegistry.clear()
  citeDocIds.clear()
  sourceCollections.clear()
}

// ---------------------------------------------------------------------------
// shape converters
// ---------------------------------------------------------------------------

export function toThread(c: RamaConversationEntry): ChatThread {
  return {
    id: c.id, title: c.title || 'Untitled conversation',
    pinned: !!c.pinned, archived: c.folder === 'archived',
    projectId: c.project_id || undefined,
    updatedAt: new Date(c.updatedAt ?? Date.now()).toISOString(),
    preview: c.message_count ? `${c.message_count} message${c.message_count === 1 ? '' : 's'}` : ''
  }
}

export function docKindToType(kind: unknown): Source['type'] {
  const k = String(kind ?? '').toLowerCase()
  if (k.includes('pdf')) return 'pdf'
  if (k.includes('web') || k.includes('html')) return 'web'
  if (k.includes('note') || k.includes('txt') || k.includes('md')) return 'note'
  return 'doc'
}

export function sourceDisplayText(s: RamaSourceRecord): string {
  const display = (s.display_text ?? '').trim()
  if (display) return display
  const text = s.text ?? ''
  if (text.startsWith('Q:') || text.startsWith('A:')) {
    const m = text.match(/(?:^|\n)A:\s*([\s\S]*)$/)
    if (m) return m[1].trim()
    if (text.startsWith('A:')) return text.slice(2).trim()
  }
  return text
}

export function toSourceRecord(s: RamaSourceRecord): Source {
  if (s.document_id) citeDocIds.set(s.cite_id, s.document_id)
  const display = sourceDisplayText(s)
  return registerSource({
    id: s.cite_id,
    title: s.document_name ?? s.heading ?? s.cite_id,
    publisher: s.document_name,
    type: 'doc',
    reliability: 'medium',
    excerpt: display.slice(0, 280),
    content: display,
    annotations: []
  })
}

export function citationsFor(ids: (string | { citation_id?: string; id?: string; record_id?: string })[] | undefined, records: RamaSourceRecord[] | undefined): Citation[] | undefined {
  if (!ids?.length) return undefined
  const byCite = new Map((records ?? []).map(r => [r.cite_id, r]))
  return ids.map((sid, i) => {
    const key = typeof sid === 'string' ? sid
      : (sid?.citation_id ?? sid?.id ?? sid?.record_id ?? '')
    const rec = byCite.get(key)
    const known = sourceRegistry.get(key)
    return {
      id: `c${i}`, sourceId: key,
      title: known?.title ?? rec?.document_name ?? rec?.heading ?? key,
      publisher: rec?.document_name,
      page: rec?.page ?? undefined,
      quote: rec ? sourceDisplayText(rec).slice(0, 200) || undefined : undefined,
      confidence: 'direct' as const
    }
  })
}

export function toMessage(threadId: string, m: RamaMessage, i: number,
                   branchOptions?: import('../../types').BranchOption[]): ChatMessage {
  const records = m.data?.sources
  const srcs = records?.map(toSourceRecord)
  const attachments = Array.isArray(m.data?.attachments)
    ? m.data.attachments.filter((item: unknown): item is MessageAttachment => {
      if (!item || typeof item !== 'object') return false
      const value = item as Record<string, unknown>
      return typeof value.id === 'string' && typeof value.name === 'string'
        && typeof value.media_type === 'string' && Number.isFinite(value.size)
    })
    : undefined
  const isAssistant = m.role === 'assistant'
  return {
    id: `m${i}-${m.createdAt ?? i}`, threadId,
    role: m.role === 'error' ? 'system' : m.role === 'system' ? 'system' : m.role,
    content: isAssistant ? stripThinkBlocks(m.text ?? '') : m.text ?? '',
    createdAt: new Date(m.createdAt ?? Date.now()).toISOString(),
    status: 'complete',
    incomplete: m.data?.telemetry?.stop_reason === 'aborted',
    citations: citationsFor(m.data?.citations, records),
    sources: srcs?.length ? srcs : undefined,
    followUps: m.data?.follow_ups?.length ? m.data.follow_ups : undefined,
    telemetry: m.data?.telemetry as ChatMessage['telemetry'],
    context: m.data?.context,
    guard: m.data?.guard,
    attachments: attachments?.length ? attachments : undefined,
    lineage: m.data?.lineage,
    serverId: m.id,
    model: typeof m.data?.model === 'string' ? m.data.model : undefined,
    question: m.question || undefined,
    branchOptions: branchOptions?.length ? branchOptions : undefined,
    assessment: m.data?.evaluation || m.data?.grounding ? {
      evaluation: m.data.evaluation,
      grounding: m.data.grounding,
    } : undefined,
    blocks: isAssistant && Array.isArray(m.data?.blocks) && m.data.blocks.length
      ? stripThinkFromBlocks(m.data.blocks as ContentBlock[]) : undefined
  }
}

// Turn-tree helpers (schema_v2): the backend stores every message with
// id/parent_id and an active_leaf_id; off-path siblings are alternate
// branches. These compute the active path plus per-message sibling options
// so the UI can switch branches without a second fetch.
export function activePath(nodes: RamaMessage[], leafId?: string | null): RamaMessage[] {
  const byId = new Map(nodes.filter(n => n.id).map(n => [n.id as string, n]))
  if (!leafId || !byId.has(leafId)) return nodes
  const path: RamaMessage[] = []
  let cur: string | null | undefined = leafId
  const seen = new Set<string>()
  while (cur && byId.has(cur) && !seen.has(cur)) {
    seen.add(cur)
    const node = byId.get(cur) as RamaMessage
    path.push(node)
    cur = node.parent_id
  }
  return path.reverse()
}

export function descendantTip(nodes: RamaMessage[], startId: string): string {
  // follow the (single) child chain to a leaf — branch variants each have
  // their own continuation, so the tip identifies the whole branch
  const children = new Map<string, RamaMessage[]>()
  for (const n of nodes) {
    if (n.parent_id) {
      const list = children.get(n.parent_id) ?? []
      list.push(n)
      children.set(n.parent_id, list)
    }
  }
  let cur = startId
  const seen = new Set<string>([cur])
  for (;;) {
    const kids = (children.get(cur) ?? []).filter(k => k.id && !seen.has(k.id as string))
    if (!kids.length) return cur
    kids.sort((a, b) => (a.createdAt ?? 0) - (b.createdAt ?? 0))
    cur = kids[kids.length - 1].id as string
    seen.add(cur)
  }
}

export function branchOptionsFor(nodes: RamaMessage[], path: RamaMessage[]): Map<string, import('../../types').BranchOption[]> {
  // sibling groups = messages sharing a parent_id. For each path message
  // with siblings, expose every variant's descendant tip for switching.
  const byParent = new Map<string, RamaMessage[]>()
  for (const n of nodes) {
    if (!n.id) continue
    const key = n.parent_id ?? "__root__"
    const list = byParent.get(key) ?? []
    list.push(n)
    byParent.set(key, list)
  }
  const out = new Map<string, import('../../types').BranchOption[]>()
  for (const m of path) {
    if (!m.id) continue
    const sibs = (byParent.get(m.parent_id ?? "__root__") ?? [])
      .filter(s => s.id && ["user", "assistant"].includes(s.role))
      .sort((a, b) => (a.createdAt ?? 0) - (b.createdAt ?? 0))
    if (sibs.length < 2) continue
    // only meaningful when siblings are same-role variants at the same turn
    const sameRole = sibs.filter(s => s.role === m.role)
    if (sameRole.length < 2) continue
    const options = sameRole.map((s, i) => ({
      messageId: s.id as string,
      tipId: descendantTip(nodes, s.id as string),
      index: i, total: sameRole.length,
    }))
    out.set(m.id as string, options)
  }
  return out
}

// ---------------------------------------------------------------------------
// SSE stream helper — POST /api/chat/stream, parses `data:` blocks.
// ---------------------------------------------------------------------------

export interface StreamHandlers {
  onToken?: (text: string) => void
  onReplace?: (text: string) => void
  onActivity?: (event: RamaStreamEvent) => void
  onRoute?: (route: unknown) => void
  onSources?: (sources: Source[]) => void
  onPlan?: (plan: unknown) => void
  onSaved?: (info: { conversationId: string; title?: string }) => void
  onRichUpdate?: (blocks: ContentBlock[]) => void
  onDone: (message: ChatMessage) => void
  onError?: (message: string) => void
}

export interface ChatRequestOptions {
  collectionIds?: string[] | null
  documentScope?: { documentId: string; page?: number; quote?: string }
  useKnowledge?: boolean
  depth?: 'auto' | 'brief' | 'standard' | 'detailed' | 'expanded' | 'comprehensive' | 'advanced'
  attachmentsText?: string
  attachmentIds?: string[]
  attachments?: MessageAttachment[]
  imageAttachments?: Array<{ attachment_id: string; name: string; mime_type: string; data: string }>
  projectId?: string
  regenerateMessageId?: string
  supersedesMessageId?: string
  forceNew?: boolean
  modelProfileId?: string
  routePlans?: Array<Record<string, unknown>>
}

export async function streamChat(
  body: Record<string, unknown>,
  handlers: StreamHandlers,
  threadId?: string
): Promise<() => void> {
  await ensureCsrf()
  const controller = new AbortController()
  let requestId: string | null = null
  const collected: Source[] = []
  let answer = ''
  const thinkFilter = new ThinkTagFilter()
  let doneEvent: (RamaDoneEvent & { type: 'done' }) | null = null
  let didFinish = false
  let shadowConflicts: { a?: string; b?: string; signal?: string; note?: string }[] | null = null
  let failed: string | null = null
  // RG-00.2 canonical content stream (opt-in via body.rich_stream)
  const rich = new RichReducer()
  let richActive = false
  const emitRich = () => {
    if (richActive) handlers.onRichUpdate?.(stripThinkFromBlocks(rich.ordered()))
  }

  const finish = () => {
    if (didFinish) return
    didFinish = true
    const tail = thinkFilter.finish()
    if (tail) {
      answer += tail
      handlers.onToken?.(tail)
    }
    const citations = citationsFor(doneEvent?.citations, undefined)
    const visibleAnswer = stripThinkBlocks(answer || doneEvent?.answer || '')
    handlers.onDone({
      id: `a-${Date.now()}`,
      threadId: threadId ?? String(body.conversation_id ?? 'pending'),
      role: 'assistant',
      content: visibleAnswer,
      createdAt: new Date().toISOString(),
      status: failed ? 'error' : 'complete',
      incomplete: Boolean(doneEvent?.cancelled || failed || doneEvent?.telemetry?.stop_reason === 'aborted'),
      citations,
      sources: collected.length ? collected : undefined,
      groundingStatus: doneEvent?.citation_status,
      citationTrailAdded: Boolean(doneEvent?.citation_trail_added),
      citationReport: doneEvent?.sydney?.citation_report ?? undefined,
      conflicts: doneEvent?.sydney?.conflicts ?? shadowConflicts ?? undefined,
      followUps: doneEvent?.follow_ups?.length ? doneEvent.follow_ups : undefined,
      telemetry: doneEvent?.telemetry as ChatMessage['telemetry'],
      guard: doneEvent?.guard,
      context: doneEvent?.context,
      assessment: doneEvent?.evaluation || doneEvent?.grounding ? {
        evaluation: doneEvent.evaluation,
        grounding: doneEvent.grounding,
      } : undefined,
      blocks: richActive && rich.ordered().length
        ? stripThinkFromBlocks(rich.ordered())
        : undefined
    })
    if (failed) handlers.onError?.(failed)
  }

  const run = (async () => {
    const res = await fetch('/api/chat/stream', {
      method: 'POST', credentials: 'same-origin',
      headers: authHeaders(true), body: JSON.stringify(body),
      signal: controller.signal
    })
    if (res.status === 401) handleUnauthorized()
    if (!res.ok || !res.body) throw await parseError(res)
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const { data: payloads, rest } = drainSseBlocks(buf)
      buf = rest
      for (const data of payloads) {
        const parsed = parseSsePayload(data)
        if (!parsed) continue
        const ev = parsed as RamaStreamEvent
        handlers.onActivity?.(ev)
        if (ev.type === 'start') {
          requestId = (ev as { request_id?: string }).request_id ?? null
        } else if (ev.type === 'route') {
          handlers.onRoute?.((ev as { route?: unknown }).route)
        } else if (ev.type === 'plan') {
          handlers.onPlan?.((ev as { plan?: unknown }).plan)
        } else if (ev.type === 'sources') {
          const records = (ev as { records?: RamaSourceRecord[] }).records ?? []
          const mapped = records.map(toSourceRecord)
          collected.push(...mapped)
          if (mapped.length) handlers.onSources?.(mapped)
        } else if (ev.type === 'v5') {
          // canonical content-protocol event envelope
          const inner = (ev as { event?: StreamEvent }).event
          if (inner && typeof inner === 'object') {
            richActive = true
            rich.apply(inner)
            emitRich()
          }
        } else if (ev.type === 'token') {
          const text = thinkFilter.push((ev as { text?: string }).text ?? '')
          if (text) {
            answer += text
            handlers.onToken?.(text)
          }
        } else if (ev.type === 'replace') {
          answer = stripThinkBlocks(String((ev as { text?: string }).text ?? ''))
          thinkFilter.finish()
          handlers.onReplace?.(answer)
        } else if (ev.type === 'done') {
          doneEvent = ev as RamaDoneEvent & { type: 'done' }
          if (doneEvent.answer && !answer) answer = stripThinkBlocks(doneEvent.answer)
          if (doneEvent.error) failed = doneEvent.error
          // The server's done event is the end of generation. Reconcile the
          // visible message now instead of waiting for post-answer SSE work
          // such as persistence or advisory events to close the connection.
          finish()
        } else if (ev.type === 'sydney_shadow') {
          const sh = (ev as { sydney?: { conflicts?: { a?: string; b?: string; signal?: string; note?: string }[] } }).sydney
          if (sh?.conflicts) shadowConflicts = sh.conflicts
        } else if (ev.type === 'error') {
          failed = (ev as { error?: string }).error ?? 'Stream error'
        } else if (ev.type === 'saved') {
          const saved = ev as { conversation_id?: string; title?: string; error?: string }
          if (saved.error) failed = saved.error
          else if (saved.conversation_id) {
            handlers.onSaved?.({ conversationId: saved.conversation_id, title: saved.title })
          }
        }
      }
    }
  })()

  // reconnect recovery: replay buffered v5 events AND token text for this
  // request so a dropped connection loses neither blocks nor answer text
  const replayBuffered = async () => {
    if (!requestId) return
    try {
      const replay = await rama<{
        events?: (StreamEvent | ReplacementReplayEvent)[]
        tokens?: string
      }>(
        `/api/chat/${requestId}/events`)
      let touched = false
      for (const ev of replay.events ?? []) {
        if (isReplacementReplayEvent(ev)) {
          answer = stripThinkBlocks(ev.text ?? '')
          handlers.onReplace?.(answer)
        } else {
          rich.apply(ev)
          touched = true
        }
      }
      if (touched) emitRich()
      // token replay is the full emitted text; merge keeps the suffix the
      // client never saw so onToken appends exactly the missing tail
      const merged = mergeTokenReplay(answer, stripThinkBlocks(replay.tokens ?? ''))
      if (merged) {
        answer = merged.merged
        if (merged.suffix) handlers.onToken?.(merged.suffix)
      }
    } catch { /* replay unavailable — keep partial state */ }
  }

  run.then(async () => {
    // clean connection drop (no done event, no error): still reconcile
    // whatever the backend buffered before finishing
    if (!doneEvent && !controller.signal.aborted) {
      failed = failed ?? 'Connection closed before the answer completed'
      await replayBuffered()
    }
    finish()
  }).catch(async (err: unknown) => {
    if (controller.signal.aborted) {
      // user-initiated stop: still emit whatever was collected
      finish()
      return
    }
    failed = err instanceof Error ? err.message : 'Stream failed'
    await replayBuffered()
    finish()
  })

  return () => {
    controller.abort()
    if (requestId) {
      void rama(`/api/chat/${requestId}/cancel`, { method: 'POST', body: {} })
        .catch(() => { /* request may already be finished */ })
    }
  }
}

// ---------------------------------------------------------------------------
// adapter — flat surface mirroring the previous mockApi contract
// ---------------------------------------------------------------------------

export const PENDING = 'pending:'

/**
 * Sources domain — knowledge collections, retrieval records, source Q&A.
 * Extracted from ramaAdapter; composes on ./chatKit + ../http.
 */
import { rama, timedFetch, LONG_TIMEOUT_MS } from '../http'
import {
  streamChat, toSourceRecord, sourceRegistry, registerSource,
  docKindToType, sourceDisplayText, citationsFor, sourceCollections, citeDocIds,
} from '../chatKit'
import type { Source, SourceAnnotation, Citation } from '../../../types'

export const sourceApi = {
  async listSources(_threadId?: string): Promise<Source[]> {
    const collections = await rama<{ collection_id: string; name?: string }[]>('/api/knowledge/collections')
    const out: Source[] = []
    for (const col of collections ?? []) {
      {
        // A failed collection read must fail the whole list — silently
        // skipping would make an incomplete result look complete.
        const docs = await rama<Record<string, unknown>[]>(`/api/knowledge/collections/${col.collection_id}/documents`)
        for (const d of docs ?? []) {
          const id = String(d.document_id ?? '')
          if (!id) continue
          const created = typeof d.created_at === 'number' ? d.created_at : null
          out.push(registerSource({
            id,
            title: String(d.name ?? d.filename ?? id),
            publisher: col.name,
            type: docKindToType(d.kind),
            date: created ? new Date(created * 1000).toISOString() : undefined,
            reliability: 'medium',
            excerpt: '',
            annotations: []
          }))
        }
      }
    }
    return out
  },
  async getSource(id: string): Promise<Source> {
    const known = sourceRegistry.get(id)
    let doc: Record<string, unknown>
    try {
      doc = await rama<Record<string, unknown>>(`/api/knowledge/documents/${id}`)
    } catch {
      // cite_id-style stream sources aren't document ids — serve the record
      // the stream already registered instead of failing.
      if (known) return known
      throw new Error('This source is not available anymore.')
    }
    const collectionId = typeof doc.collection_id === 'string' ? doc.collection_id : undefined
    if (collectionId) sourceCollections.set(id, collectionId)
    const created = typeof doc.created_at === 'number' ? doc.created_at : null
    let content = known?.content ?? ''
    let excerpt = known?.excerpt ?? ''
    try {
      const preview = await rama<{ text?: string; content?: string; excerpt?: string }>(
        `/api/knowledge/documents/${id}/preview`)
      content = preview.text ?? preview.content ?? content
      excerpt = excerpt || (content ?? '').slice(0, 280)
    } catch { /* preview unavailable — registry excerpt still works */ }
    return registerSource({
      id,
      title: String(doc.name ?? doc.filename ?? known?.title ?? id),
      publisher: known?.publisher,
      type: doc.kind ? docKindToType(doc.kind) : (known?.type ?? 'doc'),
      date: created ? new Date(created * 1000).toISOString() : known?.date,
      reliability: 'medium',
      excerpt: excerpt || (content ?? '').slice(0, 280),
      content: content || undefined,
      annotations: known?.annotations ?? []
    })
  },
  async askSource(sourceId: string, question: string): Promise<{ answer: string }> {
    // Scope the question to the source's collection when we can resolve it;
    // cite_id records map back to their document via citeDocIds.
    let collectionId = sourceCollections.get(sourceId)
    const docId = citeDocIds.get(sourceId) ?? sourceId
    if (!collectionId) {
      try {
        const doc = await rama<Record<string, unknown>>(`/api/knowledge/documents/${docId}`)
        if (typeof doc.collection_id === 'string') {
          collectionId = doc.collection_id
          sourceCollections.set(sourceId, collectionId)
          sourceCollections.set(docId, collectionId)
        }
      } catch { /* fall through to fail-closed below */ }
    }
    // Fail closed: a source-scoped question must never degrade into an
    // unscoped knowledge search. 422 -> 'validation' at the boundary.
    if (!collectionId) {
      const err = new Error('Source scope could not be resolved.') as Error & { status?: number }
      err.status = 422
      throw err
    }
    const known = sourceRegistry.get(sourceId)
    const scoped = `About the source “${known?.title ?? sourceId}”: ${question}`
    let answer = ''
    let streamError: Error | null = null
    await new Promise<void>((resolve) => {
      void streamChat({
        question: scoped,
        conversation_id: null, depth: 'auto', use_knowledge: true,
        collection_ids: [collectionId], save: false
      }, {
        onToken: (t) => { answer += t },
        onDone: () => resolve(),
        onError: (e) => { streamError = new Error(typeof e === 'string' && e ? e : 'stream failed'); resolve() }
      }).catch((e) => { streamError = e instanceof Error ? e : new Error('stream failed'); resolve() })
    })
    // Stream failure must never masquerade as a completed answer —
    // partial tokens are discarded, not returned as success.
    if (streamError) throw streamError
    if (!answer) throw new Error('The source could not be queried.')
    return { answer }
  },
  async annotate(sourceId: string, annotation: Omit<SourceAnnotation, 'id' | 'createdAt'>): Promise<SourceAnnotation> {
    // Annotations map to v4 evidence ledger entries (append-only, unreviewed).
    await rama('/api/v4/evidence/entries', {
      body: {
        object_type: 'source', object_id: sourceId, entry_type: 'annotation',
        extraction_method: 'user',
        detail: JSON.stringify({ tag: annotation.tag, note: annotation.note, quote: annotation.quote })
      }
    })
    return { ...annotation, id: `ann-${Date.now()}`, createdAt: new Date().toISOString() }
  },

}

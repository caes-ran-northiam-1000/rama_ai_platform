// RG-00.2 — canonical content protocol (frontend mirror of
// rama_server/v5/content/protocol.py). Framework-independent reducer;
// the renderer consumes ordered ContentBlock[] with stable ids.

export interface ContentBlock {
  block_id: string
  type: string
  schema_version: string
  state: 'streaming' | 'complete' | 'error'
  text: string
  data: Record<string, unknown>
  provenance: Record<string, unknown>
  truncated: boolean
}

export interface StreamEvent {
  type: string
  seq: number
  block_id?: string | null
  data: Record<string, unknown>
  ts?: number
}

const MAX_BLOCK_TEXT = 200_000
const MAX_BLOCKS = 500

export class RichReducer {
  blocks = new Map<string, ContentBlock>()
  order: string[] = []
  private textBuf = new Map<string, string>()
  private overflowed = new Set<string>()
  finalized = false

  private cap(bid: string, text: string): { text: string; trunc: boolean } {
    if (text.length > MAX_BLOCK_TEXT) {
      this.overflowed.add(bid)
      return { text: text.slice(0, MAX_BLOCK_TEXT), trunc: true }
    }
    return { text, trunc: this.overflowed.has(bid) }
  }

  private room(bid: string): boolean {
    return this.blocks.has(bid) || this.order.length < MAX_BLOCKS
  }

  private upsert(bid: string, patch: Partial<ContentBlock>): ContentBlock {
    const prev = this.blocks.get(bid)
    const blk: ContentBlock = {
      block_id: bid,
      type: prev?.type ?? 'markdown',
      schema_version: prev?.schema_version ?? 'v5.content/1',
      state: patch.state ?? prev?.state ?? 'complete',
      text: patch.text ?? prev?.text ?? '',
      data: patch.data ?? prev?.data ?? {},
      provenance: patch.provenance ?? prev?.provenance ?? {},
      truncated: patch.truncated ?? prev?.truncated ?? false,
      ...patch
    }
    this.blocks.set(bid, blk)
    if (!this.order.includes(bid)) this.order.push(bid)
    return blk
  }

  apply(ev: StreamEvent): ContentBlock | null {
    if (this.finalized && ev.type !== 'done') return null
    const bid = ev.block_id ?? undefined
    const d = ev.data ?? {}
    if (ev.type === 'done') return this.finalize(d)
    if (ev.type === 'block.delta' && bid) {
      if (!this.room(bid)) return null
      const raw = (this.textBuf.get(bid) ?? '') + String(d.text ?? '')
      const { text, trunc } = this.cap(bid, raw)
      this.textBuf.set(bid, text)
      return this.upsert(bid, { state: 'streaming', text, truncated: trunc })
    }
    if ((ev.type === 'block.start' || ev.type === 'block.update') && bid) {
      if (!this.room(bid)) return null
      const prev = this.blocks.get(bid)
      const rawText = String(d.text ?? prev?.text ?? '')
      const trunc = rawText.length > MAX_BLOCK_TEXT || this.overflowed.has(bid)
      if (rawText.length > MAX_BLOCK_TEXT) this.overflowed.add(bid)
      return this.upsert(bid, {
        type: String(d.type ?? prev?.type ?? 'markdown'),
        state: ev.type === 'block.start' ? 'streaming'
          : (String(d.state ?? 'streaming') as ContentBlock['state']),
        text: rawText.slice(0, MAX_BLOCK_TEXT), truncated: trunc,
        data: (d.data as Record<string, unknown>) ?? prev?.data ?? {},
        provenance: (d.provenance as Record<string, unknown>) ?? prev?.provenance ?? {}
      })
    }
    if (ev.type === 'block.complete' && bid) {
      if (!this.room(bid)) return null
      const prev = this.blocks.get(bid)
      const rawText = String(d.text ?? prev?.text ?? this.textBuf.get(bid) ?? '')
      const trunc = rawText.length > MAX_BLOCK_TEXT || this.overflowed.has(bid)
      if (rawText.length > MAX_BLOCK_TEXT) this.overflowed.add(bid)
      const blk = this.upsert(bid, {
        type: String(d.type ?? prev?.type ?? 'markdown'),
        state: 'complete', text: rawText.slice(0, MAX_BLOCK_TEXT),
        truncated: trunc,
        data: (d.data as Record<string, unknown>) ?? prev?.data ?? {},
        provenance: (d.provenance as Record<string, unknown>) ?? prev?.provenance ?? {}
      })
      this.textBuf.delete(bid)
      return blk
    }
    if (ev.type === 'block.error' && bid) {
      if (!this.room(bid)) return null
      const prev = this.blocks.get(bid)
      const blk = this.upsert(bid, {
        type: prev?.type ?? 'markdown', state: 'error',
        text: (prev?.text ?? '').slice(0, MAX_BLOCK_TEXT),
        truncated: this.overflowed.has(bid),
        data: { ...(prev?.data ?? {}), error: String(d.error ?? '') }
      })
      this.textBuf.delete(bid)
      return blk
    }
    return null
  }

  private finalize(d: Record<string, unknown>): ContentBlock | null {
    if (this.finalized) return null
    this.finalized = true
    const answer = String(d.answer ?? '')
    const bid = 'answer'
    if (answer) {
      const { text, trunc } = this.cap(bid, answer)
      return this.upsert(bid, {
        type: 'markdown', state: 'complete', text,
        truncated: trunc || this.overflowed.has(bid)
      })
    }
    const prev = this.blocks.get(bid)
    if (prev && prev.state === 'streaming') {
      return this.upsert(bid, { state: 'complete' })
    }
    return null
  }

  ordered(): ContentBlock[] {
    return this.order.map(id => this.blocks.get(id)).filter((b): b is ContentBlock => !!b)
  }
}

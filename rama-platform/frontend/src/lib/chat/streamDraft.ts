// Shared streaming-draft lifecycle for chat sends and regenerations.
// Owns the rAF-batched token/block flushes, the transient activity note,
// and the draft→final swap so runSend and regenerate behave identically.
import type { ChatMessage } from '../../types'
import type { ContentBlock } from '../rich/protocol'
import { activityEventFromStream, reduceActivityGroup } from './activity'
import { stripThinkBlocks, stripThinkFromBlocks, ThinkTagFilter } from './thinkFilter'

export const STREAMING_ID = 'streaming'

type SetMessages = (fn: (prev: ChatMessage[]) => ChatMessage[]) => void

const patchDraft = (setMessages: SetMessages, id: string,
                     patch: (m: ChatMessage) => ChatMessage) =>
  setMessages(prev => prev.map(m => m.id === id ? patch(m) : m))

export class StreamDraft {
  /** Full accumulated answer text (mirrors what the user sees). */
  content = ''
  private pendingTokens = ''
  private pendingBlocks: ContentBlock[] | null = null
  private tokenRaf = 0
  private blockRaf = 0
  private transient: Partial<ChatMessage> = {}
  private disposed = false
  private sawFirstFinalText = false
  private thinkFilter = new ThinkTagFilter()

  constructor(
    private readonly setMessages: SetMessages,
    private readonly isLive: () => boolean,
  ) {}

  /** Transient fields shown only while the draft streams (e.g. streamNote). */
  setActivity(note?: string) {
    this.transient = { ...this.transient, streamNote: note || undefined }
    if (this.disposed || !this.isLive()) return
    const snap = this.transient
    patchDraft(this.setMessages, STREAMING_ID, m => ({ ...m, ...snap }))
  }

  onActivity(raw: unknown) {
    if (this.disposed || !this.isLive()) return
    const event = activityEventFromStream(raw)
    if (!event) return
    patchDraft(this.setMessages, STREAMING_ID, m => ({
      ...m,
      activity: reduceActivityGroup(m.activity, event),
    }))
  }

  onToken(token: string) {
    if (this.disposed || !this.isLive()) return
    const visible = this.thinkFilter.push(token)
    if (!visible) return
    if (!this.sawFirstFinalText) {
      this.sawFirstFinalText = true
      patchDraft(this.setMessages, STREAMING_ID, m => ({
        ...m,
        activity: reduceActivityGroup(m.activity, { type: 'final_text' }),
      }))
    }
    this.content += visible
    // first real token ends the "planning/reading sources" status line
    if (this.transient.streamNote) this.setActivity(undefined)
    this.pendingTokens += visible
    if (this.tokenRaf) return
    this.tokenRaf = requestAnimationFrame(() => {
      this.tokenRaf = 0
      if (this.disposed || !this.isLive()) return
      const chunk = this.pendingTokens
      this.pendingTokens = ''
      patchDraft(this.setMessages, STREAMING_ID,
        m => ({ ...m, ...this.transient, content: m.content + chunk }))
    })
  }

  /** Replace the streamed draft with the server's cleaned final text. */
  onReplace(text: string) {
    if (this.disposed || !this.isLive()) return
    if (this.tokenRaf) { cancelAnimationFrame(this.tokenRaf); this.tokenRaf = 0 }
    this.pendingTokens = ''
    this.thinkFilter = new ThinkTagFilter()
    this.content = stripThinkBlocks(text)
    patchDraft(this.setMessages, STREAMING_ID,
      m => ({ ...m, ...this.transient, content: this.content }))
  }

  onRichUpdate(blocks: ContentBlock[]) {
    if (this.disposed || !this.isLive()) return
    this.pendingBlocks = stripThinkFromBlocks(blocks)
    if (this.blockRaf) return
    this.blockRaf = requestAnimationFrame(() => {
      this.blockRaf = 0
      if (this.disposed || !this.isLive()) return
      const snapshot = this.pendingBlocks
      this.pendingBlocks = null
      patchDraft(this.setMessages, STREAMING_ID,
        m => ({ ...m, blocks: snapshot ?? m.blocks }))
    })
  }

  /** Swap the streaming draft for the final message, flushing leftovers. */
  finish(final: ChatMessage, threadId: string) {
    this.dispose()
    this.setMessages(prev => prev.map(m => m.id === STREAMING_ID ? {
      ...final,
      content: stripThinkBlocks(final.content),
      blocks: final.blocks ? stripThinkFromBlocks(final.blocks) : undefined,
      threadId: m.threadId ?? threadId,
      clientKey: m.clientKey,
      followUps: final.followUps?.length ? final.followUps : undefined,
      activity: reduceActivityGroup(m.activity, {
        type: final.status === 'error' ? 'error' : 'final',
      }),
    } : m))
  }

  /** Cancel pending flushes without touching message state. */
  dispose() {
    this.disposed = true
    if (this.tokenRaf) { cancelAnimationFrame(this.tokenRaf); this.tokenRaf = 0 }
    if (this.blockRaf) { cancelAnimationFrame(this.blockRaf); this.blockRaf = 0 }
    this.pendingTokens = ''
    this.pendingBlocks = null
  }
}

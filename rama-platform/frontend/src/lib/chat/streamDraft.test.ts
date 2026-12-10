import { describe, expect, it, vi } from 'vitest'
import type { ChatMessage } from '../../types'
import { createActivityGroup } from './activity'
import { STREAMING_ID, StreamDraft } from './streamDraft'

describe('StreamDraft', () => {
  it('never puts think-tag content into the streamed or completed message', () => {
    let messages: ChatMessage[] = [{
      id: STREAMING_ID,
      threadId: 'thread',
      role: 'assistant',
      content: '',
      createdAt: new Date().toISOString(),
      status: 'streaming',
    }]
    let flush: FrameRequestCallback | undefined
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      flush = callback
      return 1
    })
    vi.stubGlobal('cancelAnimationFrame', () => undefined)
    const draft = new StreamDraft(update => { messages = update(messages) }, () => true)

    draft.onToken('Public <thi')
    draft.onToken('nk>secret self-talk')
    draft.onToken('</think> visible answer')
    flush?.(0)

    expect(messages[0].content).toBe('Public  visible answer')
    draft.finish({
      ...messages[0],
      content: 'Visible <think>unclosed private text',
      status: 'complete',
    }, 'thread')
    expect(messages[0].content).toBe('Visible ')
  })

  it('wires live stream activity into the draft and preserves it on completion', () => {
    let messages: ChatMessage[] = [{
      id: STREAMING_ID,
      threadId: 'thread',
      role: 'assistant',
      content: '',
      createdAt: new Date().toISOString(),
      status: 'streaming',
      activity: createActivityGroup(),
    }]
    const draft = new StreamDraft(update => { messages = update(messages) }, () => true)

    draft.onActivity({ type: 'start' })
    draft.onActivity({ type: 'plan', plan: { private: 'do not show' } })
    draft.onActivity({ type: 'sources', records: [{}, {}] })
    draft.onToken('Visible answer')

    expect(messages[0].activity?.order).toEqual(['planning', 'sources', 'writing'])
    expect(messages[0].activity?.expanded).toBe(false)
    expect(messages[0].activity?.itemsById.planning.label).toBe('Identifying the key points')
    expect(JSON.stringify(messages[0].activity)).not.toContain('do not show')

    draft.finish({
      ...messages[0],
      content: 'Visible answer',
      status: 'complete',
    }, 'thread')

    expect(messages[0].activity?.status).toBe('complete')
    expect(messages[0].activity?.expanded).toBe(false)
  })
})

import { afterEach, describe, expect, it, vi } from 'vitest'
import { streamChat, toMessage } from './chatKit'
import { setCsrfToken } from './http'

const sseResponse = (events: unknown[]) => new Response(
  new ReadableStream({
    start(controller) {
      const body = events.map(event => `data: ${JSON.stringify(event)}\n\n`).join('')
      controller.enqueue(new TextEncoder().encode(body))
      controller.close()
    },
  }),
  { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
)

describe('chatKit think filtering', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    setCsrfToken(null)
  })

  describe('chat attachment mapping', () => {
    it('restores persisted message attachment references', () => {
      const attachment = {
        id: 'att_0123456789abcdef0123456789abcdef',
        name: 'brief.pdf',
        media_type: 'application/pdf',
        size: 2048,
      }

      const message = toMessage('chat_1', {
        role: 'user',
        text: 'Summarize this.',
        data: { attachments: [attachment] },
      }, 0)

      expect(message.attachments).toEqual([attachment])
    })

    it('ignores malformed persisted attachment metadata', () => {
      const message = toMessage('chat_1', {
        role: 'user',
        text: 'Summarize this.',
        data: { attachments: [{ id: '../outside', name: 'bad.pdf', media_type: 1, size: 'large' }] },
      }, 0)

      expect(message.attachments).toBeUndefined()
    })
  })

  it('filters chunked thinking from token callbacks and the final response', async () => {
    setCsrfToken('test-csrf')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(sseResponse([
      { type: 'token', text: 'Good ' },
      { type: 'token', text: '<thi' },
      { type: 'token', text: 'nk>private talk</think> final' },
      { type: 'done', answer: 'Good <think>private talk</think> final' },
    ])))
    const received: string[] = []
    let response: string | undefined
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onToken: text => received.push(text),
        onDone: message => {
          response = message.content
          resolve()
        },
      }, 'thread')
    })

    await done

    expect(received.join('')).toBe('Good  final')
    expect(response).toBe('Good  final')
    expect(received.join('')).not.toContain('private')
  })

  it('filters the reported planning text with escaped closing tags from stream and done', async () => {
    setCsrfToken('test-csrf')
    const raw = '<think>We need to write an essay about this. &lt;/think&gt;The answer is 42.'
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(sseResponse([
      { type: 'token', text: '<think>We need to write an essay about this. ' },
      { type: 'token', text: '&lt;/think&gt;The answer is 42.' },
      { type: 'done', answer: raw },
    ])))
    const received: string[] = []
    let response: string | undefined
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onToken: text => received.push(text),
        onDone: message => {
          response = message.content
          resolve()
        },
      }, 'thread')
    })

    await done

    expect(received.join('')).toBe('The answer is 42.')
    expect(response).toBe('The answer is 42.')
    expect(received.join('')).not.toContain('We need')
    expect(response).not.toContain('&lt;/think&gt;')
  })

  it('sanitizes escaped reasoning from reconnect replay tokens', async () => {
    setCsrfToken('test-csrf')
    const replayText = '&lt;think&gt;We need to write an essay about this.&lt;/think&gt;The answer is 42.'
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(sseResponse([
        { type: 'start', request_id: 'replay-request' },
        { type: 'token', text: '&lt;think&gt;We need to write an essay about this.' },
      ]))
      .mockResolvedValueOnce(new Response(JSON.stringify({ tokens: replayText }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })))
    const received: string[] = []
    let response: string | undefined
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onToken: text => received.push(text),
        onDone: message => {
          response = message.content
          resolve()
        },
      }, 'thread')
    })

    await done

    expect(received.join('')).toBe('The answer is 42.')
    expect(response).toBe('The answer is 42.')
  })

  it('sanitizes rich stream blocks and assistant history without changing source records', async () => {
    setCsrfToken('test-csrf')
    const raw = '<think>We need to write an essay.&lt;/think&gt;The answer is 42.'
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(sseResponse([
      { type: 'v5', event: { type: 'block.start', seq: 0, block_id: 'p', data: { type: 'paragraph' } } },
      { type: 'v5', event: { type: 'block.delta', seq: 1, block_id: 'p', data: { text: raw } } },
      { type: 'v5', event: { type: 'block.complete', seq: 2, block_id: 'p', data: {} } },
      { type: 'done', answer: raw },
    ])))
    const streamed: string[] = []
    let finalBlocks: string[] = []
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onRichUpdate: blocks => streamed.push(...blocks.map(block => block.text)),
        onDone: message => {
          finalBlocks = message.blocks?.map(block => block.text) ?? []
          resolve()
        },
      }, 'thread')
    })

    await done

    expect(streamed).toContain('The answer is 42.')
    expect(streamed.join('')).not.toContain('We need')
    expect(finalBlocks).toEqual(['The answer is 42.'])

    const savedMessage = {
      role: 'assistant' as const,
      text: raw,
      data: {
        blocks: [{
          block_id: 'saved',
          type: 'paragraph',
          schema_version: 'v5.content/1',
          state: 'complete' as const,
          text: raw,
          data: { caption: raw },
          provenance: {},
          truncated: false,
        }],
      },
    }
    const mapped = toMessage('thread', savedMessage, 0)
    const mappedBlock = mapped.blocks?.[0]
    if (!mappedBlock) throw new Error('Expected the saved rich block')
    expect(mapped.content).toBe('The answer is 42.')
    expect(mappedBlock.text).toBe('The answer is 42.')
    expect(mappedBlock.data?.caption).toBe('The answer is 42.')
    expect(savedMessage.text).toBe(raw)
  })
})

describe('chatKit activity events', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    setCsrfToken(null)
  })

  it('forwards actual chat SSE events to the activity reducer path', async () => {
    setCsrfToken('test-csrf')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(sseResponse([
      { type: 'start', request_id: 'request-1', conversation_id: 'thread' },
      { type: 'plan', plan: { private: 'do not render' } },
      { type: 'sources', records: [{}, {}] },
      { type: 'token', text: 'Answer' },
      { type: 'done', answer: 'Answer' },
    ])))
    const activityTypes: string[] = []
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onActivity: event => activityTypes.push(event.type),
        onDone: () => resolve(),
      }, 'thread')
    })

    await done

    expect(activityTypes).toEqual(['start', 'plan', 'sources', 'token', 'done'])
  })

  it('finishes the visible response on done without waiting for stream close', async () => {
    setCsrfToken('test-csrf')
    let release!: () => void
    const heldOpen = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(
          `data: ${JSON.stringify({ type: 'token', text: 'Ready.' })}\n\n` +
          `data: ${JSON.stringify({ type: 'done', answer: 'Ready.' })}\n\n`,
        ))
        release = () => controller.close()
      },
    })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(heldOpen, {
      status: 200, headers: { 'Content-Type': 'text/event-stream' },
    })))
    let response: string | undefined
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onDone: message => {
          response = message.content
          resolve()
        },
      }, 'thread')
    })

    await done
    expect(response).toBe('Ready.')
    release()
  })
})

describe('chatKit replacement events', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    setCsrfToken(null)
  })

  it('replaces streamed draft text with the cleaned final answer', async () => {
    setCsrfToken('test-csrf')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(sseResponse([
      { type: 'token', text: 'Draft <think>private text' },
      { type: 'replace', text: 'Clean final answer' },
      { type: 'done', answer: 'Clean final answer' },
    ])))
    const tokens: string[] = []
    const replacements: string[] = []
    let response: string | undefined
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onToken: text => tokens.push(text),
        onReplace: text => replacements.push(text),
        onDone: message => {
          response = message.content
          resolve()
        },
      }, 'thread')
    })

    await done

    expect(tokens.join('')).toBe('Draft ')
    expect(replacements).toEqual(['Clean final answer'])
    expect(response).toBe('Clean final answer')
  })

  it('replays a replacement without restoring the superseded draft', async () => {
    setCsrfToken('test-csrf')
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(sseResponse([
        { type: 'start', request_id: 'replace-replay' },
        { type: 'token', text: 'Old draft' },
      ]))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        events: [{ type: 'replace', text: 'Clean final answer' }],
        tokens: 'Clean final answer',
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })))
    const tokens: string[] = []
    const replacements: string[] = []
    let response: string | undefined
    const done = new Promise<void>(resolve => {
      void streamChat({}, {
        onToken: text => tokens.push(text),
        onReplace: text => replacements.push(text),
        onDone: message => {
          response = message.content
          resolve()
        },
      }, 'thread')
    })

    await done

    expect(tokens).toEqual(['Old draft'])
    expect(replacements).toEqual(['Clean final answer'])
    expect(response).toBe('Clean final answer')
  })
})

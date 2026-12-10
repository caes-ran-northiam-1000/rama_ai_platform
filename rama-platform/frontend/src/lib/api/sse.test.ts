import { describe, expect, it } from 'vitest'
import { drainSseBlocks, parseSsePayload, mergeTokenReplay } from './sse'

const frame = (obj: unknown) => `data: ${JSON.stringify(obj)}\n\n`

describe('drainSseBlocks', () => {
  it('splits complete blocks and keeps a partial tail', () => {
    const buf = frame({ type: 'start' }) + 'data: {"type":"tok'
    const { data, rest } = drainSseBlocks(buf)
    expect(data).toEqual([JSON.stringify({ type: 'start' })])
    expect(rest).toBe('data: {"type":"tok')
  })

  it('joins multi-line data payloads', () => {
    const buf = 'data: {"type":"token",\ndata: "text":"hi"}\n\n'
    const { data } = drainSseBlocks(buf)
    expect(JSON.parse(data[0])).toEqual({ type: 'token', text: 'hi' })
  })

  it('ignores comment/heartbeat lines and empty blocks', () => {
    const buf = ': keep-alive\n\ndata: {"type":"done"}\n\n\n\n'
    const { data } = drainSseBlocks(buf)
    expect(data).toEqual([JSON.stringify({ type: 'done' })])
  })

  it('handles a block split across arbitrary chunk boundaries', () => {
    const payload = frame({ type: 'token', text: 'hello world' })
    let buf = ''
    const got: string[] = []
    for (const ch of payload) {
      buf += ch
      const { data, rest } = drainSseBlocks(buf)
      buf = rest
      got.push(...data)
    }
    expect(got).toEqual([JSON.stringify({ type: 'token', text: 'hello world' })])
  })
})

describe('parseSsePayload', () => {
  it('parses object payloads and rejects junk', () => {
    expect(parseSsePayload('{"type":"done"}')).toEqual({ type: 'done' })
    expect(parseSsePayload('not json')).toBeNull()
    expect(parseSsePayload('[1,2]')).toBeNull()
    expect(parseSsePayload('"str"')).toBeNull()
  })
})

describe('mergeTokenReplay', () => {
  it('returns only the missing suffix when local text is a prefix', () => {
    expect(mergeTokenReplay('Hello', 'Hello world'))
      .toEqual({ merged: 'Hello world', suffix: ' world' })
  })

  it('returns empty suffix when fully caught up', () => {
    expect(mergeTokenReplay('same', 'same')).toEqual({ merged: 'same', suffix: '' })
  })

  it('returns null for empty replay', () => {
    expect(mergeTokenReplay('partial', '')).toBeNull()
  })

  it('falls back to common prefix on divergence', () => {
    const r = mergeTokenReplay('abcXdef', 'abcdef')
    expect(r?.merged).toBe('abcdef')
    expect(r?.suffix).toBe('def')
  })

  it('returns null when nothing matches', () => {
    expect(mergeTokenReplay('xyz', 'abc')).toBeNull()
  })
})

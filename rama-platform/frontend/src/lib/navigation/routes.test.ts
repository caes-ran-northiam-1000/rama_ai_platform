import { describe, expect, it } from 'vitest'
import { parseRoute, sourceDocumentPath } from './routes'

describe('standalone source document route', () => {
  it('encodes document ids in the URL and decodes them on direct navigation', () => {
    expect(sourceDocumentPath('doc 123')).toBe('/sources/document/doc%20123')
    expect(parseRoute('/sources/document/doc%20123')).toEqual({
      view: 'sources',
      sourceDocumentId: 'doc 123',
    })
  })

  it('recovers malformed document routes to the Sources surface', () => {
    expect(parseRoute('/sources/document/%E0%A4%A')).toEqual({ view: 'sources' })
    expect(parseRoute('/sources/document/')).toBeNull()
  })

  it('unwraps old multiply-stringified pending chat IDs', () => {
    const pendingId = 'pending:3fd3c2c9:New chat'
    const oldPathId = encodeURIComponent(JSON.stringify(
      JSON.stringify(JSON.stringify(pendingId)),
    ))
    expect(parseRoute(`/chat/${oldPathId}`)).toEqual({
      view: 'chat', threadId: pendingId,
    })
  })
})

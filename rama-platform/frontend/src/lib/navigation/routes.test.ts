import { describe, expect, it } from 'vitest'
import { NAV_GROUPS, navGroupsFor, parseRoute, sourceDocumentPath } from './routes'

describe('standalone source document route', () => {
  it('routes the Files & Attachments workspace from a direct URL', () => {
    expect(parseRoute('/files')).toEqual({ view: 'files' })
    expect(navGroupsFor(null).find(group => group.id === 'work')?.items
      .some(item => item.view === 'files')).toBe(true)
  })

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

  describe('Apps and Accessories workspace routes', () => {
    it('places app pages under the category immediately after Work', () => {
      expect(parseRoute('/pastetome')).toEqual({ view: 'pastetome' })
      expect(parseRoute('/my-presentations')).toEqual({ view: 'presentations' })
      expect(parseRoute('/let-the-self-be-reminded')).toEqual({ view: 'let-the-self-be-reminded' })
      expect(NAV_GROUPS.findIndex(group => group.id === 'apps-accessories'))
        .toBe(NAV_GROUPS.findIndex(group => group.id === 'work') + 1)
      expect(navGroupsFor(null).find(group => group.id === 'apps-accessories')?.items.map(item => item.title))
        .toEqual(['PasteToMe', 'My Presentations', 'Let The Self Be Reminded'])
    })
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

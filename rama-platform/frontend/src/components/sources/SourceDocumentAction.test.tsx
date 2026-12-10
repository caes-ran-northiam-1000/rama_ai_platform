import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { parseRoute } from '../../lib/navigation/routes'
import SourceDocumentAction from './SourceDocumentAction'

afterEach(() => {
  window.history.pushState(null, '', '/')
})

describe('SourceDocumentAction', () => {
  it('shows one Preview and edit action for eligible records and opens the standalone route', () => {
    render(<SourceDocumentAction className="button" documentId="doc-123"
      documentName="notes.md" editable />)
    let popped = false
    window.addEventListener('popstate', () => { popped = true }, { once: true })

    expect(screen.getAllByRole('button')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Preview and edit notes.md' }))

    expect(window.location.pathname).toBe('/sources/document/doc-123')
    expect(popped).toBe(true)
    expect(parseRoute(window.location.pathname)).toEqual({
      view: 'sources',
      sourceDocumentId: 'doc-123',
    })
  })

  it('keeps unsupported records preview-only with one action', () => {
    render(<SourceDocumentAction className="button" documentId="doc-456"
      documentName="report.pdf" editable={false} />)

    expect(screen.getAllByRole('button')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Preview report.pdf' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /edit/i })).toBeNull()
  })
})

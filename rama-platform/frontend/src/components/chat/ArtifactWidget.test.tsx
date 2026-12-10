// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import ArtifactWidget from './ArtifactWidget'

beforeEach(() => { vi.restoreAllMocks() })

describe('ArtifactWidget', () => {
  it('renders typed header with format + size badges', () => {
    render(<ArtifactWidget kind="pdf" title="report.pdf" format="pdf"
      bytes={2048} downloadUrl="/dl/report.pdf" />)
    expect(screen.getByLabelText(/PDF: report\.pdf/)).toBeInTheDocument()
    expect(screen.getByText('PDF')).toBeInTheDocument()
    expect(screen.getByText('2.0 KB')).toBeInTheDocument()
  })

  it('infers kind from mime when kind absent', () => {
    render(<ArtifactWidget title="clip" mime="audio/mpeg" />)
    expect(screen.getByLabelText(/Audio: clip/)).toBeInTheDocument()
  })

  it('options menu offers download/copy actions and closes on Escape', () => {
    const write = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText: write } })
    render(<ArtifactWidget kind="file" title="data.csv"
      downloadUrl="/dl/data.csv" artifactId="art_1" />)
    fireEvent.click(screen.getByLabelText('Options for data.csv'))
    expect(screen.getByRole('menuitem', { name: 'Download' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Copy link' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Copy artifact ID' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitem', { name: 'Copy artifact ID' }))
    expect(write).toHaveBeenCalledWith('art_1')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('falls back to Copy title when no url/id', () => {
    render(<ArtifactWidget kind="generic" title="notes" />)
    fireEvent.click(screen.getByLabelText('Options for notes'))
    expect(screen.getByRole('menuitem', { name: 'Copy title' })).toBeInTheDocument()
  })
})

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AttachmentPreviewPanel from './AttachmentPreviewPanel'

const mocks = vi.hoisted(() => ({
  close: vi.fn(),
  getAttachment: vi.fn(),
  attachmentContentUrl: vi.fn(),
  state: {
    previewAttachment: {
      id: 'attachment-1',
      name: 'notes.md',
      media_type: 'text/markdown',
      size: 1536,
    },
  },
}))

vi.mock('../../lib/store/AppStore', () => ({
  useAppActions: () => ({ closeAttachmentPreview: mocks.close }),
  useAppState: (selector: (state: typeof mocks.state) => unknown) =>
    selector(mocks.state),
}))

vi.mock('../../lib/api/client', () => ({
  api: {
    chat: {
      getAttachment: mocks.getAttachment,
      attachmentContentUrl: mocks.attachmentContentUrl,
    },
  },
}))

vi.mock('../common/Icon', () => ({ default: () => null }))

describe('AttachmentPreviewPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getAttachment.mockResolvedValue(mocks.state.previewAttachment)
    mocks.attachmentContentUrl.mockReturnValue('/api/attachments/attachment-1/content')
  })

  it('loads attachment metadata and keeps the viewer as an integration slot', async () => {
    render(<AttachmentPreviewPanel />)

    expect(screen.getByRole('dialog', { name: 'notes.md' })).toBeTruthy()
    expect(screen.getByText('Preview engine placeholder')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Download original' }).getAttribute('href'))
      .toBe('/api/attachments/attachment-1/content')
    await waitFor(() => expect(mocks.getAttachment).toHaveBeenCalledWith('attachment-1'))
  })

  it('closes from the button, backdrop, or Escape', async () => {
    render(<AttachmentPreviewPanel />)
    await waitFor(() => expect(mocks.getAttachment).toHaveBeenCalled())

    const closeButtons = screen.getAllByRole('button', {
      name: 'Close attachment preview',
    })
    fireEvent.click(closeButtons[1])
    expect(mocks.close).toHaveBeenCalledTimes(1)

    mocks.close.mockClear()
    fireEvent.click(closeButtons[0])
    expect(mocks.close).toHaveBeenCalledTimes(1)

    mocks.close.mockClear()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(mocks.close).toHaveBeenCalledTimes(1)
  })
})

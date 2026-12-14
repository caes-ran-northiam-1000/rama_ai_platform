import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AttachmentPreviewPanel from './AttachmentPreviewPanel'

const mocks = vi.hoisted(() => ({
  close: vi.fn(),
  getAttachment: vi.fn(),
  attachmentContentUrl: vi.fn(),
  mediaVideoFrames: vi.fn(),
  state: {
    dark: false,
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
      mediaVideoFrames: mocks.mediaVideoFrames,
    },
  },
}))

vi.mock('../../vendor/preview-kit', () => ({
  PreviewPane: ({ source, theme }: {
    source: { kind: string; url?: string; name?: string } | null
    theme: string
  }) => (
    <div
      data-testid="preview-kit-pane"
      data-source-url={source?.url}
      data-source-name={source?.name}
      data-theme={theme}
    />
  ),
}))

vi.mock('../common/Icon', () => ({ default: () => null }))

describe('AttachmentPreviewPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.state.previewAttachment = {
      id: 'attachment-1', name: 'notes.md', media_type: 'text/markdown', size: 1536,
    }
    mocks.getAttachment.mockResolvedValue(mocks.state.previewAttachment)
    mocks.attachmentContentUrl.mockReturnValue('/api/chat/attachments/attachment-1/content')
  })

  it('loads the original attachment in the portable preview viewer', async () => {
    render(<AttachmentPreviewPanel />)

    expect(screen.getByRole('dialog', { name: 'notes.md' })).toBeTruthy()
    expect(screen.getByTestId('preview-kit-pane').getAttribute('data-source-url'))
      .toBe('/api/chat/attachments/attachment-1/content')
    expect(screen.getByTestId('preview-kit-pane').getAttribute('data-source-name'))
      .toBe('notes.md')
    expect(screen.getByTestId('preview-kit-pane').getAttribute('data-theme')).toBe('light')
    expect(screen.getByRole('link', { name: 'Download' }).getAttribute('href'))
      .toBe('/api/chat/attachments/attachment-1/content')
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

  it('stores timestamped notes for analyzed video attachments', async () => {
    const stored = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => stored.get(key) ?? null,
      setItem: (key: string, value: string) => stored.set(key, value),
    })
    mocks.state.previewAttachment = {
      id: 'video-1', name: 'clip.mp4', media_type: 'video/mp4', size: 1024,
    }
    mocks.getAttachment.mockResolvedValue(mocks.state.previewAttachment)
    mocks.attachmentContentUrl.mockReturnValue('/api/chat/attachments/video-1/content')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true, blob: async () => new Blob(['video']),
    }))
    mocks.mediaVideoFrames.mockResolvedValue({
      status: 'ok', duration_s: 12, frames: [{ timestamp_s: 0, data: 'frame' }],
      scene_timestamps_s: [], audio_transcript_segments: [],
    })
    render(<AttachmentPreviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: 'Analyze video timeline' }))
    await screen.findByRole('region', { name: 'Timestamped video notes' })
    fireEvent.change(screen.getByLabelText('Add a note at the current playback time'), {
      target: { value: 'Important moment' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add at 00:00' }))
    expect(await screen.findByText('Important moment')).toBeTruthy()
    expect(JSON.parse(localStorage.getItem('rama.video-notes.video-1') || '[]'))
      .toMatchObject([{ timestamp: 0, text: 'Important moment' }])
    vi.unstubAllGlobals()
  })
})

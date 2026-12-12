// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import FilesPage from './FilesPage'

const mocks = vi.hoisted(() => ({
  listAttachments: vi.fn(),
  listArtifacts: vi.fn(),
  openAttachmentPreview: vi.fn(),
  openThread: vi.fn(),
  setView: vi.fn(),
  showToast: vi.fn(),
}))

vi.mock('../../lib/api/client', () => ({
  api: {
    chat: { listAttachments: mocks.listAttachments },
    artifacts: { list: mocks.listArtifacts },
  },
}))

vi.mock('../../lib/store/AppStore', () => ({
  useAppState: (selector: (state: { artifacts: never[] }) => unknown) =>
    selector({ artifacts: [] }),
  useAppActions: () => ({
    openAttachmentPreview: mocks.openAttachmentPreview,
    openThread: mocks.openThread,
    setView: mocks.setView,
    showToast: mocks.showToast,
  }),
}))

describe('FilesPage', () => {
  const attachment = {
    id: 'att_1',
    name: 'meeting.pdf',
    media_type: 'application/pdf',
    size: 2048,
    uploaded_at: 1_800_000_000_000,
    conversation_ids: ['thread-1'],
  }
  const groupedAttachments = [
    attachment,
    {
      ...attachment,
      id: 'att_2',
      name: 'forecast.ods',
      media_type: 'application/vnd.oasis.opendocument.spreadsheet',
    },
    {
      ...attachment,
      id: 'att_3',
      name: 'slides.odp',
      media_type: 'application/vnd.oasis.opendocument.presentation',
    },
    {
      ...attachment,
      id: 'att_4',
      name: 'bundle.zip',
      media_type: 'application/zip',
    },
  ]
  const artifact = {
    id: 'artifact-1',
    title: 'Quarterly chart',
    kind: 'chart' as const,
    content: '{"values":[1,2]}',
    updatedAt: '2026-12-01T10:00:00Z',
  }

  beforeEach(() => {
    vi.clearAllMocks()
    mocks.listAttachments.mockResolvedValue({
      attachments: groupedAttachments,
      count: groupedAttachments.length,
    })
    mocks.listArtifacts.mockResolvedValue([artifact])
    mocks.openThread.mockResolvedValue(undefined)
  })

  it('groups sent attachments and created artifacts and opens each', async () => {
    render(<FilesPage />)

    await screen.findByRole('heading', { name: 'Documents' })
    const documents = screen.getByRole('region', { name: 'Documents' })
    const data = screen.getByRole('region', { name: 'Data & spreadsheets' })
    const presentations = screen.getByRole('region', { name: 'Presentations' })
    expect(within(documents).getByRole('button', { name: 'Preview bundle.zip' })).toBeTruthy()
    expect(within(data).getByRole('button', { name: 'Preview forecast.ods' })).toBeTruthy()
    expect(within(presentations).getByRole('button', { name: 'Preview slides.odp' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Preview meeting.pdf' }))
    expect(mocks.openAttachmentPreview).toHaveBeenCalledWith(attachment)

    fireEvent.click(screen.getByRole('button', { name: 'View Quarterly chart' }))
    expect(screen.getByRole('heading', { name: 'Quarterly chart' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Open Artifact Studio' }))
    expect(mocks.setView).toHaveBeenCalledWith('artifacts')
  })

  it('explains how to recover when the server lacks the attachment route', async () => {
    mocks.listAttachments.mockRejectedValue(new Error('Error: Not Found'))

    render(<FilesPage />)

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Chat attachments are unavailable from this backend version. Restart Rama with the current backend, then refresh.',
    )
    expect(screen.getByRole('button', { name: 'View Quarterly chart' })).toBeTruthy()
  })
})

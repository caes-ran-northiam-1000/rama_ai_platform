import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import ShelfPage, { RevisionList } from './ShelfPage'
import type { ShelfNote, ShelfNoteRevision } from '../../lib/shelf/notes'

const mocks = vi.hoisted(() => ({
  shelfNotes: {
    listCollections: vi.fn(), createCollection: vi.fn(), updateCollection: vi.fn(),
    list: vi.fn(), get: vi.fn(), revisions: vi.fn(), create: vi.fn(),
    update: vi.fn(), transition: vi.fn(), restore: vi.fn(),
    promote: vi.fn(), revoke: vi.fn(), remove: vi.fn(),
    capture: vi.fn(), promoteEvidence: vi.fn(),
    listFolders: vi.fn(), createFolder: vi.fn(), updateFolder: vi.fn(),
    deleteFolder: vi.fn(), moveNoteToFolder: vi.fn(),
    getReferences: vi.fn(), getBacklinks: vi.fn(), getGraph: vi.fn(),
    getStats: vi.fn(),
    listComments: vi.fn(), addComment: vi.fn(), deleteComment: vi.fn(),
    activity: vi.fn(), share: vi.fn(), unshare: vi.fn(),
    listAttachments: vi.fn(), uploadAttachment: vi.fn(),
    addLinkAttachment: vi.fn(), deleteAttachment: vi.fn(),
  },
}))

vi.mock('../../lib/shelf/notes', () => ({
  shelfNotes: mocks.shelfNotes,
  saveShelfNoteRevision: (id: string, input: Record<string, unknown>) =>
    mocks.shelfNotes.update(id, input),
}))
// ShelfPage reads requestConfirm via useAppActions and user via useAppState.
vi.mock('../../lib/store/AppStore', () => ({
  useAppActions: () => ({ requestConfirm: (req: { run: () => void }) => req.run() }),
  useAppState: (pick: (s: { user: null }) => unknown) => pick({ user: null }),
  useAppSelector: (sel: (s: { user: null }) => unknown) => sel({ user: null }),
}))
vi.mock('./RichTextEditor', () => ({
  default: ({ content, onChange, placeholder }: {
    content: string; onChange: (html: string, text: string) => void; placeholder?: string
  }) => <textarea aria-label={placeholder} placeholder={placeholder}
    value={content.replace(/<[^>]*>/g, '')}
    onChange={e => onChange(e.target.value, e.target.value)} />,
}))

const api = mocks.shelfNotes

const NOTE: ShelfNote = {
  note_id: 'sn_1', owner_id: 'u1', scope: 'personal', title: 'First thought',
  status: 'draft', tags: ['idea'], origin: 'manual', provenance: [],
  promotion: null, current_revision: 1, created_by: 'u1',
  created_at: 1700000000, updated_at: 1700000000, body: 'hello',
}

const REVS: ShelfNoteRevision[] = [
  { revision: 1, parent_revision: null, title: 'First thought',
    author_id: 'u1', origin: 'manual', change_summary: 'created',
    created_at: 1700000000, body: 'hello' },
]

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset()
  api.listCollections.mockResolvedValue({ ok: true, value: [] })
  api.list.mockResolvedValue({ ok: true,
    value: { items: [NOTE], count: 1, schema_version: 'v5.shelf_notes/1' } })
  api.get.mockResolvedValue({ ok: true, value: NOTE })
  api.revisions.mockResolvedValue({ ok: true, value: REVS })
  api.listFolders.mockResolvedValue({ ok: true, value: [] })
  api.getReferences.mockResolvedValue({ ok: true,
    value: { note_id: 'sn_1', references: [] } })
  api.getBacklinks.mockResolvedValue({ ok: true,
    value: { note_id: 'sn_1', backlinks: [] } })
  api.getGraph.mockResolvedValue({ ok: true,
    value: { nodes: [], edges: [] } })
  api.getStats.mockResolvedValue({ ok: true, value: {
    total: 1, by_status: { draft: 1 }, top_tags: [],
    created_last_30d: [], revisions_total: 1, promoted_active: 0 } })
  api.listComments.mockResolvedValue({ ok: true, value: [] })
  api.activity.mockResolvedValue({ ok: true, value: [] })
  api.listAttachments.mockResolvedValue({ ok: true, value: [] })
})

describe('ShelfPage', () => {
  it('lists notes from the backend', async () => {
    render(<ShelfPage />)
    await waitFor(() =>
      expect(screen.getByText('First thought')).toBeInTheDocument())
    expect(api.list).toHaveBeenCalled()
    expect(screen.getByText('draft')).toBeInTheDocument()
  })

  it('shows an honest error when the flag is off (404)', async () => {
    api.list.mockResolvedValue({ ok: false, kind: 'not_found',
      message: 'Not found.' })
    render(<ShelfPage />)
    await waitFor(() => expect(
      screen.getByText(/not available \(feature off/i)).toBeInTheDocument())
  })

  it('creates a draft and selects it', async () => {
    api.create.mockResolvedValue({ ok: true, value: NOTE })
    const { container } = render(<ShelfPage />)
    await waitFor(() => expect(api.list).toHaveBeenCalled())
    const navigation = container.querySelector('.shelf-layout-items')
    expect(navigation?.children[0]).toHaveClass('shelf-folders')
    expect(navigation?.children[1]).toHaveClass('shelf-notes-pane')
    expect(screen.getByLabelText('Note title').closest('.shelf-create-note-panel'))
      .toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'New note' }))
    expect(document.activeElement).toBe(screen.getByLabelText('Note title'))
    fireEvent.change(screen.getByLabelText('Note title'),
      { target: { value: 'New note' } })
    fireEvent.click(screen.getByText('Save draft'))
    await waitFor(() => expect(api.create).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'New note' })))
    await waitFor(() => expect(
      screen.getByText(/saved as draft/i)).toBeInTheDocument())
  })

  it('uses the first body line as the title when the title field is blank', async () => {
    api.create.mockResolvedValue({ ok: true, value: NOTE })
    render(<ShelfPage />)
    await waitFor(() => expect(api.list).toHaveBeenCalled())

    fireEvent.change(screen.getByPlaceholderText('Write your note here...'),
      { target: { value: 'First line title\nBody continues' } })

    fireEvent.click(screen.getByText('Save draft'))
    await waitFor(() => expect(api.create).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'First line title' })))
  })

  it('surfaces a conflict when revision retries are exhausted', async () => {
    render(<ShelfPage />)
    await waitFor(() => screen.getByText('First thought'))
    fireEvent.click(screen.getByText('First thought'))
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('sn_1'))
    await waitFor(() =>
      expect(screen.getByLabelText('Edit title')).toBeInTheDocument())

    api.update.mockResolvedValue({ ok: false, kind: 'validation',
      message: 'note is at revision 2; expected 1' })
    fireEvent.change(screen.getByLabelText('Edit title'),
      { target: { value: 'changed title' } })
    fireEvent.click(screen.getByText('Save now'))
    await waitFor(() => expect(api.update).toHaveBeenCalledWith('sn_1',
      expect.objectContaining({
        title: 'changed title',
        change_summary: 'Shelf edit · rev 2',
        expected_revision: 1,
      })))
    await waitFor(() => expect(
      screen.getByText(/note is at revision 2; expected 1/))
      .toBeInTheDocument())
    expect(screen.getByText('Reload latest')).toBeInTheDocument()
  })

  it('does not auto-save a revision just by opening a note', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      render(<ShelfPage />)
      await waitFor(() => screen.getByText('First thought'))
      fireEvent.click(screen.getByText('First thought'))
      await waitFor(() => expect(api.get).toHaveBeenCalledWith('sn_1'))
      await waitFor(() =>
        expect(screen.getByLabelText('Edit title')).toBeInTheDocument())
      // advance well past the 2s debounce — no save should fire
      await vi.advanceTimersByTimeAsync(5000)
      expect(api.update).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('publish calls transition and refreshes', async () => {
    render(<ShelfPage />)
    await waitFor(() => screen.getByText('First thought'))
    fireEvent.click(screen.getByText('First thought'))
    await waitFor(() =>
      expect(screen.getByText('Publish')).toBeInTheDocument())
    api.transition.mockResolvedValue({ ok: true,
      value: { ...NOTE, status: 'published' } })
    fireEvent.click(screen.getByText('Publish'))
    await waitFor(() => expect(api.transition)
      .toHaveBeenCalledWith('sn_1', 'published'))
    await waitFor(() => expect(
      screen.getByText(/Note published/i)).toBeInTheDocument())
  })
})

describe('RevisionList', () => {
  it('marks current revision and hides restore for it', () => {
    render(<RevisionList note={NOTE} revisions={REVS}
      onRestore={() => {}} busy={false} />)
    expect(screen.getByText('current')).toBeInTheDocument()
    expect(screen.queryByText('Restore as new revision'))
      .not.toBeInTheDocument()
  })

  it('offers restore for non-current revisions on editable notes', () => {
    const revs: ShelfNoteRevision[] = [
      ...REVS,
      { revision: 2, parent_revision: 1, title: 'First thought',
        author_id: 'u1', origin: 'edit', change_summary: 'edit',
        created_at: 1700000100, body: 'v2' },
    ]
    const onRestore = vi.fn()
    render(<RevisionList note={{ ...NOTE, current_revision: 2 }}
      revisions={revs} onRestore={onRestore} busy={false} />)
    fireEvent.click(screen.getByText('Restore as new revision'))
    expect(onRestore).toHaveBeenCalledWith(1)
  })
})

import { afterEach, describe, expect, it, vi } from 'vitest'
import { saveShelfNoteRevision, shelfNotes, type ShelfNote } from './notes'

const note: ShelfNote = {
  note_id: 'sn_1',
  owner_id: 'u1',
  scope: 'personal',
  title: 'Research',
  status: 'draft',
  tags: [],
  origin: 'manual',
  provenance: [],
  promotion: null,
  current_revision: 2,
  created_by: 'u1',
  created_at: 1700000000,
  updated_at: 1700000001,
  body: 'latest',
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('saveShelfNoteRevision', () => {
  it('retries a stale edit as a new, distinctly labeled revision', async () => {
    const update = vi.spyOn(shelfNotes, 'update')
      .mockResolvedValueOnce({
        ok: false,
        kind: 'validation',
        message: 'note is at revision 2; expected 1',
      })
      .mockResolvedValueOnce({ ok: true, value: { ...note, current_revision: 3 } })
    vi.spyOn(shelfNotes, 'get').mockResolvedValueOnce({ ok: true, value: note })

    const result = await saveShelfNoteRevision('sn_1', {
      body: 'concurrent edit',
      change_summary: 'Canvas edit · rev 2',
      expected_revision: 1,
    })

    expect(result).toMatchObject({ ok: true, value: { current_revision: 3 } })
    expect(update).toHaveBeenNthCalledWith(1, 'sn_1', expect.objectContaining({
      expected_revision: 1,
      change_summary: 'Canvas edit · rev 2',
    }))
    expect(update).toHaveBeenNthCalledWith(2, 'sn_1', expect.objectContaining({
      expected_revision: 2,
      change_summary: 'Canvas edit · rev 3',
    }))
  })

  it('preserves a user-provided version label while rebasing', async () => {
    const update = vi.spyOn(shelfNotes, 'update')
      .mockResolvedValueOnce({
        ok: false,
        kind: 'validation',
        message: 'note is at revision 2; expected 1',
      })
      .mockResolvedValueOnce({ ok: true, value: { ...note, current_revision: 3 } })
    vi.spyOn(shelfNotes, 'get').mockResolvedValueOnce({ ok: true, value: note })

    await saveShelfNoteRevision('sn_1', {
      body: 'custom edit',
      change_summary: 'Reviewed research',
      expected_revision: 1,
    })

    expect(update).toHaveBeenNthCalledWith(2, 'sn_1', expect.objectContaining({
      expected_revision: 2,
      change_summary: 'Reviewed research',
    }))
  })
})

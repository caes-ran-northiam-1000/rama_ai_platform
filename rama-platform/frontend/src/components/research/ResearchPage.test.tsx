import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import ResearchPage from './ResearchPage'

const mocks = vi.hoisted(() => ({
  missions: {
    create: vi.fn(), list: vi.fn(), get: vi.fn(), approvals: vi.fn(),
    run: vi.fn(), cancel: vi.fn(), setProject: vi.fn(),
    requestApproval: vi.fn(), decideApproval: vi.fn(),
  },
  collections: vi.fn(),
  allDocuments: vi.fn(),
  documentPreview: vi.fn(),
  claimsForMission: vi.fn(),
  claimLineage: vi.fn(),
}))

vi.mock('../../lib/intake/intake', () => ({
  researchMissions: mocks.missions,
  intakeSources: { collections: mocks.collections },
  library: {
    allDocuments: mocks.allDocuments,
    documentPreview: mocks.documentPreview,
  },
  researchEvidence: {
    claimsForMission: mocks.claimsForMission,
    claimLineage: mocks.claimLineage,
  },
  missionId: (mission: { id?: string; mission_id?: string } | string) =>
    typeof mission === 'string' ? mission : mission.mission_id ?? mission.id ?? '',
}))

vi.mock('../../lib/store/AppStore', () => ({
  useAppState: (selector: (state: { projects: never[]; user: { user_id: string } }) => unknown) =>
    selector({ projects: [], user: { user_id: 'test-user' } }),
}))

beforeEach(() => {
  for (const group of Object.values(mocks)) {
    if (typeof group === 'function') group.mockReset()
    else for (const fn of Object.values(group)) fn.mockReset()
  }
  const entries = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => entries.get(key) ?? null,
    setItem: (key: string, value: string) => { entries.set(key, value) },
    removeItem: (key: string) => { entries.delete(key) },
    clear: () => { entries.clear() },
  })
  mocks.missions.list.mockResolvedValue({ ok: true, value: { missions: [] } })
  mocks.missions.get.mockResolvedValue({ ok: true, value: { mission: { id: 'm1', status: 'draft' } } })
  mocks.missions.approvals.mockResolvedValue({ ok: true, value: { approvals: [] } })
  mocks.missions.create.mockResolvedValue({
    ok: true, value: { mission: { id: 'm1', status: 'draft', question: 'Research this' } },
  })
  mocks.collections.mockResolvedValue({ ok: true, value: [] })
  mocks.allDocuments.mockResolvedValue({ ok: true, value: [] })
  mocks.claimsForMission.mockResolvedValue({ ok: true, value: [] })
})
afterEach(() => vi.unstubAllGlobals())

describe('ResearchPage', () => {
  it('keeps mission creation disabled until required fields are valid', async () => {
    render(<ResearchPage />)
    await screen.findByText(/Quick: a focused initial pass over the selected scope/)
    expect(screen.getByRole('button', { name: 'Create mission' })).toBeDisabled()
    expect(screen.getByText('A research question is required.')).toBeInTheDocument()
    expect(screen.getByText(/Describe the decision or understanding/)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Research question'), {
      target: { value: 'Research this' },
    })
    fireEvent.change(screen.getByLabelText('Research purpose'), {
      target: { value: 'Understand the current evidence' },
    })
    expect(screen.getByRole('button', { name: 'Create mission' })).toBeEnabled()
  })

  it('surfaces collection load failures and lets the user retry', async () => {
    mocks.collections
      .mockResolvedValueOnce({ ok: false, kind: 'network' })
      .mockResolvedValueOnce({ ok: true, value: [] })
    render(<ResearchPage />)
    expect(await screen.findByText(/Collections could not be loaded/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(mocks.collections).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByText(/Collections could not be loaded/)).not.toBeInTheDocument())
    expect(screen.getByText(/No collections found/)).toBeInTheDocument()
  })

  it('validates historical dates and persists plans under the signed-in user', async () => {
    render(<ResearchPage />)
    await screen.findByText(/Quick: a focused initial pass/)
    fireEvent.change(screen.getByLabelText('Research question'), {
      target: { value: 'Research this' },
    })
    fireEvent.change(screen.getByLabelText('Research purpose'), {
      target: { value: 'Understand the current evidence' },
    })
    fireEvent.change(screen.getByLabelText('Research depth'), {
      target: { value: 'historical' },
    })
    expect(screen.getByText('Choose a historical target date.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Historical target date'), {
      target: { value: '2025-01-01' },
    })
    fireEvent.change(screen.getByLabelText('Published after'), {
      target: { value: '2025-02-01' },
    })
    fireEvent.change(screen.getByLabelText('Published before'), {
      target: { value: '2025-01-01' },
    })
    expect(screen.getByText(/Published after must be on or before/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create mission' })).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Saved plan name'), {
      target: { value: 'Historical review' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save plan' }))
    const saved = JSON.parse(localStorage.getItem('rama.v1.user.test-user.research-plans') ?? '[]')
    expect(saved).toHaveLength(1)
    expect(saved[0].name).toBe('Historical review')
    expect(saved[0].form.researchMode).toBe('historical')
  })

  it('creates a draft after validation and makes the created mission selectable', async () => {
    render(<ResearchPage />)
    await screen.findByText(/Quick: a focused initial pass over the selected scope/)
    fireEvent.change(screen.getByLabelText('Research question'), {
      target: { value: 'Research this' },
    })
    fireEvent.change(screen.getByLabelText('Research purpose'), {
      target: { value: 'Understand the current evidence' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create mission' }))

    await waitFor(() => expect(mocks.missions.create).toHaveBeenCalledWith(
      'Research this',
      undefined,
      expect.objectContaining({ collection_ids: [], include_public_sources: true }),
      expect.objectContaining({ mode: 'quick' }),
    ))
    expect(await screen.findByText('Mission created (draft).')).toBeInTheDocument()
    await waitFor(() => expect(mocks.missions.get).toHaveBeenCalledWith('m1'))
  })
})

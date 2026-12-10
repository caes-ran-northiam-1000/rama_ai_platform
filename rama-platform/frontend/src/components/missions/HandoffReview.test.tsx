import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { HandoffReview } from './MissionsPage'
import type { MissionDetail } from '../../lib/missions/missions'
import { missions } from '../../lib/missions/missions'

vi.mock('../../lib/missions/missions', async (orig) => {
  const mod = await orig<typeof import('../../lib/missions/missions')>()
  return { ...mod, missions: { ...mod.missions, reviewHandoff: vi.fn() } }
})

const reviewHandoff = vi.mocked(missions.reviewHandoff)

type Task = MissionDetail['tasks'][number]

function taskWith(handoff: Task['handoff']): Task {
  return {
    task_id: 'child-1', kind: 'agent.task', state: 'succeeded',
    job_id: 'j-1', dependencies: [], handoff,
  }
}

const PENDING: Task['handoff'] = {
  handoff_id: 'h-1', status: 'succeeded', summary: 'research done',
  review: null,
}
const ACCEPTED: Task['handoff'] = {
  ...PENDING, review: { decision: 'accepted', reason: null,
    decided_at: '2026-11-28T00:00:00Z' },
}
const REJECTED: Task['handoff'] = {
  ...PENDING, review: { decision: 'rejected',
    reason: 'insufficient evidence', decided_at: '2026-11-28T00:00:00Z' },
}

beforeEach(() => { reviewHandoff.mockReset() })

describe('HandoffReview', () => {
  it('no handoff id renders plain status, no controls', () => {
    render(<HandoffReview missionId="m-1"
      task={taskWith({ status: 'succeeded', summary: 'x' })}
      onDecided={() => {}} />)
    expect(screen.getByText(/handoff: succeeded/)).toBeInTheDocument()
    expect(screen.queryByText('Accept')).not.toBeInTheDocument()
  })

  it('pending handoff shows accept/reject controls', () => {
    render(<HandoffReview missionId="m-1" task={taskWith(PENDING)}
      onDecided={() => {}} />)
    expect(screen.getByText('awaiting review')).toBeInTheDocument()
    expect(screen.getByText('Accept')).toBeInTheDocument()
    expect(screen.getByText('Reject')).toBeInTheDocument()
  })

  it('accepted handoff shows accepted state, no controls', () => {
    render(<HandoffReview missionId="m-1" task={taskWith(ACCEPTED)}
      onDecided={() => {}} />)
    expect(screen.getByText('accepted')).toBeInTheDocument()
    expect(screen.queryByText('Accept')).not.toBeInTheDocument()
  })

  it('rejected handoff shows reason, no controls', () => {
    render(<HandoffReview missionId="m-1" task={taskWith(REJECTED)}
      onDecided={() => {}} />)
    expect(screen.getByText('rejected')).toBeInTheDocument()
    expect(screen.getByText(/insufficient evidence/)).toBeInTheDocument()
    expect(screen.queryByText('Accept')).not.toBeInTheDocument()
  })

  it('accept calls API and refreshes on success', async () => {
    reviewHandoff.mockResolvedValue({ ok: true, value: {} } as never)
    const onDecided = vi.fn()
    render(<HandoffReview missionId="m-1" task={taskWith(PENDING)}
      onDecided={onDecided} />)
    fireEvent.click(screen.getByText('Accept'))
    await waitFor(() => expect(reviewHandoff).toHaveBeenCalledWith(
      'm-1', 'h-1', 'accept', undefined))
    await waitFor(() => expect(onDecided).toHaveBeenCalled())
  })

  it('reject sends optional reason', async () => {
    reviewHandoff.mockResolvedValue({ ok: true, value: {} } as never)
    render(<HandoffReview missionId="m-1" task={taskWith(PENDING)}
      onDecided={() => {}} />)
    fireEvent.click(screen.getByText('Reject'))
    fireEvent.change(screen.getByPlaceholderText(/rejection reason/),
      { target: { value: 'not good enough' } })
    fireEvent.click(screen.getByText('Confirm reject'))
    await waitFor(() => expect(reviewHandoff).toHaveBeenCalledWith(
      'm-1', 'h-1', 'reject', 'not good enough'))
  })

  it('failed decision shows error, does not refresh', async () => {
    reviewHandoff.mockResolvedValue(
      { ok: false, kind: 'server' } as never)
    const onDecided = vi.fn()
    render(<HandoffReview missionId="m-1" task={taskWith(PENDING)}
      onDecided={onDecided} />)
    fireEvent.click(screen.getByText('Accept'))
    await waitFor(() => expect(
      screen.getByText(/mission service failed/i)).toBeInTheDocument())
    expect(onDecided).not.toHaveBeenCalled()
  })

  it('duplicate clicks while pending submit once', async () => {
    let resolve!: (v: unknown) => void
    reviewHandoff.mockReturnValue(new Promise(r => { resolve = r }) as never)
    render(<HandoffReview missionId="m-1" task={taskWith(PENDING)}
      onDecided={() => {}} />)
    const btn = screen.getByText('Accept')
    fireEvent.click(btn)
    fireEvent.click(btn)
    fireEvent.click(btn)
    expect(reviewHandoff).toHaveBeenCalledTimes(1)
    resolve({ ok: true, value: {} })
    await waitFor(() => expect(btn).toBeEnabled())
  })
})

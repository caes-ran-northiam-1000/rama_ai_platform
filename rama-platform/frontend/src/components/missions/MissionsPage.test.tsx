import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import MissionsPage from './MissionsPage'

const mocks = vi.hoisted(() => ({
  missions: {
    list: vi.fn(), capabilities: vi.fn(), create: vi.fn(), get: vi.fn(),
    getTask: vi.fn(), advance: vi.fn(), cancel: vi.fn(), reviewHandoff: vi.fn(),
  },
  discovery: vi.fn(),
}))

vi.mock('../../lib/missions/missions', () => ({
  missions: mocks.missions,
  missionTitle: (mission: { title?: string | null; objective?: string | null; mission_id: string }) =>
    mission.title || mission.objective || mission.mission_id,
  missionProgress: (mission: { task_counts: Record<string, number> }) => {
    const total = Object.values(mission.task_counts).reduce((sum, value) => sum + value, 0)
    const done = (mission.task_counts.succeeded ?? 0) +
      (mission.task_counts.failed ?? 0) + (mission.task_counts.cancelled ?? 0)
    return { done, total, pct: total ? Math.round(done / total * 100) : null }
  },
  NONTERMINAL_MISSION_STATES: new Set(['queued', 'running']),
}))

vi.mock('../../lib/api/client', () => ({
  api: { agents: { discovery: mocks.discovery } },
}))

vi.mock('../../lib/store/AppStore', () => ({
  useAppState: (selector: (state: { projects: never[]; user: { user_id: string } }) => unknown) =>
    selector({ projects: [], user: { user_id: 'test-user' } }),
  useAppActions: () => ({ requestConfirm: vi.fn() }),
}))

const summary = (id: string) => ({
  mission_id: id, title: `Mission ${id}`, objective: `Objective ${id}`,
  scope_type: 'personal', project_id: null, state: 'succeeded',
  created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
  task_counts: { succeeded: 1 },
})

const detail = {
  ...summary('m-1'),
  counts: { succeeded: 1 },
  tasks: [{
    task_id: 'task-1', objective: 'Write report', kind: 'agent.task',
    state: 'succeeded', job_id: 'job-1', dependencies: [],
  }],
  orchestration: { final_result: { answer: 'Completed summary' } },
}

beforeEach(() => {
  mocks.missions.list.mockReset()
  mocks.missions.capabilities.mockReset()
  mocks.missions.create.mockReset()
  mocks.missions.get.mockReset()
  mocks.missions.getTask.mockReset()
  mocks.missions.advance.mockReset()
  mocks.missions.cancel.mockReset()
  mocks.missions.reviewHandoff.mockReset()
  mocks.discovery.mockReset()
  mocks.missions.list.mockResolvedValue({
    ok: true, value: { items: [summary('m-1')], next_cursor: 'cursor-2', has_more: true },
  })
  mocks.missions.get.mockResolvedValue({ ok: true, value: detail })
  mocks.discovery.mockResolvedValue({ agents: [], profiles: [] })
})

describe('MissionsPage', () => {
  it('uses the server cursor to load additional missions', async () => {
    mocks.missions.list
      .mockResolvedValueOnce({ ok: true, value: {
        items: [summary('m-1')], next_cursor: 'cursor-2', has_more: true,
      } })
      .mockResolvedValueOnce({ ok: true, value: {
        items: [summary('m-2')], next_cursor: null, has_more: false,
      } })
    render(<MissionsPage />)
    expect(await screen.findByText('Mission m-1')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Load more missions' }))
    expect(await screen.findByText('Mission m-2')).toBeInTheDocument()
    expect(mocks.missions.list).toHaveBeenLastCalledWith(expect.objectContaining({
      cursor: 'cursor-2', limit: 100,
    }))
  })

  it('shows mission details, task graph, outcomes, and task output', async () => {
    mocks.missions.getTask.mockResolvedValue({
      ok: true,
      value: { task_id: 'task-1', state: 'succeeded', job_status: 'succeeded',
        attempts: 1, output: { report: 'all done' } },
    })
    render(<MissionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Mission m-1/ }))
    expect(await screen.findByText('Completed summary')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Mission task dependency graph' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Inspect output' }))
    await waitFor(() => expect(mocks.missions.getTask).toHaveBeenCalledWith('m-1', 'task-1'))
    expect(await screen.findByText(/"report": "all done"/)).toBeInTheDocument()
  })

  it('disables launch when no capability is available and explains the fix', async () => {
    mocks.missions.capabilities.mockResolvedValue({
      ok: true, value: [{ ref: 'engineering@1.0.0', agent_type: 'engineering',
        version: '1.0.0', description: 'Unavailable', capabilities: [],
        available: false, availability_reason: 'implementation_missing' }],
    })
    render(<MissionsPage />)
    fireEvent.click(screen.getByRole('button', { name: '+ New mission' }))
    expect(await screen.findByText(/No runnable capability is currently available/)).toBeInTheDocument()
    expect(screen.getByText((_, element) =>
      element?.classList.contains('notice') === true &&
      element.textContent?.includes(
        'not launchable because no production implementation is wired yet: engineering',
      ) === true,
    )).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Review & launch' })).toBeDisabled()
  })

  it('creates new unique task IDs after removing a middle task', async () => {
    mocks.missions.capabilities.mockResolvedValue({
      ok: true, value: [{ ref: 'agent:available', agent_type: 'agent',
        version: '1', description: 'Available', capabilities: [], available: true }],
    })
    render(<MissionsPage />)
    fireEvent.click(screen.getByRole('button', { name: '+ New mission' }))
    await screen.findByText('Task plan')
    fireEvent.click(screen.getByRole('button', { name: '+ Add task' }))
    fireEvent.click(screen.getByRole('button', { name: '+ Add task' }))
    const idsBefore = screen.getAllByPlaceholderText('task-id') as HTMLInputElement[]
    const middleId = idsBefore[1].value
    fireEvent.click(screen.getAllByTitle('Remove task')[1])
    fireEvent.click(screen.getByRole('button', { name: '+ Add task' }))
    const idsAfter = (screen.getAllByPlaceholderText('task-id') as HTMLInputElement[])
      .map(input => input.value)
    expect(idsAfter).toHaveLength(3)
    expect(new Set(idsAfter).size).toBe(3)
    expect(idsAfter).not.toContain(middleId)
  })

  it('rejects dependency cycles inline before preflight', async () => {
    mocks.missions.capabilities.mockResolvedValue({
      ok: true, value: [{ ref: 'agent:available', agent_type: 'agent',
        version: '1', description: 'Available', capabilities: [], available: true }],
    })
    render(<MissionsPage />)
    fireEvent.click(screen.getByRole('button', { name: '+ New mission' }))
    await screen.findByText('Task plan')
    fireEvent.change(screen.getByPlaceholderText(
      'Objective — what should this mission accomplish? *'),
    { target: { value: 'Complete an objective' } })
    fireEvent.change(screen.getAllByPlaceholderText('Task objective *')[0],
      { target: { value: 'First task' } })
    fireEvent.click(screen.getByRole('button', { name: '+ Add task' }))
    fireEvent.change(screen.getAllByPlaceholderText('Task objective *')[1],
      { target: { value: 'Second task' } })
    const taskIds = (screen.getAllByPlaceholderText('task-id') as HTMLInputElement[])
      .map(input => input.value)
    fireEvent.click(screen.getByRole('checkbox', { name: taskIds[1] }))
    fireEvent.click(screen.getByRole('checkbox', { name: taskIds[0] }))
    expect(screen.getByText('Dependencies contain a cycle.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Review & launch' })).toBeDisabled()
  })
})

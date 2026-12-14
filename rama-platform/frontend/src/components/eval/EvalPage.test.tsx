// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'

const mocks = vi.hoisted(() => ({
  metrics: vi.fn(),
  runs: vi.fn(),
  run: vi.fn(),
  retrieval: vi.fn(),
  answers: vi.fn(),
  collections: vi.fn(),
  documents: vi.fn(),
  adminFetch: vi.fn(),
  showToast: vi.fn(),
  capabilities: vi.fn(),
}))

vi.mock('../../lib/api/client', () => ({
  api: { models: { capabilities: mocks.capabilities }, eval: {
    metrics: mocks.metrics, runs: mocks.runs, run: mocks.run,
    retrieval: mocks.retrieval, answers: mocks.answers,
  } },
}))
vi.mock('../../lib/api/admin', () => ({ adminFetch: mocks.adminFetch }))
vi.mock('../../lib/intake/intake', () => ({
  intakeSources: { collections: mocks.collections },
  library: { allDocuments: mocks.documents },
}))
vi.mock('../../lib/store/AppStore', () => ({
  useAppActions: () => ({ showToast: mocks.showToast }),
}))
vi.mock('recharts', () => Object.fromEntries([
  'Bar', 'BarChart', 'CartesianGrid', 'Legend', 'Line', 'LineChart',
  'ResponsiveContainer', 'Tooltip', 'XAxis', 'YAxis',
].map(name => [name, () => null])))
vi.mock('../chat/renderers/TextDiff', () => ({ default: () => null }))

import EvalPage from './EvalPage'

const monitor = {
  overview: {
    version: 'test', uptime_s: 60,
    model: { backend: 'test', queue: { active: 2, waiting: 3, concurrency: 8 } },
    active_generations: 0, background_tasks: 0,
    counts: { users: 1, active_api_keys: 0, knowledge: {} }, metrics: {},
  },
  sessions: [], keys: [], requests: [], active: [], logs: [],
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.metrics.mockResolvedValue({ requests: { n: 0, errors: 0 }, feedback: { total: 0 } })
  mocks.runs.mockResolvedValue([])
  mocks.run.mockResolvedValue({})
  mocks.collections.mockResolvedValue({ ok: true, value: [] })
  mocks.documents.mockResolvedValue({ ok: true, value: [] })
  mocks.adminFetch.mockResolvedValue(monitor)
  mocks.capabilities.mockResolvedValue({
    schema_version: 'v5.capabilities/1',
    counts: { available: 1, unavailable: 0, declared_only: 1 },
    capabilities: [
      { id: 'vision-a', kind: 'vision', provider: 'local', status: 'available',
        locality: 'local', data_class_ceiling: 'private' },
      { id: 'audio-b', kind: 'audio', provider: 'remote', status: 'declared_only',
        locality: 'remote', data_class_ceiling: 'public' },
    ],
    providers: [
      { name: 'Local model', source: 'model', locality: 'local', health: 'ready',
        capabilities: ['vision-a'] },
      { name: 'Remote speech', source: 'provider', locality: 'remote', health: 'not-probed',
        capabilities: ['audio-b'] },
    ],
  })
})

describe('EvalPage', () => {
  it('shows capability availability without presenting it as quality scoring', async () => {
    render(<EvalPage />)

    expect(await screen.findByRole('region', { name: 'Multimodal capability readiness' })).toBeTruthy()
    expect(screen.getByText('vision')).toBeTruthy()
    expect(screen.getByText('declared_only')).toBeTruthy()
    expect(screen.getByText(/not fixture-based quality scores/i)).toBeTruthy()
  })

  it('renders labeled queue values and preserves measured zeros', async () => {
    render(<EvalPage />)

    expect(await screen.findByText('Queue active')).toBeTruthy()
    expect(screen.getByText('Queue waiting')).toBeTruthy()
    expect(screen.getByText('Queue concurrency')).toBeTruthy()
    expect(screen.queryByText('[object Object]')).toBeNull()
    expect(screen.getByText('Requests')).toBeTruthy()
    expect(screen.getAllByText('0', { selector: '.ev-kpi-value' }).length).toBeGreaterThan(0)
  })

  it('surfaces collection fetch failure rather than claiming the list is empty', async () => {
    mocks.collections.mockResolvedValue({ ok: false, message: 'offline' })
    render(<EvalPage />)

    expect(await screen.findByText(/Collections unavailable: offline/)).toBeTruthy()
    expect(screen.queryByText('No collections are available for evaluation.')).toBeNull()
    expect(screen.getByRole('button', { name: 'Run evaluation' })).toHaveProperty('disabled', true)
  })

  it('opens run details by keyboard and restores focus after Escape', async () => {
    const run = {
      run_id: 'run-1', created_at: 1, kind: 'retrieval', name: 'Sample run',
      summary: { cases: 1 },
    }
    mocks.runs.mockResolvedValue([run])
    mocks.run.mockResolvedValue({ ...run, details: { cases: [{
      question: 'Where is the record?', relevant: ['expected-id'], hit: 1,
      top: [{ rank: 1, record_id: 'expected-id', document_name: 'Sample document',
        target_match: 'expected-id', score: 0.9, snippet: 'Found it.' }],
    }] } })
    render(<EvalPage />)

    const row = await screen.findByRole('button', { name: 'Open retrieval evaluation run Sample run' })
    row.focus()
    fireEvent.keyDown(row, { key: 'Enter' })
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText(/Target matches: expected-id/)).toBeTruthy()
    expect(screen.getByText('Record ID: expected-id')).toBeTruthy()

    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(row))
  })

  it('shows generated and expected answers with separate copy controls', async () => {
    const run = {
      run_id: 'answer-1', created_at: 1, kind: 'answers', name: 'Answer run',
      summary: { cases: 1 },
    }
    mocks.runs.mockResolvedValue([run])
    mocks.run.mockResolvedValue({ ...run, details: { cases: [{
      question: 'What is the answer?', answer: 'Generated response.',
      expected_answer: 'Expected response.', contract_passed: false,
    }] } })
    render(<EvalPage />)

    fireEvent.click(await screen.findByRole('button', { name: 'Open answers evaluation run Answer run' }))
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.getByText('Generated response.')).toBeTruthy()
    expect(screen.getByText('Expected answer and difference')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Copy answer' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Copy expected' })).toBeTruthy()
  })
})

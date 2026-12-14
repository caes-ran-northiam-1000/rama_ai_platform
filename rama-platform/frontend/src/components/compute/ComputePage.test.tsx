import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import ComputePage, { ResultView } from './ComputePage'
import type {
  ComputeDataset, ComputeOpInfo, ComputeResult,
} from '../../lib/compute/compute'

const mocks = vi.hoisted(() => ({
  compute: {
    ops: vi.fn(), listDatasets: vi.fn(), getDataset: vi.fn(),
    registerUpload: vi.fn(), registerLocal: vi.fn(),
    run: vi.fn(), getRun: vi.fn(), getTask: vi.fn(),
  },
}))

vi.mock('../../lib/compute/compute', async (importOriginal) => {
  const orig = await importOriginal<typeof import('../../lib/compute/compute')>()
  return { ...orig, compute: mocks.compute }
})

vi.mock('xlsx', () => ({
  read: () => ({
    SheetNames: ['Sales', 'Expenses'],
    Sheets: { Sales: { id: 'sales' }, Expenses: { id: 'expenses' } },
  }),
  utils: {
    sheet_to_csv: (sheet: { id: string }) =>
      sheet.id === 'sales' ? 'region,amount\nwest,90\n' : 'category,cost\ntravel,20\n',
  },
}))

const api = mocks.compute

const DATASET: ComputeDataset = {
  dataset_id: 'ds_abc123', name: 'Sales 2026', owner_id: 'u1',
  sha256: 'a'.repeat(64), version: 'a'.repeat(64),
  size_bytes: 2048, row_count: 42, format: 'csv',
  created_at: 1700000000,
}

const OPS: ComputeOpInfo[] = [
  { name: 'describe', summary: 'Schema inference + profiles.',
    inputs: { min: 1, max: 16 }, args: {} },
  { name: 'aggregate', summary: 'Group-by + metrics.',
    inputs: { min: 1, max: 1 },
    args: { group_by: 'cols', metrics: 'spec' } },
  { name: 'correlate', summary: 'Correlations.',
    inputs: { min: 1, max: 1 }, args: {} },
]

const DESCRIBE_RESULT: ComputeResult = {
  result_id: 'cmp_1', job_id: 'job_1', owner_id: 'u1',
  status: 'succeeded', schema_version: 'v5.compute/1',
  duration_ms: 12.5, created_at: '2026-01-01T00:00:00Z',
  output: { tables: [{
    input_index: 0, format: 'csv', rows: 42, truncated_cells: 0,
    columns: [
      { name: 'region', type: 'string', non_null: 42, nulls: 0, distinct: 3 },
      { name: 'amount', type: 'number', non_null: 40, nulls: 2,
        min: 1.5, max: 99.0, mean: 42.1, std: 10.2 },
    ],
  }] },
  manifest: {
    job_id: 'job_1', status: 'succeeded', code_hash: 'b'.repeat(64),
    executor_version: 'v5.compute.executor/1.0.0',
    transformation_spec: { op: 'describe', args: {} },
    params: {},
    inputs: [{
      uri: 'rama://dataset/ds_abc123', resolved_path: '/data/blobs/x.csv',
      sha256: 'c'.repeat(64), size_bytes: 2048, row_count: 42,
      format: 'csv', dataset_id: 'ds_abc123',
    }],
    env: { python_version: '3.12' },
    reproducibility: 'deterministic-given-env',
    created_at: '2026-01-01T00:00:00Z',
  },
  error: null,
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset()
  api.ops.mockResolvedValue({ ok: true, value: OPS })
  api.listDatasets.mockResolvedValue({ ok: true, value: [DATASET] })
  api.getDataset.mockResolvedValue({ ok: true, value: DATASET })
})

describe('ComputePage', () => {
  it('lists datasets from the backend', async () => {
    render(<ComputePage />)
    await waitFor(() =>
      expect(screen.getByText('Sales 2026')).toBeInTheDocument())
    expect(api.listDatasets).toHaveBeenCalled()
    expect(screen.getByText('42 rows · csv · 2.0 KB'))
      .toBeInTheDocument()
  })

  it('shows an honest error when the flag is off (404)', async () => {
    api.listDatasets.mockResolvedValue({ ok: false, kind: 'not_found',
      message: 'Not found.' })
    render(<ComputePage />)
    await waitFor(() => expect(
      screen.getByText(/not available \(feature off/i)).toBeInTheDocument())
  })

  it('shows dataset metadata on selection', async () => {
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    fireEvent.click(screen.getByText('Sales 2026'))
    await waitFor(() => expect(screen.getAllByText('ds_abc123').length)
      .toBeGreaterThan(0))
    expect(screen.getAllByText('42').length).toBeGreaterThan(0)
  })

  it('runs describe against the selected dataset and renders the profile', async () => {
    api.run.mockResolvedValue({ ok: true,
      value: { kind: 'result', result: DESCRIBE_RESULT } })
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    fireEvent.click(screen.getByText('Sales 2026'))
    await waitFor(() =>
      expect(screen.getByLabelText('Compute operation')).toBeInTheDocument())
    fireEvent.click(screen.getByText('Run', { selector: 'button' }))
    await waitFor(() => expect(api.run).toHaveBeenCalledWith(
      'describe',
      [{ uri: 'rama://dataset/ds_abc123', name: 'Sales 2026' }],
      {}))
    await waitFor(() =>
      expect(screen.getByText('region')).toBeInTheDocument())
    expect(screen.getByText('amount')).toBeInTheDocument()
    // provenance is shown, not hidden
    expect(screen.getByText(/deterministic-given-env/)).toBeInTheDocument()
    expect(screen.getAllByText(/bbbbbbbbbbbb/).length).toBeGreaterThan(0)
  })

  it('surfaces a FAILED result with its error code honestly', async () => {
    api.run.mockResolvedValue({ ok: true, value: { kind: 'result',
      result: { ...DESCRIBE_RESULT, status: 'failed', output: null,
        error: { code: 'INVALID_ARGS', detail: 'bad group_by' } } } })
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    fireEvent.click(screen.getByText('Sales 2026'))
    await waitFor(() => screen.getByLabelText('Compute operation'))
    fireEvent.click(screen.getByText('Run', { selector: 'button' }))
    await waitFor(() =>
      expect(screen.getByText(/INVALID_ARGS/)).toBeInTheDocument())
    expect(screen.getByText(/bad group_by/)).toBeInTheDocument()
  })

  it('shows the queued state and resolves via task polling', async () => {
    api.run.mockResolvedValue({ ok: true, value: { kind: 'queued',
      job: { job_id: 'job_9', status: 'queued' },
      sydneyJob: { job_id: 'syd_9', kind: 'v5.compute_run',
        status: 'queued' } } })
    api.getTask.mockResolvedValue({ ok: true, value: {
      job_id: 'syd_9', status: 'succeeded', state: 'succeeded',
      terminal: true, cancelable: false,
      result: { result_id: 'cmp_9' }, error: null, kind: 'v5.compute_run' } })
    api.getRun.mockResolvedValue({ ok: true, value: DESCRIBE_RESULT })
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    fireEvent.click(screen.getByText('Sales 2026'))
    await waitFor(() => screen.getByLabelText('Compute operation'))
    fireEvent.click(screen.getByText('Run', { selector: 'button' }))
    await waitFor(() =>
      expect(screen.getByText(/Queued\./)).toBeInTheDocument())
    await waitFor(() => expect(api.getTask)
      .toHaveBeenCalledWith('syd_9'), { timeout: 4000 })
    await waitFor(() =>
      expect(api.getRun).toHaveBeenCalledWith('cmp_9'), { timeout: 4000 })
    await waitFor(() =>
      expect(screen.getByText('region')).toBeInTheDocument(), { timeout: 4000 })
  })

  it('admits when durable-job status is not visible to the caller', async () => {
    api.run.mockResolvedValue({ ok: true, value: { kind: 'queued',
      job: { job_id: 'job_9' },
      sydneyJob: { job_id: 'syd_9', status: 'queued' } } })
    api.getTask.mockResolvedValue({ ok: false, kind: 'forbidden',
      message: 'Admin only.' })
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    fireEvent.click(screen.getByText('Sales 2026'))
    await waitFor(() => screen.getByLabelText('Compute operation'))
    fireEvent.click(screen.getByText('Run', { selector: 'button' }))
    await waitFor(() =>
      expect(screen.getByText(/live status is only visible to admins/i))
        .toBeInTheDocument(), { timeout: 4000 })
  })

  it('fetches a persisted run by result_id', async () => {
    api.getRun.mockResolvedValue({ ok: true, value: DESCRIBE_RESULT })
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    fireEvent.click(screen.getByText('Sales 2026'))
    await waitFor(() => screen.getByLabelText('Result id'))
    fireEvent.change(screen.getByLabelText('Result id'),
      { target: { value: 'cmp_1' } })
    fireEvent.click(screen.getByText('Fetch result'))
    await waitFor(() => expect(api.getRun).toHaveBeenCalledWith('cmp_1'))
    await waitFor(() =>
      expect(screen.getByText('region')).toBeInTheDocument())
  })

  it('uploads a dataset file and selects the new record', async () => {
    api.registerUpload.mockResolvedValue({ ok: true, value: DATASET })
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    const input = screen.getByLabelText('Dataset file')
    const file = new File(['a,b\n1,2\n'], 'sales.csv', { type: 'text/csv' })
    fireEvent.change(input, { target: { files: [file] } })
    fireEvent.click(screen.getByText('Upload dataset'))
    await waitFor(() => expect(api.registerUpload)
      .toHaveBeenCalledWith(file, undefined))
    await waitFor(() =>
      expect(screen.getByText(/registered \(ds_abc123\)/)).toBeInTheDocument())
  })

  it('imports all workbook sheets as separate datasets', async () => {
    api.registerUpload.mockImplementation(async (file: File) => ({
      ok: true, value: { ...DATASET, dataset_id: file.name, name: file.name },
    }))
    render(<ComputePage />)
    await waitFor(() => screen.getByText('Sales 2026'))
    fireEvent.change(screen.getByLabelText('Dataset file'), {
      target: { files: [new File(['workbook'], 'finance.xlsx', {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      })] },
    })
    const importAll = await screen.findByLabelText(
      'Import all 2 non-empty sheets as separate datasets')
    fireEvent.click(importAll)
    fireEvent.click(screen.getByText('Import selected workbook sheets'))
    await waitFor(() => expect(api.registerUpload).toHaveBeenCalledTimes(2))
    expect(api.registerUpload.mock.calls.map(([file]) => file.name))
      .toEqual(['finance-Sales.csv', 'finance-Expenses.csv'])
    expect(await screen.findByText(/Imported 2 dataset\(s\) from finance\.xlsx/))
      .toBeInTheDocument()
  })
})

describe('ResultView', () => {
  it('renders aggregate groups as a table', () => {
    const result: ComputeResult = {
      ...DESCRIBE_RESULT,
      output: {
        group_by: ['region'], group_count: 1,
        groups: [{ key: { region: 'west' }, row_count: 3,
          metrics: { amount: { count: 3, sum: 90, mean: 30 } } }],
      },
      manifest: { ...DESCRIBE_RESULT.manifest,
        transformation_spec: { op: 'aggregate',
          args: { group_by: ['region'],
            metrics: { amount: ['count', 'sum', 'mean'] } } } },
    }
    render(<ResultView result={result} />)
    expect(screen.getByText('west')).toBeInTheDocument()
    expect(screen.getByText('amount.sum')).toBeInTheDocument()
    expect(screen.getByText('90')).toBeInTheDocument()
  })
})

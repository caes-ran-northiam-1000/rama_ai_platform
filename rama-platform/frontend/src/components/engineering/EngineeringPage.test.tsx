import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import EngineeringPage from './EngineeringPage'
import type { EngPatch, EngRepo } from '../../lib/engineering/engineering'

const mocks = vi.hoisted(() => ({
  engineering: {
    listRepos: vi.fn(), registerRepo: vi.fn(), getRepo: vi.fn(),
    repoIntel: vi.fn(),
    createPatch: vi.fn(), listPatches: vi.fn(), getPatch: vi.fn(),
    submitForReview: vi.fn(), reviewPatch: vi.fn(), withdrawPatch: vi.fn(),
    requestApply: vi.fn(), applyPatch: vi.fn(), requestPromote: vi.fn(),
    promotePatch: vi.fn(), runTests: vi.fn(),
    getApproval: vi.fn(), decideApproval: vi.fn(),
  },
}))

vi.mock('../../lib/engineering/engineering', () => ({
  engineering: mocks.engineering,
}))

const api = mocks.engineering

const REPO: EngRepo = {
  id: 'repo_1', name: 'demo', path: '/srv/demo', owner_id: 'u1',
  is_git: true, head_commit: 'abc123def456', created_at: '2026-01-01T00:00:00Z',
  enabled: true,
}

const INTEL = {
  repo_id: 'repo_1',
  intel: {
    root: '/srv/demo', generated_at: '2026-01-01T00:00:00Z',
    is_git: true, head_commit: 'abc123def456', branch: 'main', dirty: false,
    files_scanned: 42, dirs_skipped: 3, walk_capped: false,
    tree_truncated: false, file_tree: ['src/index.ts'],
    language_stats: { typescript: { files: 10, bytes: 5000 } },
    entry_points: [{ path: 'src/index.ts', language: 'typescript',
      kind: 'entry', evidence: 'main()' }],
  },
  cache: {},
}

const PATCH: EngPatch = {
  id: 'patch_1', repo_id: 'repo_1', repo_path: '/srv/demo',
  base_commit: 'abc123', title: 'Fix the thing', files_changed: ['a.ts'],
  diff_sha256: 'deadbeef', diff: '--- a/a.ts\n+++ b/a.ts\n@@ -1 +1 @@\n-x\n+y',
  rationale: 'because', verification_plan: ['run tests'],
  state: 'proposed', workspace_id: null, reviewed_by: null,
  reviewed_at: null, review_note: null, apply_approval_id: null,
  apply_state: 'none', apply_result: null, applied_by: null,
  applied_at: null, created_by: 'u1', created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z', version: 1,
}

const ok = <T,>(value: T) => ({ ok: true as const, value })
const fail = (kind: 'not_found' | 'forbidden' | 'validation', message = 'err') =>
  ({ ok: false as const, kind, message })

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset()
  api.listRepos.mockResolvedValue(ok({ items: [REPO], schema_version: 'v5.eng/1' }))
  api.listPatches.mockResolvedValue(ok({ items: [PATCH], schema_version: 'v5.eng/1' }))
  api.getPatch.mockResolvedValue(ok(PATCH))
  api.repoIntel.mockResolvedValue(ok(INTEL))
})

describe('EngineeringPage', () => {
  it('lists repos and patches from the backend', async () => {
    render(<EngineeringPage />)
    await waitFor(() => expect(screen.getByText('demo')).toBeInTheDocument())
    await waitFor(() =>
      expect(screen.getByText('Fix the thing')).toBeInTheDocument())
    expect(api.listRepos).toHaveBeenCalled()
    expect(api.listPatches).toHaveBeenCalled()
    expect(screen.getByText('proposed')).toBeInTheDocument()
  })

  it('shows an honest error when the flag is off (404)', async () => {
    api.listRepos.mockResolvedValue(fail('not_found', 'Not found.'))
    api.listPatches.mockResolvedValue(fail('not_found', 'Not found.'))
    render(<EngineeringPage />)
    await waitFor(() => expect(
      screen.getByText(/not available \(feature off/i)).toBeInTheDocument())
  })

  it('selecting a repo loads intel and shows language stats', async () => {
    render(<EngineeringPage />)
    await waitFor(() => screen.getByText('demo'))
    fireEvent.click(screen.getByText('demo'))
    await waitFor(() => expect(api.repoIntel).toHaveBeenCalledWith('repo_1', false))
    await waitFor(() => expect(screen.getByText('typescript')).toBeInTheDocument())
    expect(screen.getByText(/42/)).toBeInTheDocument()
  })

  it('patch detail renders the unified diff and lifecycle actions', async () => {
    render(<EngineeringPage />)
    await waitFor(() => screen.getByText('Fix the thing'))
    fireEvent.click(screen.getByText('Fix the thing'))
    await waitFor(() => expect(api.getPatch).toHaveBeenCalledWith('patch_1'))
    await waitFor(() =>
      expect(screen.getByTestId('patch-diff').textContent).toContain('-x'))
    expect(screen.getByText('Submit for review')).toBeInTheDocument()
    expect(screen.getByText('Withdraw')).toBeInTheDocument()
  })

  it('submit and review call the right endpoints', async () => {
    api.submitForReview.mockResolvedValue(ok({ ...PATCH, state: 'in_review' }))
    api.getPatch.mockResolvedValue(ok(PATCH))
    render(<EngineeringPage />)
    await waitFor(() => screen.getByText('Fix the thing'))
    fireEvent.click(screen.getByText('Fix the thing'))
    await waitFor(() => screen.getByText('Submit for review'))
    // after submit resolves, refreshDetail re-fetches → in_review
    api.getPatch.mockResolvedValue(ok({ ...PATCH, state: 'in_review' }))
    fireEvent.click(screen.getByText('Submit for review'))
    await waitFor(() => expect(api.submitForReview).toHaveBeenCalledWith('patch_1'))
    // after refresh the detail is in_review → review buttons appear
    await waitFor(() => expect(screen.getByText('Approve')).toBeInTheDocument())
    api.reviewPatch.mockResolvedValue(ok({ ...PATCH, state: 'approved' }))
    fireEvent.click(screen.getByText('Approve'))
    await waitFor(() => expect(api.reviewPatch)
      .toHaveBeenCalledWith('patch_1', 'approve', undefined))
  })

  it('approved patch with pending apply shows apply + approval decide', async () => {
    const p: EngPatch = { ...PATCH, state: 'approved',
      apply_state: 'pending_approval', apply_approval_id: 'appr_1' }
    api.listPatches.mockResolvedValue(ok({ items: [p], schema_version: 'v5.eng/1' }))
    api.getPatch.mockResolvedValue(ok(p))
    render(<EngineeringPage />)
    await waitFor(() => screen.getByText('Fix the thing'))
    fireEvent.click(screen.getByText('Fix the thing'))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument())
    expect(screen.getByText('Approve apply')).toBeInTheDocument()
    expect(screen.getByText('Run tests')).toBeInTheDocument()
  })

  it('run-tests renders the evidence manifest honestly', async () => {
    const p: EngPatch = { ...PATCH, state: 'approved', apply_state: 'verified' }
    api.listPatches.mockResolvedValue(ok({ items: [p], schema_version: 'v5.eng/1' }))
    api.getPatch.mockResolvedValue(ok(p))
    api.runTests.mockResolvedValue(ok({
      patch_id: 'patch_1', cwd: '/srv/demo', exec_mode: 'isolated',
      catalog: ['pytest', 'npm test'],
      schema_version: 'v5.eng/1',
      runs: [{
        id: 'run_1', patch_id: 'patch_1', command: 'pytest',
        argv: ['python3', '-m', 'pytest'], cwd: '/srv/demo/wt',
        exec_mode: 'isolated', exit_code: 1, duration_ms: 1234,
        timed_out: false, truncated: true, error: null,
        stdout_sha256: 'a'.repeat(64), stdout_bytes: 99999,
        stderr_sha256: 'b'.repeat(64), stderr_bytes: 12,
      }],
    }))
    render(<EngineeringPage />)
    await waitFor(() => screen.getByText('Fix the thing'))
    fireEvent.click(screen.getByText('Fix the thing'))
    await waitFor(() => screen.getByText('Run tests'))
    fireEvent.click(screen.getByText('Run tests'))
    await waitFor(() => expect(api.runTests).toHaveBeenCalledWith('patch_1'))
    await waitFor(() => expect(screen.getByText('exit 1')).toBeInTheDocument())
    expect(screen.getByText('truncated')).toBeInTheDocument()
    expect(screen.queryByText('timed out')).not.toBeInTheDocument()
    expect(screen.getByText(/stdout 99999B/)).toBeInTheDocument()
    expect(screen.getByText(/aaaaaaaaaaaa/)).toBeInTheDocument()
  })
})

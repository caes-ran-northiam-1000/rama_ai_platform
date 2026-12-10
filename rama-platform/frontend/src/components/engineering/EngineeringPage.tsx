import { useCallback, useEffect, useState } from 'react'
import {
  engineering,
  type EngApplyState,
  type EngPatch,
  type EngPatchState,
  type EngRepo,
  type EngRepoIntel,
  type EngTestManifest,
} from '../../lib/engineering/engineering'
import type { ApiErrorKind, ApiResult } from '../../lib/api/result'

// V5 Engineering slice — repos, repo intel and gated patch proposals.
// All state is backend truth via the engineering ApiResult boundary:
// the page renders exactly what /api/v5/eng/* returns. Review/apply/
// promote are separate axes and every failure (404 flag-off, 403
// scope, 409 lifecycle) is surfaced honestly — nothing is simulated.

function errText(kind: ApiErrorKind | undefined, fallback: string,
                 message?: string): string {
  // Validation/conflict responses carry the server's honest reason
  // (e.g. "patch must be 'approved' to apply") — prefer it when present.
  if (kind === 'validation' && message) return message
  switch (kind) {
    case 'unauthorized': return 'Your session expired — sign in again.'
    case 'forbidden': return 'You do not have permission for this action.'
    case 'not_found': return 'Engineering is not available (feature off or record not found).'
    case 'network': return 'Network problem — check your connection and retry.'
    default: return 'The server could not complete the request.'
  }
}

function stateBadge(state: string | undefined) {
  const s = state ?? 'unknown'
  const ok = s === 'approved' || s === 'applied' || s === 'verified'
  const bad = s === 'rejected' || s === 'failed' || s === 'withdrawn'
  return <span className={`badge ${ok ? 'ok' : bad ? 'error' : ''}`}>{s}</span>
}

function fmtTime(ts: string | number | null | undefined): string {
  if (!ts) return ''
  try { return new Date(
    typeof ts === 'number' ? ts * 1000 : ts).toLocaleString() } catch { return '' }
}

function fmtDuration(ms: number | undefined): string {
  if (ms === undefined || ms === null) return ''
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`
}

const PATCH_STATES: { value: string; label: string }[] = [
  { value: '', label: 'All states' },
  { value: 'proposed', label: 'Proposed' },
  { value: 'in_review', label: 'In review' },
  { value: 'approved', label: 'Approved' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'withdrawn', label: 'Withdrawn' },
]

// ------------------------------------------------------------ patch detail

function PatchDetail({ patch, busy, onAction, onRunTests, evidence,
    onDecideApproval, approvalBusy }:
    { patch: EngPatch; busy: string | null;
      onAction: (key: string, fn: () => Promise<ApiResult<EngPatch>>,
        okMsg: string) => void;
      onRunTests: () => void;
      evidence: EngTestManifest | null;
      onDecideApproval: (decision: 'approve' | 'deny') => void;
      approvalBusy: boolean }) {
  const [note, setNote] = useState('')
  const st: EngPatchState = patch.state
  const as: EngApplyState = patch.apply_state
  const canReview = st === 'in_review'
  const canSubmit = st === 'proposed'
  const canWithdraw = st === 'proposed' || st === 'in_review'
  const canApplyFlow = st === 'approved'
  return <div>
    <div className="src-detail-head">
      <h2 className="panel-title-sm">{patch.title || patch.id}</h2>
      {stateBadge(st)}
      <span className="badge">apply: {as}</span>
    </div>
    <dl className="src-meta">
      <dt>Patch</dt><dd>{patch.id}</dd>
      <dt>Repo</dt><dd>{patch.repo_path}</dd>
      <dt>Base commit</dt><dd>{patch.base_commit || '—'}</dd>
      <dt>Diff sha256</dt><dd className="mono">{patch.diff_sha256}</dd>
      <dt>Files changed</dt>
      <dd>{(patch.files_changed ?? []).join(', ') || '—'}</dd>
      <dt>Created by</dt><dd>{patch.created_by} · {fmtTime(patch.created_at)}</dd>
      {patch.reviewed_by && <>
        <dt>Reviewed by</dt>
        <dd>{patch.reviewed_by} · {fmtTime(patch.reviewed_at)}
          {patch.review_note ? ` — ${patch.review_note}` : ''}</dd>
      </>}
      {patch.apply_approval_id && <>
        <dt>Apply approval</dt><dd className="mono">{patch.apply_approval_id}</dd>
      </>}
      {patch.applied_by && <>
        <dt>Applied by</dt><dd>{patch.applied_by} · {fmtTime(patch.applied_at)}</dd>
      </>}
      {patch.rationale && <><dt>Rationale</dt><dd>{patch.rationale}</dd></>}
    </dl>

    <div className="src-actions" style={{ flexWrap: 'wrap' }}>
      {canSubmit &&
        <button className="btn" disabled={!!busy}
          onClick={() => onAction('submit',
            () => engineering.submitForReview(patch.id),
            'Patch submitted for review.')}>Submit for review</button>}
      {canWithdraw &&
        <button className="btn" disabled={!!busy}
          onClick={() => onAction('withdraw',
            () => engineering.withdrawPatch(patch.id),
            'Patch withdrawn.')}>Withdraw</button>}
      {canReview && <>
        <input className="input" placeholder="Review note (optional)"
          value={note} onChange={e => setNote(e.target.value)}
          aria-label="Review note" style={{ maxWidth: 260 }} />
        <button className="btn primary" disabled={!!busy}
          onClick={() => onAction('approve',
            () => engineering.reviewPatch(patch.id, 'approve',
              note.trim() || undefined),
            'Patch approved.')}>Approve</button>
        <button className="btn" disabled={!!busy}
          onClick={() => onAction('reject',
            () => engineering.reviewPatch(patch.id, 'reject',
              note.trim() || undefined),
            'Patch rejected.')}>Reject</button>
      </>}
    </div>

    {canApplyFlow && <>
      <h3 className="panel-title-sm">Apply</h3>
      <div className="src-actions" style={{ flexWrap: 'wrap' }}>
        {as === 'none' &&
          <button className="btn" disabled={!!busy}
            onClick={() => onAction('request-apply',
              () => engineering.requestApply(patch.id),
              'Apply approval requested — apply stays blocked until granted.')}>
            Request apply approval</button>}
        {as === 'pending_approval' && <>
          <button className="btn" disabled={!!busy}
            onClick={() => onAction('apply',
              () => engineering.applyPatch(patch.id),
              'git apply executed.')}>Apply</button>
          <span className="muted" style={{ fontSize: 12 }}>
            Waiting on approval {patch.apply_approval_id ?? ''} — the
            requester cannot self-decide.</span>
          <button className="btn" disabled={approvalBusy}
            onClick={() => onDecideApproval('approve')}>Approve apply</button>
          <button className="btn" disabled={approvalBusy}
            onClick={() => onDecideApproval('deny')}>Deny apply</button>
        </>}
        {as === 'verified' && <>
          <button className="btn" disabled={!!busy}
            onClick={() => onAction('request-promote',
              () => engineering.requestPromote(patch.id),
              'Promote approval requested.')}>Request promote</button>
          <span className="muted" style={{ fontSize: 12 }}>
            Patch verified in the isolated worktree — the real repo is
            untouched until promote.</span>
        </>}
        {as === 'promote_pending' && <>
          <button className="btn" disabled={!!busy}
            onClick={() => onAction('promote',
              () => engineering.promotePatch(patch.id),
              'Patch promoted into the repo working tree.')}>
            Promote</button>
          <button className="btn" disabled={approvalBusy}
            onClick={() => onDecideApproval('approve')}>Approve promote</button>
          <button className="btn" disabled={approvalBusy}
            onClick={() => onDecideApproval('deny')}>Deny promote</button>
        </>}
        {as === 'applied' &&
          <p className="muted">Applied — the change is in the repo
            working tree (uncommitted).</p>}
        {as === 'failed' &&
          <p className="muted">Last apply failed — see apply result
            below; a new approval may be requested after fixing the
            cause.</p>}
      </div>
      {patch.apply_result && <pre className="src-transient-body"
        style={{ marginTop: 8 }}>
        {JSON.stringify(patch.apply_result, null, 2).slice(0, 4000)}
      </pre>}
    </>}

    {canApplyFlow && <>
      <h3 className="panel-title-sm">Verification</h3>
      <div className="src-actions">
        <button className="btn" disabled={!!busy}
          onClick={onRunTests}>
          {busy === 'run-tests' ? 'Running…' : 'Run tests'}</button>
        <span className="muted" style={{ fontSize: 12 }}>
          Runs the allowlisted command catalog against the applied or
          verified tree — evidence is recorded server-side.</span>
      </div>
      {evidence && <EvidenceView manifest={evidence} />}
    </>}

    <h3 className="panel-title-sm">Diff</h3>
    {patch.diff
      ? <pre className="src-transient-body" data-testid="patch-diff">{patch.diff}</pre>
      : <p className="muted">No diff recorded.</p>}
    {(patch.verification_plan ?? []).length > 0 && <>
      <h3 className="panel-title-sm">Verification plan</h3>
      <ul>{patch.verification_plan.map((s, i) =>
        <li key={i}>{s}</li>)}</ul>
    </>}
  </div>
}

function EvidenceView({ manifest }: { manifest: EngTestManifest }) {
  return <div style={{ marginTop: 8 }}>
    <p className="muted" style={{ fontSize: 12 }}>
      cwd {manifest.cwd} · mode {manifest.exec_mode} · catalog:{' '}
      {manifest.catalog.join(', ') || '—'}</p>
    {manifest.runs.length === 0 &&
      <p className="muted">No runs recorded.</p>}
    <ul className="src-snap-list">
      {manifest.runs.map(r => <li key={r.id}>
        <span>
          {r.argv?.length ? r.argv.join(' ') : r.command}
          {r.exit_code !== null && r.exit_code !== undefined &&
            <span className={`badge ${r.exit_code === 0 ? 'ok' : 'error'}`}
              style={{ marginLeft: 6 }}>exit {r.exit_code}</span>}
          {r.timed_out && <span className="badge error"
            style={{ marginLeft: 6 }}>timed out</span>}
          {r.truncated && <span className="badge"
            style={{ marginLeft: 6 }}>truncated</span>}
        </span>
        <span className="muted">
          {fmtDuration(r.duration_ms)}
          {r.stdout_bytes ? ` · stdout ${r.stdout_bytes}B` : ''}
          {r.stderr_bytes ? ` · stderr ${r.stderr_bytes}B` : ''}
        </span>
        <span className="muted mono" style={{ fontSize: 11 }}>
          out {r.stdout_sha256?.slice(0, 12)}… · err{' '}
          {r.stderr_sha256?.slice(0, 12)}…</span>
        {r.error && <span className="notice error" role="alert"
          style={{ fontSize: 12 }}>{r.error}</span>}
      </li>)}
    </ul>
  </div>
}

// -------------------------------------------------------------- intel view

function IntelView({ intel }: { intel: EngRepoIntel }) {
  const langs = Object.entries(intel.language_stats ?? {})
    .sort((a, b) => b[1].files - a[1].files)
  return <div>
    <dl className="src-meta">
      <dt>Root</dt><dd className="mono">{intel.root}</dd>
      <dt>Git</dt><dd>{intel.is_git ? 'yes' : 'no'}
        {intel.head_commit ? ` · ${String(intel.head_commit).slice(0, 10)}` : ''}
        {intel.branch ? ` · ${intel.branch}` : ''}
        {intel.dirty ? ' · dirty' : ''}</dd>
      <dt>Files scanned</dt><dd>{intel.files_scanned}
        {intel.dirs_skipped ? ` · ${intel.dirs_skipped} dirs skipped` : ''}
        {intel.walk_capped ? ' · walk capped' : ''}
        {intel.tree_truncated ? ' · tree truncated' : ''}</dd>
      <dt>Generated</dt><dd>{intel.generated_at}</dd>
    </dl>
    {langs.length > 0 && <>
      <h3 className="panel-title-sm">Languages</h3>
      <ul className="src-snap-list">
        {langs.map(([lang, s]) =>
          <li key={lang}><span>{lang}</span>
            <span className="muted">{s.files} files · {s.bytes} bytes</span>
          </li>)}
      </ul>
    </>}
    {(intel.entry_points ?? []).length > 0 && <>
      <h3 className="panel-title-sm">Entry points</h3>
      <ul className="src-snap-list">
        {intel.entry_points.map((e, i) =>
          <li key={i}><span className="mono">{e.path}</span>
            <span className="muted">{e.language} · {e.kind}</span></li>)}
      </ul>
    </>}
    {(intel.file_tree ?? []).length > 0 && <>
      <h3 className="panel-title-sm">File tree</h3>
      <details><summary className="muted"
        style={{ fontSize: 12 }}>show tree</summary>
        <pre className="src-transient-body">
          {intel.file_tree.join('\n').slice(0, 8000)}</pre>
      </details>
    </>}
  </div>
}

// ------------------------------------------------------------------ page

export default function EngineeringPage() {
  const [repos, setRepos] = useState<EngRepo[] | null>(null)
  const [patches, setPatches] = useState<EngPatch[] | null>(null)
  const [listErr, setListErr] = useState<{ kind?: ApiErrorKind; msg: string } | null>(null)
  const [stateFilter, setStateFilter] = useState('')
  const [selectedRepo, setSelectedRepo] = useState<EngRepo | null>(null)
  const [selectedPatch, setSelectedPatch] = useState<EngPatch | null>(null)
  const [intel, setIntel] = useState<EngRepoIntel | null>(null)
  const [intelErr, setIntelErr] = useState<string | null>(null)
  const [evidence, setEvidence] = useState<EngTestManifest | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [actionErr, setActionErr] = useState<string | null>(null)

  // register-repo form
  const [repoPath, setRepoPath] = useState('')
  const [repoName, setRepoName] = useState('')
  // create-patch form
  const [pFiles, setPFiles] = useState('')
  const [pDiff, setPDiff] = useState('')
  const [pTitle, setPTitle] = useState('')
  const [pRationale, setPRationale] = useState('')
  const [pBase, setPBase] = useState('')

  const loadRepos = useCallback(async () => {
    const res = await engineering.listRepos()
    if (res.ok) { setRepos(res.value.items); setListErr(null); return true }
    setListErr({ kind: res.kind,
      msg: errText(res.kind, 'Could not load repositories.', res.message) })
    return false
  }, [])

  const loadPatches = useCallback(async () => {
    const res = await engineering.listPatches(
      stateFilter ? { state: stateFilter } : undefined)
    if (res.ok) { setPatches(res.value.items); return true }
    setListErr({ kind: res.kind,
      msg: errText(res.kind, 'Could not load patches.', res.message) })
    return false
  }, [stateFilter])

  useEffect(() => {
    void loadRepos(); void loadPatches()
  }, [loadRepos, loadPatches])

  const refreshDetail = useCallback(async (id: string) => {
    const g = await engineering.getPatch(id)
    if (g.ok) { setSelectedPatch(g.value); setEvidence(null); return true }
    setSelectedPatch(null)
    setActionErr(errText(g.kind, 'Could not load the patch.', g.message))
    return false
  }, [])

  const selectPatch = useCallback(async (p: EngPatch) => {
    setNotice(null); setActionErr(null)
    setSelectedPatch(p); setEvidence(null)
    await refreshDetail(p.id)
  }, [refreshDetail])

  const selectRepo = useCallback(async (r: EngRepo, refresh = false) => {
    setNotice(null); setActionErr(null); setIntelErr(null)
    setSelectedRepo(r); setIntel(null)
    const res = await engineering.repoIntel(r.id, refresh)
    if (res.ok) setIntel(res.value.intel)
    else setIntelErr(errText(res.kind, 'Could not load repo intel.',
      res.message))
  }, [])

  const run = useCallback(async (key: string,
      fn: () => Promise<ApiResult<EngPatch>>, okMsg: string,
      refreshPatch?: boolean) => {
    setBusy(key); setNotice(null); setActionErr(null)
    try {
      const res = await fn()
      if (res.ok) {
        setNotice(okMsg)
        await loadPatches()
        if (refreshPatch && selectedPatch)
          await refreshDetail(selectedPatch.id)
        else if (refreshPatch) void 0
      } else {
        setActionErr(errText(res.kind, 'The action failed.', res.message))
      }
    } finally { setBusy(null) }
  }, [loadPatches, refreshDetail, selectedPatch])

  const patchAction = (key: string,
      fn: () => Promise<ApiResult<EngPatch>>, okMsg: string) => {
    void run(key, fn, okMsg, true)
  }

  const doRegisterRepo = async () => {
    const path = repoPath.trim()
    if (!path) { setActionErr('Repository path is required.'); return }
    setBusy('register-repo'); setActionErr(null); setNotice(null)
    const res = await engineering.registerRepo(path,
      repoName.trim() || undefined)
    setBusy(null)
    if (!res.ok) {
      setActionErr(errText(res.kind, 'Could not register the repo.',
        res.message))
      return
    }
    setRepoPath(''); setRepoName('')
    await loadRepos()
    await selectRepo(res.value)
    setNotice(`Repo “${res.value.name}” registered.`)
  }

  const doCreatePatch = async () => {
    const files = pFiles.split('\n').map(s => s.trim()).filter(Boolean)
    const diff = pDiff
    if (!selectedRepo) { setActionErr('Select a repository first.'); return }
    if (files.length === 0) {
      setActionErr('At least one changed file path is required.'); return }
    if (!diff.trim()) { setActionErr('Diff is required.'); return }
    setBusy('create-patch'); setActionErr(null); setNotice(null)
    const res = await engineering.createPatch(selectedRepo.id, {
      files_changed: files,
      diff,
      title: pTitle.trim() || undefined,
      rationale: pRationale.trim() || undefined,
      base_commit: pBase.trim() || undefined,
    })
    setBusy(null)
    if (!res.ok) {
      setActionErr(errText(res.kind, 'Could not create the patch.',
        res.message))
      return
    }
    setPFiles(''); setPDiff(''); setPTitle('')
    setPRationale(''); setPBase('')
    await loadPatches()
    await selectPatch(res.value)
    setNotice(`Patch “${res.value.title || res.value.id}” stored as proposed — nothing was applied.`)
  }

  const doRunTests = async () => {
    if (!selectedPatch) return
    setBusy('run-tests'); setNotice(null); setActionErr(null)
    const res = await engineering.runTests(selectedPatch.id)
    setBusy(null)
    if (res.ok) { setEvidence(res.value); setNotice('Test run completed — evidence recorded.') }
    else setActionErr(errText(res.kind, 'Test run failed.', res.message))
  }

  const doDecideApproval = async (decision: 'approve' | 'deny') => {
    if (!selectedPatch?.apply_approval_id) return
    setBusy('decide-approval'); setNotice(null); setActionErr(null)
    const res = await engineering.decideApproval(
      selectedPatch.apply_approval_id, decision)
    setBusy(null)
    if (res.ok) {
      setNotice(`Apply approval ${decision === 'approve' ? 'approved' : 'denied'}.`)
      await refreshDetail(selectedPatch.id)
      await loadPatches()
    } else {
      setActionErr(errText(res.kind, 'Could not decide the approval.',
        res.message))
    }
  }

  const repoNameOf = (id: string) =>
    (repos ?? []).find(r => r.id === id)?.name ?? id

  return <div className="page sources-page">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Repository engineering</span>
        <h1 className="page-title">Engineering</h1>
        <p className="page-sub">Registered repos, read-only intel and
          gated patch proposals. Patches are reviewed, approved and
          applied through explicit policy steps — nothing auto-applies.</p>
      </div>
      <button className="btn" onClick={() => { void loadRepos(); void loadPatches() }}
        disabled={busy === 'refresh'}>
        {busy === 'refresh' ? 'Refreshing…' : 'Refresh'}
      </button>
    </header>

    {listErr && <div className="notice error" role="alert">
      {listErr.msg}{' '}
      <button className="text-button" onClick={() => {
        void loadRepos(); void loadPatches() }}>Retry</button>
    </div>}
    {notice && <div className="notice" role="status">{notice}</div>}
    {actionErr && <div className="notice error" role="alert">{actionErr}</div>}

    <section className="sources-grid">
      <div className="sources-list-panel">
        <form className="src-register" onSubmit={e => {
          e.preventDefault(); void doRegisterRepo() }}>
          <h2 className="panel-title-sm">Register repo</h2>
          <input className="input" placeholder="Absolute path (must be an allowed git work tree)"
            value={repoPath} onChange={e => setRepoPath(e.target.value)}
            aria-label="Repo path" />
          <input className="input" placeholder="Name (optional)"
            value={repoName} onChange={e => setRepoName(e.target.value)}
            aria-label="Repo name" />
          <button className="btn primary" type="submit"
            disabled={busy === 'register-repo'}>
            {busy === 'register-repo' ? 'Registering…' : 'Register'}</button>
        </form>

        {repos === null && !listErr && <p className="muted">Loading repos…</p>}
        {repos !== null && repos.length === 0 && !listErr &&
          <div className="empty-inline"><strong>No repos registered.</strong>
            <span>Register an allowed git work tree above.</span></div>}
        <ul className="src-list">
          {(repos ?? []).map(r => <li key={r.id}>
            <button type="button"
              className={`src-item ${selectedRepo?.id === r.id ? 'active' : ''}`}
              onClick={() => void selectRepo(r)}>
              <span className="src-item-name">{r.name}</span>
              <span className="src-item-meta">{r.path}</span>
              <span className="src-item-status">
                {r.is_git ? 'git' : 'not git'}</span>
            </button>
          </li>)}
        </ul>

        <h2 className="panel-title-sm" style={{ marginTop: 16 }}>Patches</h2>
        <select className="input" value={stateFilter}
          onChange={e => setStateFilter(e.target.value)}
          aria-label="Filter patches by state">
          {PATCH_STATES.map(s =>
            <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
        {patches === null && !listErr && <p className="muted">Loading patches…</p>}
        {patches !== null && patches.length === 0 && !listErr &&
          <div className="empty-inline"><strong>No patches.</strong>
            <span>Select a repo and create a proposal below.</span></div>}
        <ul className="src-list">
          {(patches ?? []).map(p => <li key={p.id}>
            <button type="button"
              className={`src-item ${selectedPatch?.id === p.id ? 'active' : ''}`}
              onClick={() => void selectPatch(p)}>
              <span className="src-item-name">
                {p.title || p.id}</span>
              <span className="src-item-meta">
                {repoNameOf(p.repo_id)} · {p.files_changed?.length ?? 0} files</span>
              <span className="src-item-status">
                {stateBadge(p.state)}
                {p.apply_state !== 'none' &&
                  <span className="badge" style={{ marginLeft: 4 }}>
                    {p.apply_state}</span>}
              </span>
            </button>
          </li>)}
        </ul>
      </div>

      <div className="sources-detail-panel">
        {selectedPatch && <PatchDetail patch={selectedPatch}
          busy={busy} evidence={evidence}
          onAction={patchAction} onRunTests={() => void doRunTests()}
          onDecideApproval={d => void doDecideApproval(d)}
          approvalBusy={busy === 'decide-approval'} />}
        {!selectedPatch && selectedRepo && <>
          <div className="src-detail-head">
            <h2 className="panel-title-sm">{selectedRepo.name}</h2>
            {stateBadge(selectedRepo.is_git ? 'git' : 'no-git')}
          </div>
          <dl className="src-meta">
            <dt>Path</dt><dd className="mono">{selectedRepo.path}</dd>
            <dt>Owner</dt><dd>{selectedRepo.owner_id}</dd>
            <dt>Head</dt>
            <dd>{selectedRepo.head_commit
              ? String(selectedRepo.head_commit).slice(0, 12) : '—'}</dd>
            <dt>Registered</dt><dd>{fmtTime(selectedRepo.created_at)}</dd>
          </dl>
          {intelErr && <div className="notice error" role="alert">
            {intelErr}{' '}
            <button className="text-button"
              onClick={() => void selectRepo(selectedRepo, true)}>
              Retry</button></div>}
          {!intel && !intelErr && <p className="muted">Loading intel…</p>}
          {intel && <>
            <div className="src-actions">
              <button className="btn" disabled={busy === 'intel'}
                onClick={() => void selectRepo(selectedRepo, true)}>
                Refresh intel</button>
            </div>
            <IntelView intel={intel} />
          </>}
          <h3 className="panel-title-sm">New patch proposal</h3>
          <input className="input" placeholder="Title (optional)"
            value={pTitle} onChange={e => setPTitle(e.target.value)}
            aria-label="Patch title" />
          <input className="input" placeholder="Base commit (optional)"
            value={pBase} onChange={e => setPBase(e.target.value)}
            aria-label="Patch base commit" />
          <textarea className="input" rows={3}
            placeholder="Changed file paths — one per line"
            value={pFiles} onChange={e => setPFiles(e.target.value)}
            aria-label="Patch files changed" />
          <textarea className="input" rows={8}
            placeholder="Unified diff"
            value={pDiff} onChange={e => setPDiff(e.target.value)}
            aria-label="Patch diff" />
          <textarea className="input" rows={2}
            placeholder="Rationale (optional)"
            value={pRationale} onChange={e => setPRationale(e.target.value)}
            aria-label="Patch rationale" />
          <div className="src-actions">
            <button className="btn primary"
              disabled={busy === 'create-patch'}
              onClick={() => void doCreatePatch()}>
              {busy === 'create-patch' ? 'Creating…' : 'Create proposal'}</button>
            <span className="muted" style={{ fontSize: 12 }}>
              Stored as <em>proposed</em> — review and approval are
              separate explicit steps.</span>
          </div>
        </>}
        {!selectedPatch && !selectedRepo &&
          <div className="empty-inline"><strong>Select a repo or patch.</strong>
            <span>Repo intel and patch review, apply and promote
              controls appear here.</span></div>}
      </div>
    </section>
  </div>
}

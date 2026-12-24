import { useCallback, useEffect, useMemo, useState } from 'react'
import { rama } from '../../lib/api/ramaAdapter'
import { engineering, type EngRepo } from '../../lib/engineering/engineering'
import { useAppActions } from '../../lib/store/AppStore'
import './RepositoryHubPage.css'

type Forge = { id: string; name: string; connected: boolean; base_url?: string | null; updated_at?: number | null }
type RemoteRepo = { id: string | number; full_name: string; name?: string; description?: string | null; html_url?: string; default_branch?: string; private?: boolean }
type ChangeItem = { id: string | number; title?: string; name?: string; state?: string; status?: string; conclusion?: string; branch?: string; url?: string; author?: string; created_at?: string; updated_at?: string }
type InlineReviewComment = { path: string; line: number; side: 'LEFT' | 'RIGHT'; body: string }
type PullRequestDetail = { number: number; title?: string; body?: string; state?: string; url?: string; author?: string; base_branch?: string; head_branch?: string; draft?: boolean; mergeable?: boolean | null; files: { filename?: string; status?: string; additions?: number; deletions?: number; patch?: string }[]; reviews: { id?: number; state?: string; body?: string; author?: string; submitted_at?: string }[]; comments: { id?: number; body?: string; author?: string; created_at?: string; path?: string; line?: number }[]; pagination?: { files_truncated?: boolean; reviews_truncated?: boolean; issue_comments_truncated?: boolean; inline_comments_truncated?: boolean } }
type Workflow = { id: number | string; name: string; path?: string; state?: string; url?: string }
type ActionJob = { id: string | number; name: string; stage?: string; status?: string; conclusion?: string; started_at?: string; completed_at?: string; html_url?: string; failure_reason?: string; allow_failure?: boolean; steps?: { name?: string; status?: string; conclusion?: string }[] }
type GitOverview = { branch?: string | null; head_commit?: string | null; dirty?: boolean; status?: string; branches?: string[]; recent_commits?: string[][]; diff_stat?: string }
type Quality = { score: number; counts: Record<string, number>; findings: { severity: string; category: string; path: string; message: string }[] }
type ManagedWorktree = { id: string; path: string; dirty: boolean; change_count: number }
type WorktreeFile = { path: string; exists: boolean; content: string; sha256?: string | null; size_bytes?: number }
type BisectProgress = { low: number; high: number; current: number | null }
type Release = { available: boolean; tag?: string; name?: string; html_url?: string; published_at?: string; body?: string; assets?: { name: string; size?: number; download_url?: string }[]; integrity?: string; automatic_install?: boolean; message?: string }

const FORGE_CHOICES = [
  { id: 'github', name: 'GitHub' }, { id: 'gitlab', name: 'GitLab' },
  { id: 'bitbucket', name: 'Bitbucket' }, { id: 'gitea', name: 'Gitea' },
  { id: 'forgejo', name: 'Forgejo' },
]
const err = (e: unknown) => e instanceof Error ? e.message : 'The request could not be completed.'
const fmtDate = (value?: string | number | null) => {
  if (!value) return '—'
  const date = typeof value === 'number' ? new Date(value * 1000) : new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}
const enc = (value: string) => encodeURIComponent(value)
export const formatReviewPatch = (patch?: string) => {
  if (!patch) return ''
  let oldLine = 0
  let newLine = 0
  return patch.split('\n').map(row => {
    const hunk = row.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/)
    if (hunk) {
      oldLine = Number(hunk[1])
      newLine = Number(hunk[2])
      return row
    }
    if (row.startsWith('\\ No newline')) return row
    const oldNumber = (value: number | null) => value === null ? '     ' : String(value).padStart(5)
    if (row.startsWith('+') && !row.startsWith('+++')) {
      return oldNumber(null) + ' ' + oldNumber(newLine++) + ' | + ' + row.slice(1)
    }
    if (row.startsWith('-') && !row.startsWith('---')) {
      return oldNumber(oldLine++) + ' ' + oldNumber(null) + ' | - ' + row.slice(1)
    }
    if (row.startsWith(' ')) {
      return oldNumber(oldLine++) + ' ' + oldNumber(newLine++) + ' |   ' + row.slice(1)
    }
    return row
  }).join('\n')
}
export type ReviewLinePosition = { line: number; side: 'LEFT' | 'RIGHT' }
export const getReviewLinePositions = (patch?: string): ReviewLinePosition[] => {
  if (!patch) return []
  let oldLine = 0
  let newLine = 0
  const seen = new Set<string>()
  const positions: ReviewLinePosition[] = []
  const add = (line: number, side: 'LEFT' | 'RIGHT') => {
    if (!Number.isSafeInteger(line) || line < 1) return
    const key = side + ':' + line
    if (seen.has(key)) return
    seen.add(key)
    positions.push({ line, side })
  }
  for (const row of patch.split('\n')) {
    const hunk = row.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/)
    if (hunk) {
      oldLine = Number(hunk[1])
      newLine = Number(hunk[2])
      continue
    }
    if (row.startsWith('\\') || row.startsWith('+++') || row.startsWith('---')) continue
    if (row.startsWith('+')) {
      add(newLine, 'RIGHT')
      newLine += 1
    } else if (row.startsWith('-')) {
      add(oldLine, 'LEFT')
      oldLine += 1
    } else if (row.startsWith(' ')) {
      add(oldLine, 'LEFT')
      add(newLine, 'RIGHT')
      oldLine += 1
      newLine += 1
    }
  }
  return positions
}

export const isValidWorktreeTaskId = (value: string) =>
  /^[a-zA-Z0-9][a-zA-Z0-9._-]{1,31}$/.test(value.trim())
export const isValidBaseCommit = (value: string) =>
  /^[a-fA-F0-9]{7,40}$/.test(value.trim())
export const isValidWorktreeFilePath = (value: string) => {
  const parts = value.split('/')
  return value.length > 0 && value.length <= 1000 &&
    !value.startsWith('/') && !value.includes('\\') &&
    ![...value].some(char => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127) &&
    parts.every(part => part.length > 0 && part !== '.' && part !== '..' &&
      !part.includes(':') && part.toLowerCase() !== '.git')
}
export const nextBisectIndex = (low: number, high: number): number | null =>
  high - low > 1 ? Math.floor((low + high) / 2) : null
export const applyBisectDecision = (
  low: number, high: number, current: number, decision: 'good' | 'bad',
): BisectProgress & { firstBadIndex: number | null } => {
  const nextLow = decision === 'good' ? current : low
  const nextHigh = decision === 'bad' ? current : high
  const next = nextBisectIndex(nextLow, nextHigh)
  return {
    low: nextLow,
    high: nextHigh,
    current: next,
    firstBadIndex: next === null ? nextHigh : null,
  }
}

export default function RepositoryHubPage() {
  const app = useAppActions()
  const [forges, setForges] = useState<Forge[]>([])
  const [forge, setForge] = useState('github')
  const [token, setToken] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [remoteRepos, setRemoteRepos] = useState<RemoteRepo[]>([])
  const [remoteRepo, setRemoteRepo] = useState('')
  const [remoteRepoPage, setRemoteRepoPage] = useState(1)
  const [remoteReposHasMore, setRemoteReposHasMore] = useState(false)
  const [pullRequests, setPullRequests] = useState<ChangeItem[]>([])
  const [pipelines, setPipelines] = useState<ChangeItem[]>([])
  const [prDetail, setPrDetail] = useState<PullRequestDetail | null>(null)
  const [reviewBody, setReviewBody] = useState('')
  const [reviewEvent, setReviewEvent] = useState<'COMMENT' | 'APPROVE' | 'REQUEST_CHANGES'>('COMMENT')
  const [inlineComments, setInlineComments] = useState<InlineReviewComment[]>([])
  const [inlinePath, setInlinePath] = useState('')
  const [inlineLine, setInlineLine] = useState('1')
  const [inlineSide, setInlineSide] = useState<'LEFT' | 'RIGHT'>('RIGHT')
  const [inlineBody, setInlineBody] = useState('')
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [workflowId, setWorkflowId] = useState('')
  const [dispatchRef, setDispatchRef] = useState('main')
  const [dispatchInputs, setDispatchInputs] = useState('{}')
  const [selectedRunId, setSelectedRunId] = useState('')
  const [runJobs, setRunJobs] = useState<ActionJob[]>([])
  const [runJobsTruncated, setRunJobsTruncated] = useState(false)
  const [localRepos, setLocalRepos] = useState<EngRepo[]>([])
  const [localRepoId, setLocalRepoId] = useState('')
  const [git, setGit] = useState<GitOverview | null>(null)
  const [quality, setQuality] = useState<Quality | null>(null)
  const [worktrees, setWorktrees] = useState<ManagedWorktree[]>([])
  const [worktreeTaskId, setWorktreeTaskId] = useState(() => 'task-' + Date.now().toString(36))
  const [worktreeBaseCommit, setWorktreeBaseCommit] = useState('')
  const [copilotTask, setCopilotTask] = useState('Review this repository and identify the highest-value improvements. Explain the evidence and propose a safe, tested implementation plan.')
  const [goodCommit, setGoodCommit] = useState('')
  const [badCommit, setBadCommit] = useState('')
  const [bisectPlan, setBisectPlan] = useState<Record<string, unknown> | null>(null)
  const [bisectCandidates, setBisectCandidates] = useState<string[][]>([])
  const [bisectProgress, setBisectProgress] = useState<BisectProgress | null>(null)
  const [bisectHistory, setBisectHistory] = useState<{ index: number; decision: 'good' | 'bad' }[]>([])
  const [baseText, setBaseText] = useState('')
  const [oursText, setOursText] = useState('')
  const [theirsText, setTheirsText] = useState('')
  const [mergeResult, setMergeResult] = useState<Record<string, unknown> | null>(null)
  const [mergeOutput, setMergeOutput] = useState('')
  const [mergeTargetWorktree, setMergeTargetWorktree] = useState('')
  const [mergeTargetPath, setMergeTargetPath] = useState('')
  const [mergeTargetSha, setMergeTargetSha] = useState<string | null>(null)
  const [release, setRelease] = useState<Release | null>(null)
  const [releaseChannel, setReleaseChannel] = useState<'stable' | 'beta'>('stable')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const selectedForge = useMemo(() => forges.find(x => x.id === forge), [forges, forge])
  const connectedForge = Boolean(selectedForge?.connected)
  const localRepo = useMemo(() => localRepos.find(x => x.id === localRepoId) ?? null, [localRepos, localRepoId])
  const selectedRemote = useMemo(() => remoteRepos.find(x => x.full_name === remoteRepo) ?? null, [remoteRepos, remoteRepo])
  const currentBisectCandidate = bisectProgress?.current === null || bisectProgress?.current === undefined
    ? null : bisectCandidates[bisectProgress.current]
  const firstBadCandidate = bisectProgress && bisectProgress.current === null
    ? bisectCandidates[bisectProgress.high] : null
  const mergeOutputHasConflictMarkers = /^(<<<<<<<|=======|>>>>>>>|\|\|\|\|\|\|\|)/m.test(mergeOutput)

  const loadForges = useCallback(async () => {
    const result = await rama<{ items: Forge[] }>('/api/v6/repository/forges')
    setForges(result.items ?? [])
  }, [])

  const loadLocalRepos = useCallback(async () => {
    const result = await engineering.listRepos()
    if (result.ok) {
      setLocalRepos(result.value.items)
      setLocalRepoId(current => current || result.value.items[0]?.id || '')
    }
  }, [])

  const loadRelease = useCallback(async (channel: 'stable' | 'beta') => {
    const result = await rama<Release>('/api/v6/repository/releases/latest?channel=' + channel)
    setRelease(result)
  }, [])

  useEffect(() => {
    let live = true
    Promise.all([loadForges(), loadLocalRepos(), loadRelease('stable')]).catch(e => {
      if (live) setError(err(e))
    })
    return () => { live = false }
  }, [loadForges, loadLocalRepos, loadRelease])

  const run = async (key: string, fn: () => Promise<void>, message?: string) => {
    setBusy(key); setError(''); setNotice('')
    try {
      await fn()
      if (message) setNotice(message)
    } catch (e) { setError(err(e)) }
    finally { setBusy('') }
  }

  const loadRemoteRepos = async (provider = forge, page = 1, append = false) => {
    await run('repositories', async () => {
      const result = await rama<{ items: RemoteRepo[]; has_more?: boolean; page?: number }>(
        '/api/v6/repository/forges/' + provider + '/repositories?page=' + page,
      )
      const incoming = result.items ?? []
      setRemoteRepos(current => {
        if (!append) return incoming
        const seen = new Set(current.map(item => item.full_name))
        return [...current, ...incoming.filter(item => !seen.has(item.full_name))]
      })
      setRemoteRepo(current => append ? current || incoming[0]?.full_name || '' : incoming[0]?.full_name || '')
      setRemoteRepoPage(result.page ?? page)
      setRemoteReposHasMore(Boolean(result.has_more))
      if (!append) {
        setPullRequests([]); setPipelines([])
      }
    }, append ? 'More repositories loaded.' : 'Repository list refreshed.')
  }

  const connect = async () => {
    if (forge === 'github') {
      app.setView('settings')
      return
    }
    await run('connect', async () => {
      const result = await rama<{ account: string }>('/api/v6/repository/forges/' + forge + '/connection', {
        method: 'PUT', body: { token, ...(baseUrl.trim() ? { base_url: baseUrl.trim() } : {}) },
      })
      setToken('')
      await loadForges()
      setNotice('Forge connection verified for ' + result.account + '. Credentials are encrypted and scoped to your Rama account.')
    })
  }

  const disconnect = async () => {
    if (forge === 'github') { app.setView('settings'); return }
    await run('disconnect', async () => {
      await rama('/api/v6/repository/forges/' + forge + '/connection', { method: 'DELETE' })
      setRemoteRepos([]); setRemoteRepo(''); setRemoteRepoPage(1); setRemoteReposHasMore(false); setPullRequests([]); setPipelines([])
      await loadForges()
    }, 'Forge disconnected from this Rama account.')
  }

  const remoteRoot = () => {
    if (!selectedRemote) throw new Error('Select a remote repository first.')
    const parts = selectedRemote.full_name.split('/')
    if (parts.length < 2 || parts.length > (forge === 'gitlab' ? 10 : 2)) {
      throw new Error('This forge returned a repository name that cannot be addressed safely.')
    }
    return '/api/v6/repository/forges/' + forge + '/repositories/' + parts.map(enc).join('/')
  }

  const loadForgeWork = async () => {
    if (!selectedRemote) return
    await run('remote-work', async () => {
      const root = remoteRoot()
      const [prs, runs, flow] = await Promise.all([
        rama<{ items: ChangeItem[] }>(root + '/pull-requests'),
        rama<{ items: ChangeItem[] }>(root + '/pipelines'),
        forge === 'github'
          ? rama<{ items: Workflow[] }>(root + '/workflows')
          : Promise.resolve({ items: [] as Workflow[] }),
      ])
      setPullRequests(prs.items ?? [])
      setPipelines(runs.items ?? [])
      setWorkflows(flow.items ?? [])
      setWorkflowId(flow.items?.[0] ? String(flow.items[0].id) : '')
      setPrDetail(null)
      setRunJobs([])
      setSelectedRunId('')
    }, 'Pull requests, workflows and pipeline activity loaded.')
  }

  const loadPullRequest = async (id: string | number) => {
    await run('pr-detail', async () => {
      const result = await rama<PullRequestDetail>(remoteRoot() + '/pull-requests/' + enc(String(id)))
      setPrDetail(result)
      setReviewBody('')
      setInlineComments([])
      const firstReviewFile = result.files.find(file => file.filename && file.patch)
      const firstReviewPosition = getReviewLinePositions(firstReviewFile?.patch)[0]
      setInlinePath(firstReviewFile?.filename ?? '')
      setInlineLine(String(firstReviewPosition?.line ?? 1))
      setInlineSide(firstReviewPosition?.side ?? 'RIGHT')
      setInlineBody('')
    })
  }

  const selectedReviewFile = prDetail?.files.find(file => file.filename === inlinePath)
  const reviewLinePositions = getReviewLinePositions(selectedReviewFile?.patch)
  const selectedReviewPositionIsValid = reviewLinePositions.some(
    position => position.line === Number(inlineLine) && position.side === inlineSide,
  )

  const queueInlineComment = () => {
    const line = Number(inlineLine)
    if (!inlinePath || !selectedReviewPositionIsValid || !Number.isSafeInteger(line)
        || !inlineBody.trim() || inlineBody.trim().length > 5000) return
    setInlineComments(current => current.length >= 30
      ? current
      : [...current, { path: inlinePath, line, side: inlineSide, body: inlineBody.trim() }])
    setInlineBody('')
  }

  const submitReview = async () => {
    if (!prDetail || (reviewEvent !== 'APPROVE' && !reviewBody.trim())) return
    await run('pr-review', async () => {
      await rama(remoteRoot() + '/pull-requests/' + enc(String(prDetail.number)) + '/reviews', {
        body: {
          event: reviewEvent,
          body: reviewBody.trim(),
          ...(forge === 'github' && inlineComments.length ? { comments: inlineComments } : {}),
        },
      })
      const result = await rama<PullRequestDetail>(remoteRoot() + '/pull-requests/' + enc(String(prDetail.number)))
      setPrDetail(result)
      setReviewBody('')
      setInlineComments([])
      setInlineBody('')
    }, 'Review submitted to the forge.')
  }

  const loadRunJobs = async (runId: string | number) => {
    await run('run-jobs', async () => {
      const result = await rama<{ items: ActionJob[]; truncated?: boolean }>(remoteRoot() + '/pipelines/' + enc(String(runId)) + '/jobs')
      setSelectedRunId(String(runId))
      setRunJobs(result.items ?? [])
      setRunJobsTruncated(Boolean(result.truncated))
    })
  }

  const controlWorkflowRun = async (runId: string | number, action: 'rerun' | 'rerun-failed' | 'cancel') => {
    await run('run-action', async () => {
      await rama(remoteRoot() + '/pipelines/' + enc(String(runId)) + '/' + action, { method: 'POST', body: {} })
      setNotice('Workflow action sent. Refresh pipeline activity to confirm the new run state.')
    })
  }

  const dispatchWorkflow = async () => {
    if (!workflowId.trim()) return
    await run('dispatch', async () => {
      let inputs: Record<string, string>
      try {
        const parsed: unknown = JSON.parse(dispatchInputs || '{}')
        if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object'
            || Object.values(parsed).some(value => typeof value !== 'string')) {
          throw new Error('Inputs must be a JSON object with string values.')
        }
        inputs = parsed as Record<string, string>
      } catch (e) {
        if (e instanceof Error) throw e
        throw new Error('Workflow inputs must be valid JSON.', { cause: e })
      }
      await rama(remoteRoot() + '/workflows/' + enc(workflowId) + '/dispatch', {
        body: { ref: dispatchRef.trim(), inputs },
      })
    }, 'Workflow dispatch requested. Check the Actions run list for its result.')
  }

  const loadLocalIntelligence = async () => {
    if (!localRepo) return
    await run('local-intel', async () => {
      const id = enc(localRepo.id)
      const [gitState, qualityState, treeState] = await Promise.all([
        rama<GitOverview>('/api/v6/repository/repos/' + id + '/git'),
        rama<Quality>('/api/v6/repository/repos/' + id + '/quality'),
        rama<{ items: ManagedWorktree[] }>('/api/v6/repository/repos/' + id + '/worktrees'),
      ])
      setGit(gitState); setQuality(qualityState); setWorktrees(treeState.items ?? [])
      setMergeTargetWorktree(current => current || treeState.items?.[0]?.id || '')
      setWorktreeBaseCommit(current => current || gitState.head_commit || '')
    }, 'Repository intelligence refreshed.')
  }

  const openCopilot = async () => {
    if (!localRepo) return
    await run('copilot', async () => {
      const result = await rama<{ prompt: string }>('/api/v6/repository/repos/' + enc(localRepo.id) + '/copilot/context', {
        body: { task: copilotTask },
      })
      const thread = await app.newThread()
      app.setDraft(thread.id, result.prompt)
      app.setView('chat')
    })
  }

  const createWorktree = async () => {
    if (!localRepo || !git?.head_commit) return
    const id = worktreeTaskId.trim()
    const baseCommit = worktreeBaseCommit.trim() || git.head_commit
    if (!isValidWorktreeTaskId(id)) {
      setError('Task/worktree ID must be 2–32 characters and use only letters, numbers, dot, underscore or hyphen.')
      return
    }
    if (!isValidBaseCommit(baseCommit)) {
      setError('Base commit must be a 7–40 character Git commit SHA.')
      return
    }
    await run('worktree', async () => {
      await rama('/api/v6/repository/repos/' + enc(localRepo.id) + '/worktrees', {
        body: { id, base_commit: baseCommit },
      })
      setWorktreeTaskId('task-' + Date.now().toString(36))
      await loadLocalIntelligence()
    }, 'Isolated task worktree created.')
  }

  const removeWorktree = async (id: string) => {
    if (!localRepo) return
    await run('remove-worktree', async () => {
      await rama('/api/v6/repository/repos/' + enc(localRepo.id) + '/worktrees/' + enc(id), { method: 'DELETE' })
      await loadLocalIntelligence()
    }, 'Worktree removed.')
  }

  const planBisect = async () => {
    if (!localRepo) return
    await run('bisect', async () => {
      const result = await rama<Record<string, unknown>>('/api/v6/repository/repos/' + enc(localRepo.id) + '/bisect/plan', {
        body: { good_commit: goodCommit.trim(), bad_commit: badCommit.trim() },
      })
      setBisectPlan(result)
      const candidates = Array.isArray(result.candidate_commits)
        ? (result.candidate_commits as unknown[]).filter((row): row is string[] =>
            Array.isArray(row) && row.every(value => typeof value === 'string'))
        : []
      setBisectCandidates(candidates)
      setBisectHistory([])
      setBisectProgress(candidates.length && result.guided_bisect_supported !== false
        ? { low: -1, high: candidates.length - 1, current: nextBisectIndex(-1, candidates.length - 1) }
        : null)
    }, 'Guided regression bisection prepared. Run your deterministic test in an isolated worktree.')
  }

  const markBisectCandidate = (decision: 'good' | 'bad') => {
    if (!bisectProgress || bisectProgress.current === null) return
    const index = bisectProgress.current
    setBisectHistory(previous => [...previous, { index, decision }])
    setBisectProgress(applyBisectDecision(
      bisectProgress.low, bisectProgress.high, index, decision,
    ))
  }

  const loadMergeTarget = async () => {
    if (!localRepo || !mergeTargetWorktree || !isValidWorktreeFilePath(mergeTargetPath)) {
      setError('Select a task worktree and enter a safe relative file path.')
      return
    }
    await run('merge-file-load', async () => {
      const result = await rama<WorktreeFile>(
        '/api/v6/repository/repos/' + enc(localRepo.id) + '/worktrees/' +
          enc(mergeTargetWorktree) + '/file?path=' + enc(mergeTargetPath),
      )
      setOursText(result.content || '')
      setMergeTargetSha(result.exists ? result.sha256 || null : null)
      setMergeResult(null)
      setMergeOutput('')
      setNotice(result.exists
        ? 'Loaded the current task-worktree file as Ours. Its SHA-256 is pinned for a safe replace.'
        : 'The target does not exist yet. Saving will create it inside the selected task worktree.')
    }, 'Task-worktree merge target loaded.')
  }

  const previewMerge = async () => {
    await run('merge', async () => {
      const result = await rama<Record<string, unknown>>('/api/v6/repository/merge/preview', {
        body: { base: baseText, ours: oursText, theirs: theirsText },
      })
      setMergeResult(result)
      setMergeOutput(String(result.merged_text || ''))
    }, 'Three-way merge preview generated. Review or resolve the output before saving it to a task worktree.')
  }

  const saveMergeOutput = async () => {
    if (!localRepo || !mergeTargetWorktree || !isValidWorktreeFilePath(mergeTargetPath) ||
        !mergeResult || mergeOutputHasConflictMarkers) return
    await run('merge-save', async () => {
      const result = await rama<{ sha256: string; dirty: boolean; change_count: number }>(
        '/api/v6/repository/repos/' + enc(localRepo.id) + '/worktrees/' +
          enc(mergeTargetWorktree) + '/file',
        { method: 'POST', body: {
          path: mergeTargetPath, content: mergeOutput, expected_sha256: mergeTargetSha,
        } },
      )
      setMergeTargetSha(result.sha256)
      setWorktrees(current => current.map(item =>
        item.id === mergeTargetWorktree
          ? { ...item, dirty: result.dirty, change_count: result.change_count }
          : item,
      ))
    }, 'Reviewed merge result saved to the isolated task worktree. The registered repository was not changed and no commit was created.')
  }

  return <div className="page repository-hub-page">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Rama developer platform</span>
        <h1 className="page-title">Repository Hub</h1>
        <p className="page-sub">AI-assisted repository engineering, multi-forge collaboration, regression analysis, release intelligence and isolated workspaces.</p>
      </div>
      <button className="btn" onClick={() => void Promise.all([loadForges(), loadLocalRepos(), loadRelease(releaseChannel)]).catch(e => setError(err(e)))} disabled={!!busy}>Refresh all</button>
    </header>
    {error && <div className="notice error" role="alert">{error}</div>}
    {notice && <div className="notice" role="status">{notice}</div>}

    <section className="repo-hub-section">
      <div className="repo-hub-section-head">
        <div><h2>Multi-Forge Integration Platform</h2><p>Connect the code hosts your team uses. Tokens are encrypted server-side and isolated per Rama user.</p></div>
      </div>
      <div className="repo-hub-connect">
        <label>Forge<select className="input" value={forge} onChange={e => { setForge(e.target.value); setRemoteRepos([]); setRemoteRepo(''); setRemoteRepoPage(1); setRemoteReposHasMore(false); setPullRequests([]); setPipelines([]); setWorkflows([]); setPrDetail(null); setInlineComments([]); setInlineBody(''); setRunJobs([]); setSelectedRunId(''); setReviewEvent('COMMENT') }}>
          {FORGE_CHOICES.map(x => <option value={x.id} key={x.id}>{x.name}</option>)}
        </select></label>
        <div className="repo-hub-status">
          <span className={'badge ' + (connectedForge ? 'ok' : '')}>{connectedForge ? 'Connected' : 'Not connected'}</span>
          <span className="muted">{selectedForge?.base_url || (forge === 'github' ? 'GitHub OAuth in Settings' : 'Official provider API')}</span>
        </div>
        {forge !== 'github' && <label>Access token<input className="input" type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} placeholder="Paste a scoped repository access token" /></label>}
        {(forge === 'gitlab' || forge === 'gitea' || forge === 'forgejo') && <label>Forge API URL<input className="input" value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="https://git.example.com (GitLab API v4 is added automatically)" /></label>}
        <div className="repo-hub-actions">
          {forge === 'github'
            ? <button className="btn primary" onClick={() => app.setView('settings')}>Manage GitHub OAuth</button>
            : <button className="btn primary" disabled={!token.trim() || !!busy} onClick={() => void connect()}>{busy === 'connect' ? 'Connecting…' : connectedForge ? 'Update connection' : 'Connect forge'}</button>}
          {connectedForge && <button className="btn" disabled={!!busy} onClick={() => void disconnect()}>Disconnect</button>}
          <button className="btn" disabled={!connectedForge || !!busy} onClick={() => void loadRemoteRepos()}>{busy === 'repositories' ? 'Loading…' : 'Load repositories'}</button>
        </div>
      </div>
      {remoteRepos.length > 0 && <div className="repo-hub-remote">
        <label>Repository<select className="input" value={remoteRepo} onChange={e => { setRemoteRepo(e.target.value); setPrDetail(null); setInlineComments([]); setInlineBody(''); setPullRequests([]); setPipelines([]); setWorkflows([]); setRunJobs([]); setSelectedRunId('') }}>
          {remoteRepos.map(r => <option key={String(r.id)} value={r.full_name}>{r.full_name}</option>)}
        </select></label>
        {remoteReposHasMore && <button className="btn" disabled={!!busy} onClick={() => void loadRemoteRepos(forge, remoteRepoPage + 1, true)}>{busy === 'repositories' ? 'Loading…' : 'Load more repositories'}</button>}
        <button className="btn" disabled={!selectedRemote || !!busy} onClick={() => void loadForgeWork()}>{busy === 'remote-work' ? 'Loading…' : 'Open collaboration activity'}</button>
        <div className="repo-hub-columns">
          <div><h3>{forge === 'github' ? 'GitHub Pull Request Review Studio' : forge === 'gitlab' ? 'GitLab Merge Request Review Studio' : 'Pull Request Review Studio'}</h3>
            {pullRequests.length === 0 ? <p className="muted">Load collaboration activity to see open reviews.</p> : <ul>{pullRequests.map(x => <li key={String(x.id)}>
              <button className="repo-hub-link" onClick={() => void loadPullRequest(x.id)} disabled={!!busy}>{x.title || ('Request #' + x.id)}</button>
              <small>{x.state} · {x.author || 'unknown author'}</small>
            </li>)}</ul>}
          </div>
          <div><h3>CI/CD Pipeline Control Center</h3>
            {pipelines.length === 0 ? <p className="muted">No pipeline runs returned, or activity has not been loaded.</p> : <ul>{pipelines.map(x => <li key={String(x.id)}>
              {['github', 'gitlab', 'gitea', 'forgejo', 'bitbucket'].includes(forge) ? <button className="repo-hub-link" onClick={() => void loadRunJobs(x.id)} disabled={!!busy}>{x.name || ('Run #' + x.id)}</button> : <a href={x.url || '#'} target="_blank" rel="noreferrer noopener">{x.name || ('Run #' + x.id)}</a>}
              <small>{x.status}{x.conclusion ? ' · ' + x.conclusion : ''}{x.branch ? ' · ' + x.branch : ''}</small>
              {(() => {
                const status = String(x.status || '').toLowerCase()
                const active = ['in_progress', 'queued', 'running', 'pending', 'created',
                  'preparing', 'waiting_for_resource', 'scheduled', 'canceling'].includes(status)
                const completed = ['completed', 'success', 'successful', 'failed', 'failure',
                  'error', 'canceled', 'cancelled', 'stopped', 'halted'].includes(status)
                if (active && ['github', 'gitlab', 'gitea', 'forgejo', 'bitbucket'].includes(forge)) {
                  return <button className="btn" disabled={!!busy}
                    onClick={() => void controlWorkflowRun(x.id, 'cancel')}>Stop</button>
                }
                if (!completed) return null
                if (forge === 'github') return <span className="repo-hub-action-buttons">
                  <button className="btn" disabled={!!busy}
                    onClick={() => void controlWorkflowRun(x.id, 'rerun-failed')}>Rerun failed</button>
                  <button className="btn" disabled={!!busy}
                    onClick={() => void controlWorkflowRun(x.id, 'rerun')}>Rerun all</button>
                </span>
                if (forge === 'gitlab' && ['failed', 'failure', 'error', 'canceled', 'cancelled'].includes(status)) {
                  return <button className="btn" disabled={!!busy}
                    onClick={() => void controlWorkflowRun(x.id, 'rerun-failed')}>Retry failed/canceled jobs</button>
                }
                if (forge === 'gitea' || forge === 'forgejo') {
                  return <button className="btn" disabled={!!busy}
                    onClick={() => void controlWorkflowRun(x.id, 'rerun')}>Rerun workflow</button>
                }
                return null
              })()}
            </li>)}</ul>}
          </div>
        </div>
        {prDetail && <div className="repo-hub-pr-studio">
          <div className="repo-hub-section-head">
            <div><h3>#{prDetail.number} · {prDetail.title}</h3><p>{prDetail.author || 'Unknown author'} · {prDetail.head_branch || 'head'} → {prDetail.base_branch || 'base'} · {prDetail.state}</p></div>
            {prDetail.url && <a href={prDetail.url} target="_blank" rel="noreferrer noopener">Open on forge</a>}
          </div>
          {prDetail.body && <pre>{prDetail.body}</pre>}
          <h4>Changed files ({prDetail.files.length})</h4>
          {prDetail.pagination?.files_truncated && <p className="notice">Rama inspected the first 1,000 changed files. This pull request has more; use the forge UI for files beyond that safety limit.</p>}
          {(prDetail.pagination?.reviews_truncated || prDetail.pagination?.issue_comments_truncated || prDetail.pagination?.inline_comments_truncated) && <p className="notice">Some review or discussion history exceeds Rama's bounded retrieval limit and may be incomplete.</p>}
          <div className="repo-hub-pr-files">{prDetail.files.map((file, i) => <details key={(file.filename || 'file') + i}>
            <summary>{file.filename || 'Changed file'} · {file.status || 'changed'} {file.additions !== undefined ? '+' + file.additions : ''} {file.deletions !== undefined ? '-' + file.deletions : ''}</summary>
            {file.patch ? <pre>{formatReviewPatch(file.patch)}</pre> : <p className="muted">No text patch is available for this file.</p>}
          </details>)}</div>
          <h4>Reviews and discussion ({prDetail.reviews.length + prDetail.comments.length})</h4>
          <div className="repo-hub-review-history">
            {prDetail.reviews.map((review, i) => <article key={'review-' + (review.id || i)}><strong>{review.author || 'Reviewer'} · {review.state || 'review'}</strong><p>{review.body || 'No comment.'}</p></article>)}
            {prDetail.comments.map((comment, i) => <article key={'comment-' + (comment.id || i)}><strong>{comment.author || 'Commenter'} · {fmtDate(comment.created_at)}</strong><p>{comment.path ? comment.path + (comment.line ? ':' + comment.line : '') + ' · ' : ''}{comment.body || ''}</p></article>)}
          </div>
          <div className="repo-hub-review-compose">
            {forge === 'github' && prDetail.files.some(file => file.filename && file.patch) && <div className="repo-hub-inline-review">
              <h4>Inline review comments</h4>
              <p className="muted">Queue up to 30 comments on changed-file diff lines. The patch preview shows old and new file line numbers; choose LEFT or RIGHT to match the selected column. Rama and the forge both validate the selected line and side against the current diff.</p>
              <div className="repo-hub-inline">
                <label>Changed file<select className="input" value={inlinePath} onChange={e => {
                  const path = e.target.value
                  const nextFile = prDetail.files.find(file => file.filename === path)
                  const firstPosition = getReviewLinePositions(nextFile?.patch)[0]
                  setInlinePath(path)
                  setInlineLine(String(firstPosition?.line ?? 1))
                  setInlineSide(firstPosition?.side ?? 'RIGHT')
                }}>
                  {prDetail.files.filter(file => file.filename && file.patch).map(file => <option key={file.filename || 'changed-file'} value={file.filename || ''}>{file.filename}</option>)}
                </select></label>
                <label>Diff position<select className="input mono" value={inlineSide + ':' + inlineLine} onChange={e => {
                  const [side, line] = e.target.value.split(':')
                  setInlineSide(side === 'LEFT' ? 'LEFT' : 'RIGHT')
                  setInlineLine(line)
                }}>
                  {reviewLinePositions.map(position => <option key={position.side + ':' + position.line} value={position.side + ':' + position.line}>
                    {position.side === 'LEFT' ? 'Old file' : 'New file'} · line {position.line} · {position.side}
                  </option>)}
                </select></label>
              </div>
              <label>Inline comment<textarea className="input" rows={2} maxLength={5000} value={inlineBody} onChange={e => setInlineBody(e.target.value)} placeholder="Describe the issue at this diff line." /></label>
              <button className="btn" disabled={!inlinePath || !selectedReviewPositionIsValid || !inlineBody.trim() || inlineBody.trim().length > 5000 || inlineComments.length >= 30 || !!busy} onClick={queueInlineComment}>Add inline comment</button>
              {inlineComments.length > 0 && <div className="repo-hub-inline-review-queue">
                <strong>Queued comments ({inlineComments.length}/30)</strong>
                {inlineComments.map((comment, index) => <article key={index}>
                  <span className="mono">{comment.path}:{comment.line} · {comment.side}</span>
                  <p>{comment.body}</p>
                  <button className="btn" disabled={!!busy} onClick={() => setInlineComments(current => current.filter((_, i) => i !== index))}>Remove</button>
                </article>)}
              </div>}
            </div>}
            <label>Review action<select className="input" value={reviewEvent} onChange={e => setReviewEvent(e.target.value as 'COMMENT' | 'APPROVE' | 'REQUEST_CHANGES')}>
              <option value="COMMENT">Comment</option><option value="APPROVE">Approve</option><option value="REQUEST_CHANGES" disabled={forge === 'gitlab' || forge === 'bitbucket'}>Request changes</option>
            </select></label>
            <label>Review message<textarea className="input" rows={3} value={reviewBody} onChange={e => setReviewBody(e.target.value)} placeholder="Required for comments and change requests. Summarize your review and any requested changes." /></label>
            <button className="btn primary" disabled={(reviewEvent !== 'APPROVE' && !reviewBody.trim()) || !!busy} onClick={() => void submitReview()}>{busy === 'pr-review' ? 'Submitting…' : 'Submit review'}</button>
          </div>
        </div>}
        {selectedRunId && <div className="repo-hub-run-jobs">
          <h3>Workflow run {selectedRunId} · Jobs</h3>
          {runJobsTruncated && <p className="notice">Rama is showing the first 1,000 jobs or steps returned by this forge. Use the forge UI to inspect the remainder.</p>}
          {runJobs.length === 0 ? <p className="muted">No jobs were returned for this run.</p> : <ul>{runJobs.map(job => <li key={job.id}>
            <strong>{job.name}</strong><span>{job.stage ? job.stage + ' · ' : ''}{job.status}{job.conclusion && job.conclusion !== job.status ? ' · ' + job.conclusion : ''}{job.allow_failure ? ' · allowed to fail' : ''}</span>
            {job.failure_reason && <p>{job.failure_reason}</p>}
            {job.html_url && <a href={job.html_url} target="_blank" rel="noreferrer noopener">Open job on forge</a>}
            <ul>{(job.steps || []).map((step, i) => <li key={i}>{step.name} · {step.status}{step.conclusion ? ' · ' + step.conclusion : ''}</li>)}</ul>
          </li>)}</ul>}
        </div>}
        {forge === 'github' && workflows.length > 0 && <div className="repo-hub-dispatch">
          <h3>Manual workflow dispatch</h3>
          <div className="repo-hub-inline">
            <label>Workflow<select className="input" value={workflowId} onChange={e => setWorkflowId(e.target.value)}>
              {workflows.map(w => <option key={String(w.id)} value={String(w.id)}>{w.name} · {w.path || w.id}</option>)}
            </select></label>
            <label>Ref (branch or tag)<input className="input" value={dispatchRef} onChange={e => setDispatchRef(e.target.value)} /></label>
          </div>
          <label>Inputs (JSON object)<textarea className="input mono" rows={2} value={dispatchInputs} onChange={e => setDispatchInputs(e.target.value)} /></label>
          <button className="btn primary" disabled={!dispatchRef.trim() || !!busy} onClick={() => void dispatchWorkflow()}>{busy === 'dispatch' ? 'Dispatching…' : 'Dispatch workflow'}</button>
        </div>}
      </div>}
    </section>

    <section className="repo-hub-section">
      <div className="repo-hub-section-head"><div><h2>AI Repository Copilot</h2><p>Builds an evidence-backed context pack from a registered local repository and opens it in Rama chat for model reasoning.</p></div></div>
      <div className="repo-hub-inline">
        <label>Registered repository<select className="input" value={localRepoId} onChange={e => {
          setLocalRepoId(e.target.value); setGit(null); setQuality(null); setWorktrees([]); setWorktreeBaseCommit('')
          setBisectPlan(null); setBisectCandidates([]); setBisectProgress(null); setBisectHistory([]); setGoodCommit(''); setBadCommit(''); setMergeResult(null); setMergeOutput(''); setMergeTargetWorktree(''); setMergeTargetPath(''); setMergeTargetSha(null)
        }}>
          <option value="">Select a registered repository</option>
          {localRepos.map(r => <option value={r.id} key={r.id}>{r.name} · {r.path}</option>)}
        </select></label>
        <button className="btn" disabled={!localRepo || !!busy} onClick={() => void loadLocalIntelligence()}>{busy === 'local-intel' ? 'Scanning…' : 'Scan repository'}</button>
      </div>
      <label>Copilot task<textarea className="input" rows={3} value={copilotTask} onChange={e => setCopilotTask(e.target.value)} /></label>
      <button className="btn primary" disabled={!localRepo || !copilotTask.trim() || !!busy} onClick={() => void openCopilot()}>{busy === 'copilot' ? 'Preparing context…' : 'Open task in Rama Copilot'}</button>
      {git && <div className="repo-hub-state">
        <h3>{localRepo?.name} · {git.branch || 'detached HEAD'} {git.dirty ? '· uncommitted changes' : '· clean working tree'}</h3>
        <p className="muted">HEAD {git.head_commit || '—'}</p>
        <pre>{git.status || 'No working-tree status.'}</pre>
        {git.diff_stat && <pre>{git.diff_stat}</pre>}
        <h4>Recent commits</h4><ul>{(git.recent_commits || []).map((x, i) => <li key={i}><code>{x[1] || x[0]}</code> {x[3] || ''}</li>)}</ul>
      </div>}
      {quality && <div className="repo-hub-quality"><h3>Security and quality intelligence · {quality.score}/100</h3><p>High {quality.counts.high || 0} · Medium {quality.counts.medium || 0} · Low {quality.counts.low || 0}</p>
        {quality.findings.length === 0 ? <p>No metadata-level quality signals were found.</p> : <ul>{quality.findings.map((f, i) => <li key={i}><span className={'badge ' + (f.severity === 'high' ? 'error' : '')}>{f.severity}</span> <strong>{f.category}</strong> {f.path && <code>{f.path}</code>} — {f.message}</li>)}</ul>}
      </div>}
    </section>

    <section className="repo-hub-section">
      <div className="repo-hub-section-head"><div><h2>Worktree Task Orchestrator</h2><p>Spawn and retire isolated detached Git worktrees. The registered working tree is not changed.</p></div></div>
      <div className="repo-hub-inline">
        <label>Task/worktree ID<input className="input mono" value={worktreeTaskId} onChange={e => setWorktreeTaskId(e.target.value)} maxLength={32} placeholder="task-frontend-fix" /></label>
        <label>Base commit<input className="input mono" value={worktreeBaseCommit} onChange={e => setWorktreeBaseCommit(e.target.value)} maxLength={40} placeholder={git?.head_commit || 'Load repository HEAD first'} /></label>
        <button className="btn primary" disabled={!localRepo || !git?.head_commit || !worktreeTaskId.trim() || !!busy} onClick={() => void createWorktree()}>{busy === 'worktree' ? 'Creating…' : 'Create isolated task worktree'}</button>
        <button className="btn" disabled={!localRepo || !!busy} onClick={() => void loadLocalIntelligence()}>Refresh worktrees</button>
      </div>
      {worktrees.length === 0 ? <p className="muted">No managed task worktrees are listed.</p> : <ul className="repo-hub-worktrees">{worktrees.map(w => <li key={w.id}><span><strong>{w.id}</strong><small>{w.path}</small><small className={w.dirty ? 'repo-hub-worktree-dirty' : 'repo-hub-worktree-clean'}>{w.dirty ? 'Unsaved changes · ' + w.change_count + ' file entries' : 'Clean worktree'}</small></span><button className="btn danger-outline" disabled={!!busy} onClick={() => void removeWorktree(w.id)}>Remove</button></li>)}</ul>}
    </section>

    <section className="repo-hub-section">
      <div className="repo-hub-section-head"><div><h2>Git Bisect and Regression Investigation</h2><p>Prepare an ancestry-aware bisection plan from a known-good and regressed revision. Execution is deliberately isolated/manual.</p></div></div>
      <div className="repo-hub-inline">
        <label>Known-good commit<input className="input mono" value={goodCommit} onChange={e => setGoodCommit(e.target.value)} placeholder="40-character commit SHA" /></label>
        <label>Regressed commit<input className="input mono" value={badCommit} onChange={e => setBadCommit(e.target.value)} placeholder="40-character commit SHA" /></label>
        <button className="btn" disabled={!localRepo || !goodCommit.trim() || !badCommit.trim() || !!busy} onClick={() => void planBisect()}>{busy === 'bisect' ? 'Planning…' : 'Prepare bisect plan'}</button>
      </div>
       {bisectPlan && <div className="repo-hub-state">
         <p><strong>{Number(bisectPlan.candidate_count || 0)}</strong> first-parent commits in the known-good to regressed range. Test each midpoint in a disposable task worktree. This narrows the first bad integration boundary; it may not identify the original change on a merged side branch.</p>
         {bisectPlan.guided_bisect_supported === false && <p className="notice">This range is too large or has no guided candidates. Narrow the commit range or use the manual Git bisect commands below; no midpoint result will be inferred from a truncated list.</p>}
         {currentBisectCandidate && <div className="repo-hub-bisect-current">
           <h3>Test this midpoint</h3>
           <code>{currentBisectCandidate[0]}</code>
           <p>{currentBisectCandidate[2] || 'Commit under investigation'}</p>
           <div className="repo-hub-actions">
             <button className="btn" disabled={!!busy} onClick={() => markBisectCandidate('good')}>Mark good</button>
             <button className="btn danger-outline" disabled={!!busy} onClick={() => markBisectCandidate('bad')}>Mark bad</button>
             <button className="btn" onClick={() => setWorktreeBaseCommit(currentBisectCandidate[0])}>Use as task worktree base</button>
           </div>
         </div>}
         {firstBadCandidate && <p className="repo-hub-bisect-result"><strong>First bad first-parent integration boundary:</strong> <code>{firstBadCandidate[0]}</code> — {firstBadCandidate[2] || 'No commit subject available.'}</p>}
         {bisectHistory.length > 0 && <ol>{bisectHistory.map((step, index) => <li key={index}><code>{bisectCandidates[step.index]?.[1] || bisectCandidates[step.index]?.[0]}</code> marked {step.decision}</li>)}</ol>}
         <details><summary>Full ancestry-validated commit range and manual commands</summary><pre className="repo-hub-result">{JSON.stringify(bisectPlan, null, 2)}</pre></details>
       </div>}
    </section>

    <section className="repo-hub-section">
      <div className="repo-hub-section-head"><div><h2>Three-Way Merge Workbench</h2><p>Preview, manually resolve conflict markers, then save the reviewed output to a selected isolated task worktree. No commit is created and the registered repository is never written.</p></div></div>
      <div className="repo-hub-inline">
        <label>Task worktree<select className="input" value={mergeTargetWorktree} onChange={e => { setMergeTargetWorktree(e.target.value); setMergeTargetSha(null); setMergeResult(null); setMergeOutput('') }}>
          <option value="">Select an isolated task worktree</option>
          {worktrees.map(item => <option value={item.id} key={item.id}>{item.id}{item.dirty ? ' · dirty' : ' · clean'}</option>)}
        </select></label>
        <label>Target file path<input className="input mono" value={mergeTargetPath} onChange={e => { setMergeTargetPath(e.target.value); setMergeTargetSha(null); setMergeResult(null); setMergeOutput('') }} placeholder="src/example.py" /></label>
        <button className="btn" disabled={!localRepo || !mergeTargetWorktree || !isValidWorktreeFilePath(mergeTargetPath) || !!busy} onClick={() => void loadMergeTarget()}>{busy === 'merge-file-load' ? 'Loading…' : 'Load target as Ours'}</button>
      </div>
      {worktrees.length === 0 && <p className="muted">Create an isolated task worktree above before saving a merge result.</p>}
      <div className="repo-hub-merge-grid">
        <label>Base version<textarea className="input mono" rows={8} value={baseText} onChange={e => setBaseText(e.target.value)} /></label>
        <label>Ours<textarea className="input mono" rows={8} value={oursText} onChange={e => setOursText(e.target.value)} /></label>
        <label>Theirs<textarea className="input mono" rows={8} value={theirsText} onChange={e => setTheirsText(e.target.value)} /></label>
      </div>
      <button className="btn primary" disabled={!baseText || !oursText || !theirsText || !!busy} onClick={() => void previewMerge()}>{busy === 'merge' ? 'Merging…' : 'Preview three-way merge'}</button>
      {mergeResult && <div className="repo-hub-state">
        <h3>{mergeResult.clean ? 'Clean merge' : 'Conflicts need resolution'}</h3>
        <p className="muted">{String(mergeResult.message || '')} Edit the output below and remove all conflict markers before saving.</p>
        <label>Reviewed / resolved output<textarea className="input mono" rows={12} value={mergeOutput} onChange={e => setMergeOutput(e.target.value)} /></label>
        {mergeOutputHasConflictMarkers && <p className="notice error">Conflict markers remain. Resolve them before saving.</p>}
        <button className="btn primary" disabled={!localRepo || !mergeTargetWorktree || !isValidWorktreeFilePath(mergeTargetPath) || mergeOutputHasConflictMarkers || !!busy} onClick={() => void saveMergeOutput()}>{busy === 'merge-save' ? 'Saving…' : 'Save reviewed result to task worktree'}</button>
      </div>}
    </section>

<section className="repo-hub-section">
      <div className="repo-hub-section-head"><div><h2>Release Management and Updates</h2><p>Check published Rama releases, platform assets and checksum-manifest availability. Packages are not installed without a verified, explicit user action.</p></div>
        <label>Release channel<select className="input" value={releaseChannel} onChange={e => {
          const channel = e.target.value === 'beta' ? 'beta' : 'stable'
          setReleaseChannel(channel)
          void run('release', () => loadRelease(channel), channel === 'beta' ? 'Beta release information refreshed.' : 'Stable release information refreshed.')
        }}>
          <option value="stable">Stable</option><option value="beta">Beta / prerelease</option>
        </select></label>
        <button className="btn" disabled={!!busy} onClick={() => void run('release', () => loadRelease(releaseChannel), 'Release information refreshed.')}>{busy === 'release' ? 'Checking…' : 'Check for updates'}</button>
      </div>
      {release?.available ? <div className="repo-hub-release">
        <h3>{release.name || release.tag}</h3><p>{release.tag} · Published {fmtDate(release.published_at)}</p>
        <p><span className={'badge ' + (release.integrity === 'checksum-manifest-published' ? 'ok' : 'error')}>{release.integrity}</span></p>
        {release.body && <pre>{release.body}</pre>}
        <div className="repo-hub-assets">{(release.assets || []).map(a => <a key={a.name} href={a.download_url} target="_blank" rel="noreferrer noopener">{a.name} · {Math.max(1, Math.round((a.size || 0) / 1024))} KB</a>)}</div>
        {release.html_url && <a href={release.html_url} target="_blank" rel="noreferrer noopener">Open release notes</a>}
      </div> : <p className="muted">{release?.message || (release ? 'No stable release is available.' : 'Checking published releases…')}</p>}
    </section>
  </div>
}

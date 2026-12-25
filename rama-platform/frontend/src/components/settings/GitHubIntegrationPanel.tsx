import { useCallback, useEffect, useState } from 'react'
import { rama } from '../../lib/api/ramaAdapter'
import { getGitHubRepositoryAccess, type GitHubRepositoryPermissions } from './githubRepositoryAccess'

type GitHubAccount = {
  login?: string
  github_user_id?: string
  avatar_url?: string
  html_url?: string
  scopes?: string[]
  expires_at?: number | null
  refresh_expires_at?: number | null
  updated_at?: number
}

type GitHubStatus = {
  configured: boolean
  connected: boolean
  account: GitHubAccount | null
  requested_scopes: string[]
  remote_revoke_url: string
}

type DeviceFlow = {
  attempt_id: string
  user_code: string
  verification_uri: string
  expires_in: number
  interval: number
  scope: string[]
}

type DevicePoll = {
  status: 'pending' | 'connected'
  poll_after?: number
  account?: GitHubAccount
}

type GitHubRepository = {
  id: number
  name: string
  full_name: string
  private: boolean
  description?: string | null
  html_url: string
  default_branch?: string
  updated_at?: string
  permissions?: GitHubRepositoryPermissions | null
}

type RepositoryResponse = {
  repositories: GitHubRepository[]
  count: number
  has_more: boolean
  page: number
}

const dateLabel = (value?: number | null) => {
  if (!value) return 'Does not expire'
  const date = new Date(value * 1000)
  return Number.isNaN(date.getTime()) ? 'Unknown' : date.toLocaleString()
}

export default function GitHubIntegrationPanel() {
  const [status, setStatus] = useState<GitHubStatus | null>(null)
  const [attempt, setAttempt] = useState<DeviceFlow | null>(null)
  const [pollAfter, setPollAfter] = useState(5)
  const [repositories, setRepositories] = useState<GitHubRepository[]>([])
  const [hasMore, setHasMore] = useState(false)
  const [repositoryPage, setRepositoryPage] = useState(0)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const refreshStatus = useCallback(async () => {
    const next = await rama<GitHubStatus>('/api/integrations/github/status')
    setStatus(next)
    return next
  }, [])

  useEffect(() => {
    let live = true
    rama<GitHubStatus>('/api/integrations/github/status')
      .then(next => { if (live) setStatus(next) })
      .catch(err => { if (live) setError((err as Error).message) })
    return () => { live = false }
  }, [])

  const loadRepositories = useCallback(async (page = 1, append = false) => {
    setBusy('repositories')
    setError('')
    try {
      const result = await rama<RepositoryResponse>(`/api/integrations/github/repositories?page=${page}`)
      setRepositories(current => append
        ? [...current, ...(result.repositories ?? [])]
        : (result.repositories ?? []))
      setHasMore(Boolean(result.has_more))
      setRepositoryPage(result.page || page)
      setNotice(`Loaded ${result.count} repositories from page ${result.page || page}${result.has_more ? '; more are available.' : '.'}`)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy('')
    }
  }, [])

  const start = async () => {
    setBusy('connect')
    setError('')
    setNotice('')
    setRepositories([])
    setHasMore(false)
    setRepositoryPage(0)
    try {
      const flow = await rama<DeviceFlow>('/api/integrations/github/device/start', { body: {} })
      setAttempt(flow)
      setPollAfter(flow.interval || 5)
      setNotice('Enter the one-time code at GitHub. Rama will complete the connection automatically.')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy('')
    }
  }

  useEffect(() => {
    if (!attempt) return
    const timer = window.setTimeout(() => {
      void rama<DevicePoll>('/api/integrations/github/device/poll', {
        body: { attempt_id: attempt.attempt_id },
      }).then(async result => {
        if (result.status === 'connected') {
          setAttempt(null)
          setNotice('GitHub connected successfully.')
          setError('')
          await refreshStatus()
          await loadRepositories()
          return
        }
        setPollAfter(Math.max(5, Number(result.poll_after) || attempt.interval || 5))
      }).catch(err => {
        setAttempt(null)
        setError((err as Error).message)
        void refreshStatus().catch(() => undefined)
      })
    }, Math.max(1, pollAfter) * 1000)
    return () => window.clearTimeout(timer)
  }, [attempt, pollAfter, refreshStatus, loadRepositories])

  const cancel = async () => {
    if (!attempt) return
    setBusy('cancel')
    try {
      await rama('/api/integrations/github/device/cancel', { body: { attempt_id: attempt.attempt_id } })
      setAttempt(null)
      setNotice('GitHub connection request cancelled.')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy('')
    }
  }

  const disconnect = async () => {
    if (!window.confirm('Disconnect GitHub from this Rama account? This removes the stored credentials from Rama. You can also revoke the OAuth grant on GitHub.')) return
    setBusy('disconnect')
    setError('')
    try {
      await rama('/api/integrations/github/connection', { method: 'DELETE' })
      setRepositories([])
      setHasMore(false)
      setRepositoryPage(0)
      await refreshStatus()
      setNotice('GitHub disconnected from Rama. Use GitHub settings to revoke the OAuth grant itself.')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy('')
    }
  }

  const account = status?.account
  const granted = new Set(account?.scopes ?? [])
  const missing = ['repo', 'workflow'].filter(scope => !granted.has(scope))

  return (
    <div className="settings-account-stack github-integration">
      {error && <p className="settings-inline-error" role="alert">{error}</p>}
      {notice && <p className="settings-inline-notice" role="status">{notice}</p>}

      {!status ? (
        <p className="row-desc">Checking GitHub connection…</p>
      ) : !status.configured ? (
        <div className="settings-section-tools">
          <span>
            GitHub OAuth is not configured on this Rama server. Set <code>RAMA_GITHUB_CLIENT_ID</code> to your OAuth App Client ID and restart the backend.
          </span>
        </div>
      ) : status.connected && account ? (
        <>
          <div className="settings-section-tools">
            <span className="github-account-identity">
              {account.avatar_url && <img src={account.avatar_url} alt="" width={32} height={32} />}
              <span><strong>Connected as @{account.login}</strong><small>Access token expiry: {dateLabel(account.expires_at)}</small></span>
            </span>
            <button className="btn danger-outline" type="button" onClick={() => void disconnect()} disabled={!!busy}>
              {busy === 'disconnect' ? 'Disconnecting…' : 'Disconnect'}
            </button>
          </div>
          {missing.length > 0 && (
            <p className="settings-inline-error" role="status">
              This authorization is missing {missing.join(' and ')} scope. Reconnect GitHub to grant full repository and Actions workflow access.
            </p>
          )}
          <div className="settings-section-tools">
            <span>Repositories available to this GitHub account. Write actions are still controlled by the repository permissions GitHub grants.</span>
            <button className="btn" type="button" onClick={() => void loadRepositories()} disabled={!!busy}>
              {busy === 'repositories' ? 'Loading…' : 'Load repositories'}
            </button>
          </div>
          {repositories.length > 0 && (
            <>
              <div className="github-repository-list">
                {repositories.map(repo => {
                  const access = getGitHubRepositoryAccess(repo.permissions)
                  return (
                    <a className="github-repository-row" key={repo.id} href={repo.html_url} target="_blank" rel="noreferrer noopener">
                      <span>
                        <strong>{repo.full_name}</strong>
                        <small>{repo.description || (repo.private ? 'Private repository' : 'Public repository')}</small>
                      </span>
                      <span className="github-repository-meta">
                        <small className="github-repository-branch">{repo.default_branch || 'No default branch'}</small>
                        <small
                          className={`github-repository-access github-repository-access--${access.level}`}
                          title={access.description}
                          aria-label={`GitHub access: ${access.label}`}
                        >
                          {access.label}
                        </small>
                      </span>
                    </a>
                  )
                })}
              </div>
              {hasMore && (
                <div className="github-repository-more">
                  <span className="row-desc">Showing {repositories.length} repositories. Load the next page to continue.</span>
                  <button
                    className="btn"
                    type="button"
                    onClick={() => void loadRepositories(repositoryPage + 1, true)}
                    disabled={!!busy}
                  >
                    {busy === 'repositories' ? 'Loading…' : 'Load next 100 repositories'}
                  </button>
                </div>
              )}
            </>
          )}
          <p className="row-desc">Granted scopes: {(account.scopes ?? []).join(', ') || 'not reported'}. Refresh-token expiry: {dateLabel(account.refresh_expires_at)}.</p>
        </>
      ) : (
        <div className="settings-section-tools">
          <span>Connect your GitHub account to let Rama read and write repositories that your account can access.</span>
          <button className="btn primary" type="button" onClick={() => void start()} disabled={!!busy || !!attempt}>
            {busy === 'connect' ? 'Starting…' : 'Connect GitHub'}
          </button>
        </div>
      )}

      {attempt && (
        <div className="github-device-card" aria-live="polite">
          <strong>Complete GitHub authorization</strong>
          <p>Open GitHub in a new tab and enter this one-time code:</p>
          <code className="github-device-code">{attempt.user_code}</code>
          <div className="settings-dialog-actions">
            <a className="btn primary" href={attempt.verification_uri} target="_blank" rel="noreferrer noopener">Open GitHub device page</a>
            <button className="btn" type="button" onClick={() => void navigator.clipboard?.writeText(attempt.user_code)}>Copy code</button>
            <button className="btn" type="button" onClick={() => void cancel()} disabled={busy === 'cancel'}>
              {busy === 'cancel' ? 'Cancelling…' : 'Cancel'}
            </button>
          </div>
          <p className="row-desc">This code expires in about {Math.ceil(attempt.expires_in / 60)} minutes. Rama checks for approval every {pollAfter} seconds.</p>
        </div>
      )}

      <div className="github-scope-notice">
        <strong>Requested GitHub permissions</strong>
        <p><code>repo</code> grants broad read/write access to public and private repositories, including some repository-linked organization resources. <code>workflow</code> allows adding or updating GitHub Actions workflow files. <code>read:org</code> is read-only organization membership access. <code>offline_access</code> requests expiring tokens with refresh-token rotation.</p>
        <p>Rama does not request <code>delete_repo</code> or <code>admin:org</code>. For narrower repository-by-repository permissions, a GitHub App is preferable to an OAuth App.</p>
      </div>
      {status?.connected && (
        <p className="row-desc">To revoke the app's OAuth grant on GitHub as well, visit <a href={status.remote_revoke_url} target="_blank" rel="noreferrer noopener">GitHub Applications settings</a>.</p>
      )}
    </div>
  )
}

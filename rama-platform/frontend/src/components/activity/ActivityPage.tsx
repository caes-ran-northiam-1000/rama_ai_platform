import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../../lib/api/client'
import { useAppActions, useAppState } from '../../lib/store/AppStore'

type ActivityKind = 'domain_event' | 'job' | 'token_usage'
type ActivityRow = {
  id: string
  ts: string
  kind: ActivityKind
  type: string
  subject: string
  status: string
  meta: Record<string, unknown>
}
type Filter = 'all' | ActivityKind

function normalizeActivity(value: unknown): ActivityRow[] {
  if (!value || typeof value !== 'object') return []
  const items = (value as Record<string, unknown>).items
  if (!Array.isArray(items)) return []
  return items.flatMap((item, index) => {
    if (!item || typeof item !== 'object') return []
    const raw = item as Record<string, unknown>
    const kind = raw.kind
    if (kind !== 'domain_event' && kind !== 'job' && kind !== 'token_usage') return []
    const meta = raw.meta && typeof raw.meta === 'object' && !Array.isArray(raw.meta)
      ? raw.meta as Record<string, unknown> : {}
    return [{
      id: String(raw.id ?? `${kind}-${index}`),
      ts: typeof raw.ts === 'string' ? raw.ts : '',
      kind,
      type: String(raw.type ?? kind),
      subject: String(raw.subject ?? ''),
      status: String(raw.status ?? 'unknown'),
      meta,
    }]
  })
}

function titleFor(row: ActivityRow): string {
  if (row.kind === 'token_usage') return 'Model request recorded'
  if (row.kind === 'job') return row.type.replaceAll('_', ' ')
  return row.type.replace(/^v5\./, '').replaceAll('.', ' ').replaceAll('_', ' ')
}

function destinationFor(row: ActivityRow): 'missions' | 'research' | 'sources' | 'compute' | 'models' {
  const text = `${row.type} ${row.subject}`.toLowerCase()
  if (text.includes('intake') || text.includes('source') || text.includes('document')) return 'sources'
  if (text.includes('compute') || text.includes('dataset')) return 'compute'
  if (text.includes('research')) return 'research'
  if (row.kind === 'token_usage') return 'models'
  return 'missions'
}

function timeLabel(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Time unavailable' : date.toLocaleString()
}

export default function ActivityPage() {
  const actions = useAppActions()
  const { isAdmin } = useAppState(state => ({ isAdmin: Boolean(state.user?.is_admin) }))
  const [rows, setRows] = useState<ActivityRow[]>([])
  const [filter, setFilter] = useState<Filter>('all')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    setError('')
    try {
      const response = await api.intake.activity({ limit: 250 })
      setRows(normalizeActivity(response))
    } catch (cause) {
      setError(cause instanceof Error
        ? cause.message
        : 'Activity is unavailable. Check that the activity feature is enabled and try again.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void Promise.resolve().then(refresh)
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh()
    }, 20_000)
    return () => window.clearInterval(timer)
  }, [refresh])

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return rows.filter(row => (filter === 'all' || row.kind === filter)
      && (!needle || `${titleFor(row)} ${row.type} ${row.subject} ${row.status}`.toLowerCase().includes(needle)))
  }, [rows, filter, query])

  const cancel = async (row: ActivityRow) => {
    setBusyId(row.id)
    setError('')
    try {
      await api.intake.cancelTask(row.id)
      await refresh()
    } catch (cause) {
      setError(cause instanceof Error
        ? cause.message
        : 'This job could not be cancelled. It may have already finished.')
    } finally {
      setBusyId(null)
    }
  }

  const retry = async (row: ActivityRow) => {
    setBusyId(row.id)
    setError('')
    try {
      await api.intake.retryTask(row.id)
      await refresh()
    } catch (cause) {
      setError(cause instanceof Error
        ? cause.message
        : 'This job could not be retried. It may no longer be eligible.')
    } finally {
      setBusyId(null)
    }
  }

  return <div className="page activity-center">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Workspace operations</span>
        <h1 className="page-title">Activity &amp; jobs</h1>
        <p className="page-sub">Track processing jobs, domain events, and model requests across Rama.</p>
      </div>
      <button className="btn" type="button" onClick={() => void refresh()} disabled={loading}>
        {loading ? 'Refreshing…' : 'Refresh'}
      </button>
    </header>

    {error && <div className="notice error" role="alert">{error}</div>}
    <section className="activity-toolbar" aria-label="Activity filters">
      <div className="panel-tabs" role="tablist" aria-label="Filter activity">
        {([
          ['all', 'All'],
          ['job', 'Jobs'],
          ['domain_event', 'Events'],
          ['token_usage', 'Model usage'],
        ] as [Filter, string][]).map(([value, label]) =>
          <button key={value} type="button" role="tab" aria-selected={filter === value}
            className={`panel-tab ${filter === value ? 'active' : ''}`}
            onClick={() => setFilter(value)}>{label}</button>)}
      </div>
      <input className="input" type="search" value={query} onChange={event => setQuery(event.target.value)}
        placeholder="Search activity…" aria-label="Search activity" />
    </section>

    {loading && !rows.length ? <p role="status">Loading workspace activity…</p>
      : visible.length ? <div className="activity-feed">
        {visible.map(row => {
          const canCancel = isAdmin && row.kind === 'job'
            && (row.status === 'queued' || row.status === 'running')
          const canRetry = isAdmin && row.kind === 'job' && row.status === 'failed'
          return <article className="activity-feed-row" key={`${row.kind}:${row.id}`}>
            <span className={`activity-feed-mark ${row.kind}`} aria-hidden />
            <div className="activity-feed-main">
              <div className="activity-feed-title">
                <strong>{titleFor(row)}</strong>
                <span className={`badge ${row.status === 'failed' ? 'error' : row.status === 'succeeded' || row.status === 'recorded' ? 'success' : 'info'}`}>{row.status}</span>
              </div>
              <p>{row.kind === 'job' && row.meta.stage ? `Stage: ${String(row.meta.stage)} · ` : ''}{row.subject || 'Workspace event'}</p>
              <small>{row.type} · {timeLabel(row.ts)}{row.meta.attempts ? ` · ${String(row.meta.attempts)} attempt(s)` : ''}</small>
            </div>
            <div className="activity-feed-actions">
              <button type="button" className="text-button" onClick={() => actions.setView(destinationFor(row))}>Open workspace</button>
              {canCancel && <button type="button" className="text-button danger"
                disabled={busyId === row.id} onClick={() => void cancel(row)}>
                {busyId === row.id ? 'Stopping…' : 'Cancel job'}
              </button>}
              {canRetry && <button type="button" className="text-button"
                disabled={busyId === row.id} onClick={() => void retry(row)}>
                {busyId === row.id ? 'Retrying…' : 'Retry job'}
              </button>}
            </div>
          </article>
        })}
      </div> : <div className="empty-panel">
        <span className="empty-icon">◷</span>
        <strong>{error ? 'Activity could not be loaded.' : query || filter !== 'all' ? 'No matching activity.' : 'No activity yet.'}</strong>
        <p>{error ? 'The rest of your workspace remains available.' : 'New jobs and events will appear here as work runs.'}</p>
        {!error && (query || filter !== 'all') && <button className="btn" type="button" onClick={() => { setQuery(''); setFilter('all') }}>Clear filters</button>}
      </div>}
    <p className="activity-feed-note">The feed refreshes every 20 seconds. Administrators can cancel active jobs or retry failed jobs when the backend permits it. A retry creates a new job while preserving the original failure record.</p>
  </div>
}

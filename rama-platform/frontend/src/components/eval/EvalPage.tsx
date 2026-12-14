import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '../../lib/api/client'
import { adminFetch } from '../../lib/api/admin'
import { intakeSources, library } from '../../lib/intake/intake'
import { copyText } from '../../lib/chat/clipboard'
import { useAppActions } from '../../lib/store/AppStore'
import { dateSeries, parseCases, type EvalDailyMetric } from './evalUtils'
import TextDiff from '../chat/renderers/TextDiff'
import Icon from '../common/Icon'

// Evaluation page — live quality/latency metrics + repeatable retrieval
// and answer benchmarks. All data from /api/eval/* (admin session).

type Metrics = {
  requests?: {
    n?: number; errors?: number; avg_latency?: number | null
    p50_latency?: number | null; p95_latency?: number | null
    grounded_rate?: number | null; contract_rate?: number | null
    grounded_samples?: number; contract_samples?: number
    grounded_passes?: number; grounded_failures?: number
    contract_passes?: number; contract_failures?: number
    tokens?: number | null
    daily?: EvalDailyMetric[]
    by_mode?: { mode: string; requests: number; avg_latency: number | null }[]
    by_model?: { model: string; requests: number; avg_latency: number | null }[]
  }
  feedback?: { total?: number; trusted?: number; excluded?: number;
    unverified?: number; corrections?: number }
  knowledge?: { collections?: number; documents?: number;
    chunks?: number; embedded_chunks?: number }
  model?: Record<string, unknown>
}
type Run = { run_id: string; created_at: number; created_by?: string;
  kind: string; name: string; summary: Record<string, unknown>;
  details?: { cases?: Record<string, unknown>[] } }
type Col = { collection_id: string; name?: string }
type LoadResult<T> = { ok: true; value: T } | { ok: false; error: string }

const errorMessage = (e: unknown, fallback: string) =>
  e instanceof Error ? e.message : fallback

const pct = (v: unknown) => v == null ? '—' : `${Math.round(Number(v) * 100)}%`
const ms = (v: unknown) => v == null ? '—' : Number(v) >= 1000 ? `${(Number(v) / 1000).toFixed(1)} s` : `${Math.round(Number(v))} ms`
const secs = (v: unknown) => v == null ? '—' : `${(Number(v) / 1000).toFixed(1)} s`
const fmtDate = (t: number) => new Date(t * 1000).toLocaleString(undefined,
  { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return <div className="ev-kpi"><span className="ev-kpi-label">{label}</span>
    <span className="ev-kpi-value">{value}</span>{sub && <span className="ev-xs ev-mu">{sub}</span>}</div>
}

function CapabilityReadiness() {
  type CapabilitySummary = {
    id: string; kind: string; provider: string; status: string
    locality: string; data_class_ceiling: string; enabled?: boolean | null
  }
  type ProviderSummary = {
    name: string; source: string; locality: string; health: string
    capabilities: string[]
  }
  const [snapshot, setSnapshot] = useState<{
    capabilities: CapabilitySummary[]
    providers: ProviderSummary[]
    counts: Record<string, number>
  } | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      setSnapshot(await api.models.capabilities())
      setError('')
    } catch (cause) {
      setError(errorMessage(cause, 'Capability catalog is unavailable.'))
    } finally { setLoading(false) }
  }, [])
  // Start the catalog read on mount; state updates happen after the request settles.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => { void refresh() }, [refresh])
  const byId = new Map((snapshot?.capabilities ?? []).map(capability =>
    [capability.id, capability]))
  return <section className="card ev-stack" aria-label="Multimodal capability readiness">
    <div className="ev-row">
      <div><h2 className="card-title">Multimodal capability readiness</h2>
        <p className="ev-mu ev-sm">Live advertised resources and cached health, not fixture-based quality scores. Provider availability does not prove a modality workflow succeeds.</p></div>
      <button className="btn sm" type="button" onClick={() => void refresh()} disabled={loading}>
        {loading ? 'Refreshing…' : 'Refresh'}
      </button>
    </div>
    {error && <p role="alert" className="form-error">{error}</p>}
    {loading && !snapshot ? <p role="status">Loading capability catalog…</p>
      : snapshot ? <>
        <div className="ev-row">
          <span>{snapshot.counts.available ?? 0} available</span>
          <span>{snapshot.counts.unavailable ?? 0} unavailable</span>
          <span>{snapshot.counts.declared_only ?? 0} declared, unverified</span>
        </div>
        <div className="ev-table-wrap"><table className="ev-table">
          <thead><tr><th>Resource</th><th>Capability</th><th>State</th><th>Provider health</th><th>Locality</th></tr></thead>
          <tbody>{snapshot.providers.flatMap(provider =>
            provider.capabilities.length ? provider.capabilities.map(id => {
              const capability = byId.get(id)
              return <tr key={`${provider.name}:${id}`}>
                <td>{provider.name}</td><td>{capability?.kind ?? id}</td>
                <td>{capability?.status ?? 'unknown'}{capability?.enabled === false ? ' · disabled' : ''}</td>
                <td>{provider.health}</td><td>{provider.locality}</td>
              </tr>
            }) : [<tr key={provider.name}><td>{provider.name}</td><td>—</td>
              <td>No advertised capabilities</td><td>{provider.health}</td><td>{provider.locality}</td></tr>])}
          </tbody>
        </table></div>
        <p className="ev-mu ev-xs">Remote health is the registry’s cached status; this view does not run active probes or claim measured probe latency.</p>
      </> : !error && <p role="status">Capability catalog is unavailable.</p>}
  </section>
}

export default function EvalPage() {
  const a = useAppActions()
  const [days, setDays] = useState(7)
  const [m, setM] = useState<Metrics | null>(null)
  const [metricsDays, setMetricsDays] = useState<number | null>(null)
  const [runs, setRuns] = useState<Run[] | null>(null)
  const [metricsLoading, setMetricsLoading] = useState(true)
  const [runsLoading, setRunsLoading] = useState(true)
  const [metricsErr, setMetricsErr] = useState('')
  const [runsErr, setRunsErr] = useState('')
  const [cols, setCols] = useState<Col[]>([])
  const [colCounts, setColCounts] = useState<Record<string, number>>({})
  const [colsLoading, setColsLoading] = useState(true)
  const [colsErr, setColsErr] = useState('')
  const [countsErr, setCountsErr] = useState('')
  const [detail, setDetail] = useState<Run | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const restoreFocus = useRef<HTMLElement | null>(null)

  const readMetrics = useCallback(async (period: number): Promise<LoadResult<Metrics>> => {
    try { return { ok: true, value: await api.eval.metrics(period) as Metrics } }
    catch (e) { return { ok: false, error: errorMessage(e, 'Failed to load evaluation metrics.') } }
  }, [])
  const applyMetrics = useCallback((result: LoadResult<Metrics>, period: number) => {
    if (result.ok) {
      setM(result.value)
      setMetricsDays(period)
      setMetricsErr('')
    } else setMetricsErr(result.error)
    setMetricsLoading(false)
  }, [])
  const loadMetrics = useCallback(() => {
    setMetricsLoading(true)
    setMetricsErr('')
    void readMetrics(days).then(result => applyMetrics(result, days))
  }, [applyMetrics, days, readMetrics])
  useEffect(() => {
    let active = true
    void readMetrics(days).then(result => { if (active) applyMetrics(result, days) })
    return () => { active = false }
  }, [applyMetrics, days, readMetrics])

  const readRuns = useCallback(async (): Promise<LoadResult<Run[]>> => {
    try { return { ok: true, value: await api.eval.runs() as unknown as Run[] } }
    catch (e) { return { ok: false, error: errorMessage(e, 'Failed to load evaluation runs.') } }
  }, [])
  const applyRuns = useCallback((result: LoadResult<Run[]>) => {
    if (result.ok) { setRuns(result.value); setRunsErr('') }
    else setRunsErr(result.error)
    setRunsLoading(false)
  }, [])
  const loadRuns = useCallback(() => {
    setRunsLoading(true)
    setRunsErr('')
    void readRuns().then(applyRuns)
  }, [applyRuns, readRuns])
  useEffect(() => {
    let active = true
    void readRuns().then(result => { if (active) applyRuns(result) })
    return () => { active = false }
  }, [applyRuns, readRuns])

  const readCollections = useCallback(() => Promise.allSettled([
    intakeSources.collections(), library.allDocuments(),
  ]), [])
  const applyCollections = useCallback((results: Awaited<ReturnType<typeof readCollections>>) => {
    const [collectionsResult, documentsResult] = results
    const collections = collectionsResult.status === 'fulfilled' ? collectionsResult.value : null
    const documents = documentsResult.status === 'fulfilled' ? documentsResult.value : null
    if (collections?.ok) {
      setCols(collections.value as unknown as Col[])
      setColsErr('')
    } else {
      const reason = collectionsResult.status === 'rejected' ? collectionsResult.reason : collections?.message
      setColsErr(`Collections unavailable: ${errorMessage(reason, String(reason ?? 'Unknown error'))}`)
    }
    if (documents?.ok) {
      const counts: Record<string, number> = {}
      for (const d of documents.value as unknown as { collection_id?: string }[])
        if (d.collection_id) counts[d.collection_id] = (counts[d.collection_id] ?? 0) + 1
      setColCounts(counts)
      setCountsErr('')
    } else {
      const reason = documentsResult.status === 'rejected' ? documentsResult.reason : documents?.message
      setCountsErr(`Document counts unavailable: ${errorMessage(reason, String(reason ?? 'Unknown error'))}`)
    }
    setColsLoading(false)
  }, [])
  const loadCollections = useCallback(() => {
    setColsLoading(true)
    void readCollections().then(applyCollections)
  }, [applyCollections, readCollections])
  useEffect(() => {
    let active = true
    void readCollections().then(results => { if (active) applyCollections(results) })
    return () => { active = false }
  }, [applyCollections, readCollections])

  const metricsForPeriod = metricsDays === days ? m : null
  const req = metricsForPeriod?.requests ?? {}
  const fb = metricsForPeriod?.feedback ?? {}
  const kn = metricsForPeriod?.knowledge ?? {}
  const daily = useMemo(() => dateSeries(req.daily, days), [req.daily, days])

  const openRun = async (id: string) => {
    restoreFocus.current = document.activeElement instanceof HTMLElement
      ? document.activeElement : null
    setDetail(null)
    setDetailLoading(true)
    try {
      const r = await api.eval.run(id)
      setDetail(r as unknown as Run)
    } catch (e) { a.showToast(e instanceof Error ? e.message : 'Failed to load run.') }
    finally { setDetailLoading(false) }
  }

  return <div className="page ev-page">
    <header className="ev-hd">
      <div><h1 className="ev-h1">Evaluation</h1>
        <p className="ev-mu">Live quality and latency, plus repeatable benchmarks for retrieval and answers.</p></div>
      <select className="ev-in" style={{ width: 'auto' }} value={days} onChange={e => {
        setMetricsLoading(true); setMetricsErr(''); setDays(+e.target.value)
      }} aria-label="Period">
        <option value={1}>Last 24 hours</option><option value={7}>Last 7 days</option>
        <option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
      </select>
    </header>

    {metricsErr && <div className="notice error" role="alert">
      Metrics unavailable: {metricsErr} <button className="btn sm" onClick={() => void loadMetrics()}>Retry metrics</button></div>}

    {metricsLoading && !metricsForPeriod ? <div className="ev-grid4" aria-label="Loading evaluation metrics">
      {['Requests', 'Latency p50 / p95', 'Grounded answers', 'User feedback'].map(x =>
        <div className="ev-kpi ev-skeleton" key={x}><span className="ev-kpi-label">{x}</span><span className="ev-skeleton-bar" /></div>)}
    </div> : !metricsForPeriod ? <div className="empty-inline" role="status">Metrics are unavailable. Use Retry metrics to try again.</div> :
      <div className="ev-grid4">
        <Stat label="Requests" value={req.n == null ? '—' : String(req.n)}
          sub={`${req.errors == null ? '—' : req.errors} errors`} />
        <Stat label="Latency p50 / p95" value={secs(req.p50_latency)} sub={`p95 ${secs(req.p95_latency)}`} />
        <Stat label="Grounded answers" value={pct(req.grounded_rate)} sub={`Contract pass ${pct(req.contract_rate)}`} />
        <Stat label="User feedback" value={fb.total == null ? '—' : String(fb.total)}
          sub={`${fb.corrections == null ? '—' : fb.corrections} corrections · ${fb.trusted == null ? '—' : fb.trusted} trusted`} />
      </div>}

    {metricsForPeriod && <details className="ev-provenance">
      <summary>How to read these metrics</summary>
      <p>Request rates and latency are admin request-metric aggregates for the selected last {days} day{days === 1 ? '' : 's'}; absent values mean no recorded samples, while 0 is a measured zero. Grounding and contract rates use only rows with a recorded value (shown in the corresponding sample counts below). Feedback totals come from the feedback store, and knowledge counts from the active knowledge index.</p>
      <div className="ev-row">
        <span>Grounded: {req.grounded_passes ?? '—'} pass / {req.grounded_failures ?? '—'} fail / {req.grounded_samples ?? '—'} measured</span>
        <span>Contract: {req.contract_passes ?? '—'} pass / {req.contract_failures ?? '—'} fail / {req.contract_samples ?? '—'} measured</span>
        <span>Request records: {req.n ?? '—'}</span>
      </div>
    </details>}

    <div style={{ marginTop: 16 }}><CapabilityReadiness /></div>

    <div className="ev-grid2" style={{ marginTop: 16 }}>
      {!metricsForPeriod ? <div className="card ev-mu" role="status">Request metrics unavailable for this period.</div> : <>
      <div className="card"><h2 className="card-title">Requests per day</h2>
        <div className="ev-chart">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={daily} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="day" tick={{ fontSize: 11, fill: 'var(--text-faint)' }} />
              <YAxis tick={{ fontSize: 11, fill: 'var(--text-faint)' }} allowDecimals={false} />
              <Tooltip />
              <Legend />
              <Bar dataKey="requests" fill="var(--accent)" radius={[4, 4, 0, 0]} name="Requests" />
              <Bar dataKey="errors" fill="var(--danger, #c2413b)" radius={[4, 4, 0, 0]} name="Errors" />
            </BarChart>
          </ResponsiveContainer>
        </div></div>
      <div className="card"><h2 className="card-title">Average latency</h2>
        <div className="ev-chart">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={daily} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="day" tick={{ fontSize: 11, fill: 'var(--text-faint)' }} />
              <YAxis tick={{ fontSize: 11, fill: 'var(--text-faint)' }} tickFormatter={v => `${Math.round(v / 1000)}s`} />
              <Tooltip formatter={(v: unknown) => `${(Number(v) / 1000).toFixed(1)} s`} />
              <Legend />
              <Line type="monotone" dataKey="avg_latency" stroke="var(--accent)" strokeWidth={2} dot={{ r: 3 }} name="Avg latency" connectNulls />
            </LineChart>
          </ResponsiveContainer>
        </div></div></>}
    </div>

    {metricsForPeriod && <div className="ev-grid3" style={{ marginTop: 16 }}>
      <div className="card"><h2 className="card-title">By model</h2>
        {(req.by_model ?? []).map(r => <div key={r.model} className="ev-rowline">
          <span className="ev-mono ev-trunc">{r.model}</span>
          <span className="ev-mu ev-num">{r.requests} · {ms(r.avg_latency)}</span></div>)}
        {!req.by_model?.length && <p className="ev-mu ev-xs">No request metrics in this period.</p>}</div>
      <div className="card"><h2 className="card-title">By mode</h2>
        {(req.by_mode ?? []).map(r => <div key={r.mode} className="ev-rowline">
          <span>{r.mode}</span><span className="ev-mu ev-num">{r.requests} · {ms(r.avg_latency)}</span></div>)}
        {!req.by_mode?.length && <p className="ev-mu ev-xs">No request metrics in this period.</p>}</div>
      <div className="card"><h2 className="card-title">Knowledge</h2>
        {[['Collections', kn.collections], ['Documents', kn.documents],
          ['Passages', kn.chunks], ['With embeddings', kn.embedded_chunks]].map(([k, v]) =>
          <div key={k as string} className="ev-rowline"><span>{k}</span>
            <span className="ev-num">{v == null ? '—' : Number(v).toLocaleString()}</span></div>)}</div>
    </div>}

    <Benchmark cols={cols} colCounts={colCounts} colsLoading={colsLoading} countsErr={countsErr}
      colsErr={colsErr} onRetryCollections={() => void loadCollections()}
      runs={runs ?? []} runsLoading={runsLoading} runsErr={runsErr}
      onRetryRuns={() => void loadRuns()}
      onDone={() => { void loadRuns(); a.showToast('Evaluation run saved.') }} />

    {runsErr && <div className="notice error" role="alert">
      Run history unavailable: {runsErr} <button className="btn sm" onClick={() => void loadRuns()}>Retry runs</button></div>}
    {runsLoading && !runs ? <div className="ev-grid2" aria-label="Loading run history">
      {[0, 1].map(i => <div className="card ev-skeleton" key={i}><span className="ev-skeleton-bar" /></div>)}
    </div> : <div className="ev-grid2" style={{ marginTop: 24 }}>
      <RunTable runs={(runs ?? []).filter(r => r.kind === 'retrieval')} onOpen={openRun} />
      <RunTable runs={(runs ?? []).filter(r => r.kind === 'answers')} onOpen={openRun} empty="No answer runs yet" />
    </div>}

    {runs && <RunCharts runs={runs} />}

    <SystemCard />

    {detailLoading && <div className="dialog-overlay" role="presentation">
      <div className="dialog-card ev-detail" role="status">Loading evaluation details…</div>
    </div>}
    {detail && <RunDetail run={detail} onClose={() => {
      setDetail(null)
      window.setTimeout(() => restoreFocus.current?.focus(), 0)
    }} />}
  </div>
}

/* ---------- system card (admin monitor snapshot) ---------- */

type MonSnap = {
  overview: {
    version: string; uptime_s: number
    model: Record<string, unknown> & { queue?: {
      active?: number; waiting?: number; concurrency?: number
    } }
    active_generations: number; background_tasks: number
    counts: { users: number; active_api_keys: number; knowledge?: Record<string, unknown> }
    metrics: Record<string, unknown>
  }
  sessions: unknown[]; keys: unknown[]; requests: Record<string, unknown>[]
  active: unknown[]; logs: Record<string, unknown>[]
}
const fmtUp = (s: number) => s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m` : `${Math.floor(s / 86400)}d`
const n2 = (v: unknown) => v == null ? '—' : Number(v).toLocaleString()

function SystemCard() {
  const [snap, setSnap] = useState<MonSnap | null>(null)
  const [err, setErr] = useState('')
  const load = useCallback(() => {
    adminFetch<MonSnap>('/admin/monitor/snapshot?limit=10')
      .then(d => { setErr(''); setSnap(d) })
      .catch(e => setErr(e instanceof Error ? e.message : 'Monitor unavailable.'))
  }, [])
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t) }, [load])
  if (err) return <div className="card" style={{ marginTop: 24, padding: 12 }}>
    <h2 className="card-title">System</h2><p className="ev-mu ev-sm">{err}</p></div>
  if (!snap) return <div className="card ev-skeleton" style={{ marginTop: 24, padding: 12 }}>
    <h2 className="card-title">System</h2><span className="ev-skeleton-bar" /></div>
  const ov = snap.overview, m = ov.model ?? {}, met = ov.metrics ?? {}, kn = ov.counts?.knowledge ?? {}
  const row = (k: string, v: ReactNode) => <div className="ev-rowline"><span>{k}</span><span className="ev-num">{v}</span></div>
  return <div className="card" style={{ marginTop: 24, padding: 12 }}>
    <h2 className="card-title">System</h2>
    <div className="ev-grid4" style={{ gap: '4px 16px' }}>
      <div>
        <div className="ev-kpi-label">Backend</div>
        {row('Model', `${String(m.backend ?? '—')}${m.loaded ? ' · loaded' : ''}`)}
        {row('Queue active', n2(m.queue?.active))}
        {row('Queue waiting', n2(m.queue?.waiting))}
        {row('Queue concurrency', n2(m.queue?.concurrency))}
        {row('Uptime', fmtUp(ov.uptime_s))}
        {row('Active / tasks', `${ov.active_generations} · ${ov.background_tasks}`)}
        {m.last_error ? row('Last error', <span className="ev-mu">{String(m.last_error).slice(0, 60)}</span>) : null}
      </div>
      <div>
        <div className="ev-kpi-label">Requests · 24h</div>
        {row('Total', n2(met.n))}{row('Avg latency', met.avg_latency != null ? `${Math.round(Number(met.avg_latency))} ms` : '—')}
        {row('p95 latency', met.p95_latency != null ? `${Math.round(Number(met.p95_latency))} ms` : '—')}
        {row('Errors', n2(met.errors))}{row('Tokens', n2(met.tokens))}
      </div>
      <div>
        <div className="ev-kpi-label">Accounts & keys</div>
        {row('Users', n2(ov.counts?.users))}{row('API keys', n2(ov.counts?.active_api_keys))}
        {row('Sessions', n2(snap.sessions.length))}{row('Live requests', n2(snap.active.length))}
      </div>
      <div>
        <div className="ev-kpi-label">Knowledge</div>
        {row('Documents', n2(kn.documents ?? kn.docs))}{row('Collections', n2(kn.collections))}
        {row('Passages', n2(kn.chunks ?? kn.passages))}
        {row('Recent log entries', n2(snap.logs.length))}
      </div>
    </div>
    <p className="ev-xs ev-mu" style={{ margin: '8px 0 0' }}>Auto-refreshes every 30s · v{ov.version}</p>
  </div>
}

/* ---------- benchmark form ---------- */

function Benchmark({ cols, colCounts, colsLoading, countsErr, colsErr, onRetryCollections,
  runs, runsLoading, runsErr, onRetryRuns, onDone }: {
  cols: Col[]; colCounts: Record<string, number>; colsLoading: boolean
  countsErr: string; colsErr: string; onRetryCollections: () => void
  runs: Run[]; runsLoading: boolean; runsErr: string; onRetryRuns: () => void
  onDone: () => void }) {
  const a = useAppActions()
  const [tab, setTab] = useState<'retrieval' | 'answers'>('retrieval')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [k, setK] = useState(5)
  const [mode, setMode] = useState('standard')
  const [autoCases, setAutoCases] = useState(30)
  const [casesText, setCasesText] = useState('')
  const [maxTokens, setMaxTokens] = useState(384)
  const [busy, setBusy] = useState(false)

  const toggle = (id: string) => setPicked(s => {
    const n = new Set(s)
    if (n.has(id)) n.delete(id)
    else n.add(id)
    return n
  })
  const ids = [...picked]
  const parsed = useMemo(() => parseCases(casesText), [casesText])
  const maxCases = tab === 'answers' ? 100 : 500
  const casesError = parsed.error || (parsed.cases.length > maxCases
    ? `This ${tab} run supports at most ${maxCases} cases.` : '')
  const kError = !Number.isInteger(k) || k < 1 || k > 50
    ? 'k must be a whole number from 1 to 50.' : ''
  const autoCasesError = !Number.isInteger(autoCases) || autoCases < 1 || autoCases > 500
    ? 'Auto cases must be a whole number from 1 to 500.' : ''
  const tokensError = !Number.isInteger(maxTokens) || maxTokens < 16 || maxTokens > 4096
    ? 'Max new tokens must be a whole number from 16 to 4,096.' : ''
  const numericError = tab === 'retrieval'
    ? (kError || autoCasesError) : tokensError
  const invalidCases = Boolean(casesError) || (tab === 'answers' && parsed.cases.length === 0)

  const run = async () => {
    if (!ids.length || colsErr || colsLoading) return
    if (casesError || numericError) return
    if (tab === 'answers' && !parsed.cases.length) return
    setBusy(true)
    try {
      if (tab === 'retrieval') {
        await api.eval.retrieval({ collection_ids: ids, k, mode,
          auto_cases: autoCases, ...(parsed.cases.length ? { cases: parsed.cases } : {}) })
      } else {
        await api.eval.answers({ collection_ids: ids, cases: parsed.cases, max_new_tokens: maxTokens })
      }
      onDone()
    } catch (e) { a.showToast(e instanceof Error ? e.message : 'Evaluation failed.') }
    finally { setBusy(false) }
  }

  return <div className="ev-grid2" style={{ marginTop: 24, alignItems: 'start' }}>
    <div className="card ev-stack">
      <h2 className="card-title"><Icon name="flask" size={16} /> Run a benchmark</h2>
      <div className="ev-tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'retrieval'} className={tab === 'retrieval' ? 'on' : ''} onClick={() => setTab('retrieval')}>Retrieval</button>
        <button role="tab" aria-selected={tab === 'answers'} className={tab === 'answers' ? 'on' : ''} onClick={() => setTab('answers')}>Answers</button>
      </div>
      <p className="ev-sm ev-mu" style={{ margin: 0 }}>
        {tab === 'retrieval'
          ? 'Measures precision@k, recall, MRR and nDCG. Leave cases empty to sample Q&A records from the collections and check each one retrieves itself.'
          : 'Runs each case through the answer pipeline and scores latency, contract pass, citations, grounding and F1 against expected answers.'}</p>
      <fieldset className="ev-field ev-collection-field">
        <legend>Collections</legend>
        <div className="ev-colpick">
          {colsLoading && <span className="ev-xs ev-mu" role="status">Loading collections…</span>}
          {!colsLoading && colsErr && <div className="ev-inline-error" role="alert">
            {colsErr} <button type="button" className="btn sm" onClick={onRetryCollections}>Retry collections</button>
          </div>}
          {!colsLoading && !colsErr && cols.map(c => <label key={c.collection_id} className="ev-check">
            <input type="checkbox" checked={picked.has(c.collection_id)} onChange={() => toggle(c.collection_id)} />
            <span>{c.name ?? c.collection_id}</span>
            <span className="ev-xs ev-faint ev-num">{countsErr ? '—' : colCounts[c.collection_id] ?? 0} documents</span>
          </label>)}
          {!colsLoading && !colsErr && !cols.length &&
            <span className="ev-xs ev-mu" role="status">No collections are available for evaluation.</span>}
          {!colsLoading && !colsErr && countsErr &&
            <span className="ev-xs ev-mu" role="status">{countsErr}; collections remain selectable.</span>}
        </div></fieldset>
      {tab === 'retrieval' ? <div className="ev-grid3">
        <label className="ev-field"><span>k</span><input className="ev-in" type="number" min={1} max={50} value={k} aria-invalid={Boolean(kError)} onChange={e => setK(e.target.value === '' ? 0 : Number(e.target.value))} />
          {kError && <small className="ev-inline-error">{kError}</small>}</label>
        <label className="ev-field"><span>Mode</span>
          <select className="ev-in" value={mode} onChange={e => setMode(e.target.value)}>
            <option value="fast">Fast</option><option value="standard">Standard</option><option value="deep">Deep</option></select></label>
        <label className="ev-field"><span>Auto cases</span><input className="ev-in" type="number" min={1} max={500} value={autoCases} aria-invalid={Boolean(autoCasesError)} onChange={e => setAutoCases(e.target.value === '' ? 0 : Number(e.target.value))} />
          {autoCasesError && <small className="ev-inline-error">{autoCasesError}</small>}</label>
      </div> : <label className="ev-field"><span>Max new tokens</span>
        <input className="ev-in" type="number" min={16} max={4096} value={maxTokens} aria-invalid={Boolean(tokensError)} onChange={e => setMaxTokens(e.target.value === '' ? 0 : Number(e.target.value))} />
        {tokensError && <small className="ev-inline-error">{tokensError}</small>}</label>}
      <label className="ev-field"><span>Cases {tab === 'answers' ? '' : '(optional)'}</span>
        <textarea className="ev-in ev-mono" rows={5} style={{ fontSize: 12 }} value={casesText}
          aria-invalid={Boolean(casesError)} aria-describedby="ev-cases-help"
          onChange={e => setCasesText(e.target.value)} placeholder="One question per line, optionally followed by a tab and the expected answer." />
        <small id="ev-cases-help" className="ev-xs ev-mu">
          One question per line, optionally followed by a tab and the expected answer. Or paste a JSON array, e.g. <code>{'[{"question":"…","expected_answer":"…","relevant":["record-id"]}]'}</code>.
          Questions max 4,000 chars; expected answers max 20,000; relevant IDs max 50.
        </small>
        <small className={parsed.cases.length >= maxCases ? 'ev-inline-error' : 'ev-xs ev-mu'} role={casesError ? 'alert' : undefined}>
          {parsed.cases.length} / {maxCases} cases parsed{parsed.cases.length >= maxCases ? ' — API limit reached.' : parsed.cases.length >= maxCases * .9 ? ' — approaching API limit.' : ''}
        </small>
        {casesError && <small className="ev-inline-error" role="alert">{casesError}</small>}
        {tab === 'answers' && !casesText.trim() && <small className="ev-inline-error">Answer benchmarks require at least one valid case.</small>}
      </label>
      <button className="btn primary" disabled={busy || !ids.length || colsLoading || Boolean(colsErr) ||
        invalidCases || Boolean(numericError)} onClick={() => void run()}>
        <Icon name="activity" size={15} /> {busy ? 'Running…' : 'Run evaluation'}</button>
    </div>
    <LatestResult runs={runs.filter(r => r.kind === (tab === 'retrieval' ? 'retrieval' : 'answers'))}
      loading={runsLoading} error={runsErr} onRetry={onRetryRuns} />
  </div>
}

function LatestResult({ runs, loading, error, onRetry }: {
  runs: Run[]; loading: boolean; error: string; onRetry: () => void
}) {
  if (loading && !runs.length) return <div className="card ev-stack ev-skeleton" role="status">
    <h2 className="card-title">Latest results</h2><span className="ev-skeleton-bar" /></div>
  if (error) return <div className="card ev-stack" role="alert"><h2 className="card-title">Latest results</h2>
    <p className="ev-inline-error">Run history unavailable: {error}</p>
    <button className="btn sm" onClick={onRetry}>Retry runs</button></div>
  const latest = runs[0]
  if (!latest) return <div className="card ev-stack"><h2 className="card-title">Latest results</h2>
    <p className="ev-mu ev-sm">No benchmark runs yet — configure one on the left and run it.</p></div>
  const s = latest.summary ?? {}
  const metrics: [string, unknown][] = (latest.kind === 'retrieval'
    ? [['Recall', s.recall], ['MRR', s.mrr], ['Hit rate', s.hit],
       ['nDCG', s[`ndcg@${s.k ?? ''}`] ?? s.ndcg],
       ['Precision@k', s[`precision@${s.k ?? ''}`]]]
    : [['Contract pass', s.contract_pass_rate], ['Citation rate', s.citation_rate],
       ['Avg F1', s.avg_f1], ['Grounding', s.avg_grounding], ['Source hit', s.source_hit_rate]]
  ).filter((p): p is [string, unknown] => p[1] != null)
  return <div className="card ev-stack"><h2 className="card-title">Latest results</h2>
    <div className="card" style={{ padding: 12 }}>
      <div className="ev-row between" style={{ gap: 8 }}>
        <div className="ev-trunc"><b className="ev-sm">{latest.name}</b>
          <div className="ev-xs ev-mu">{latest.kind} · {fmtDate(latest.created_at)}</div></div></div>
      <div className="ev-grid3" style={{ gap: '8px 12px', marginTop: 8 }}>
        {metrics.map(([k, v]) => <div key={k}><div className="ev-kpi-label">{k}</div>
          <div className="ev-num" style={{ fontWeight: 600 }}>{typeof v === 'number' && v <= 1 ? pct(v) : String(v)}</div></div>)}
        {s.cases != null && <div><div className="ev-kpi-label">Cases</div><div className="ev-num" style={{ fontWeight: 600 }}>{String(s.cases)}</div></div>}
        {s.avg_ms != null && <div><div className="ev-kpi-label">Avg</div><div className="ev-num" style={{ fontWeight: 600 }}>{ms(s.avg_ms)}</div></div>}
        {s.avg_latency_ms != null && <div><div className="ev-kpi-label">Avg latency</div><div className="ev-num" style={{ fontWeight: 600 }}>{ms(s.avg_latency_ms)}</div></div>}
      </div></div></div>
}

/* ---------- run tables + charts ---------- */

function RunTable({ runs, onOpen, empty }: { runs: Run[]; onOpen: (id: string) => void; empty?: string }) {
  const title = runs[0]?.kind === 'answers' ? 'Answer run history' : 'Retrieval run history'
  if (!runs.length) return <div className="card"><h2 className="card-title">{title}</h2>
    <div className="empty"><h3>{empty ?? 'No runs yet'}</h3></div></div>
  return <div className="card"><h2 className="card-title">{title}</h2>
    <div className="table-wrap" style={{ border: 0, maxHeight: 360 }}><table className="table">
      <thead><tr><th>When</th><th>Suite</th><th className="num">Cases</th>{runs[0]?.kind === 'retrieval'
        ? <><th>Recall</th><th>MRR</th><th>Hit</th><th>nDCG</th><th>Avg</th></>
        : <><th>Contract</th><th>F1</th><th>Citations</th><th>Errors</th><th>Avg</th></>}</tr></thead>
      <tbody>{runs.map(r => { const s = r.summary ?? {}
        return <tr key={r.run_id} tabIndex={0} role="button" aria-label={`Open ${r.kind} evaluation run ${r.name}`}
          style={{ cursor: 'pointer' }} onClick={() => onOpen(r.run_id)}
          onKeyDown={e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              onOpen(r.run_id)
            }
          }}>
          <td className="ev-xs ev-mu">{fmtDate(r.created_at)}</td>
          <td><b className="ev-sm">{r.name}</b><div className="ev-xs ev-mu">{r.kind}{s.mode ? ` · ${s.mode}` : ''}{s.k ? ` · k=${s.k}` : ''}</div></td>
          <td className="ev-num ev-sm">{s.cases != null ? String(s.cases) : '—'}</td>
          {r.kind === 'retrieval' ? <>
            <td className="ev-num ev-sm">{pct(s.recall)}</td><td className="ev-num ev-sm">{pct(s.mrr)}</td>
            <td className="ev-num ev-sm">{pct(s.hit)}</td><td className="ev-num ev-sm">{pct(s[`ndcg@${s.k ?? ''}`] ?? s.ndcg)}</td>
            <td className="ev-num ev-sm">{ms(s.avg_ms)}</td></>
          : <>
            <td className="ev-num ev-sm">{pct(s.contract_pass_rate)}</td><td className="ev-num ev-sm">{pct(s.avg_f1)}</td>
            <td className="ev-num ev-sm">{pct(s.citation_rate)}</td><td className="ev-num ev-sm">{pct(s.error_rate)}</td>
            <td className="ev-num ev-sm">{ms(s.avg_latency_ms)}</td></>}
        </tr> })}</tbody></table></div></div>
}

function RunCharts({ runs }: { runs: Run[] }) {
  const ret = [...runs.filter(r => r.kind === 'retrieval')].reverse()
  const ans = [...runs.filter(r => r.kind === 'answers')].reverse()
  const retData = ret.map(r => ({ name: fmtDate(r.created_at), recall: pctN(r.summary?.recall), mrr: pctN(r.summary?.mrr), hit: pctN(r.summary?.hit), ndcg: pctN(r.summary?.[`ndcg@${r.summary?.k ?? ''}`] ?? r.summary?.ndcg) }))
  const ansData = ans.map(r => ({ name: fmtDate(r.created_at), contract: pctN(r.summary?.contract_pass_rate), f1: pctN(r.summary?.avg_f1), grounding: pctN(r.summary?.avg_grounding) }))
  return <div className="ev-stack" style={{ marginTop: 24 }}>
    <div className="ev-grid2">
      <div className="card"><h2 className="card-title">Retrieval scores over runs</h2>
        <div className="ev-chart">
          {retData.length ? <ResponsiveContainer width="100%" height="100%">
            <LineChart data={retData} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="name" tick={{ fontSize: 10, fill: 'var(--text-faint)' }} />
              <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: 'var(--text-faint)' }} tickFormatter={v => `${v}%`} />
              <Tooltip formatter={(v: unknown) => `${Number(v)}%`} />
              <Legend />
              <Line type="monotone" dataKey="recall" stroke="var(--accent)" strokeWidth={2} dot={{ r: 3 }} name="Recall" connectNulls />
              <Line type="monotone" dataKey="mrr" stroke="var(--ok)" strokeWidth={2} dot={{ r: 3 }} name="MRR" connectNulls />
              <Line type="monotone" dataKey="hit" stroke="var(--warn)" strokeWidth={2} dot={{ r: 3 }} name="Hit" connectNulls />
              <Line type="monotone" dataKey="ndcg" stroke="var(--accent-2, #7C5CD6)" strokeWidth={2} dot={{ r: 3 }} name="nDCG" connectNulls />
            </LineChart></ResponsiveContainer> : <div className="empty"><h3>No retrieval runs yet</h3></div>}
        </div></div>
      <div className="card"><h2 className="card-title">Answer quality over runs</h2>
        <div className="ev-chart">
          {ansData.length ? <ResponsiveContainer width="100%" height="100%">
            <LineChart data={ansData} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="name" tick={{ fontSize: 10, fill: 'var(--text-faint)' }} />
              <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: 'var(--text-faint)' }} tickFormatter={v => `${v}%`} />
              <Tooltip formatter={(v: unknown) => `${Number(v)}%`} />
              <Legend />
              <Line type="monotone" dataKey="contract" stroke="var(--accent)" strokeWidth={2} dot={{ r: 3 }} name="Contract pass" connectNulls />
              <Line type="monotone" dataKey="f1" stroke="var(--ok)" strokeWidth={2} dot={{ r: 3 }} name="F1" connectNulls />
              <Line type="monotone" dataKey="grounding" stroke="var(--warn)" strokeWidth={2} dot={{ r: 3 }} name="Grounding" connectNulls />
            </LineChart></ResponsiveContainer> : <div className="empty"><h3>No answer runs yet</h3></div>}
        </div></div>
    </div>
  </div>
}
const pctN = (v: unknown) => v == null ? null : Math.round(Number(v) * 1000) / 10

/* ---------- run detail dialog ---------- */

function RunDetail({ run, onClose }: { run: Run; onClose: () => void }) {
  const heading = useRef<HTMLHeadingElement>(null)
  const actions = useAppActions()
  useEffect(() => {
    heading.current?.focus()
    const k = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); onClose(); return }
      if (e.key !== 'Tab') return
      const dialog = document.querySelector<HTMLElement>('.ev-detail[role="dialog"]')
      const focusable = dialog?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )
      if (!focusable?.length) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (e.shiftKey && (document.activeElement === first || document.activeElement === heading.current)) {
        e.preventDefault(); last.focus()
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault(); first.focus()
      }
    }
    window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k)
  }, [onClose])
  const cases = run.details?.cases ?? []
  const keys = cases.length ? Object.keys(cases[0]).filter(k =>
    !['top', 'sources', 'answer', 'expected_answer', 'question', 'relevant'].includes(k)) : []
  return <div className="dialog-overlay" role="presentation" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <div className="dialog-card ev-detail" role="dialog" aria-modal="true" aria-label={run.name}>
      <h2 ref={heading} tabIndex={-1}>{run.name}</h2>
      <p className="ev-mu ev-sm">{run.kind} · {fmtDate(run.created_at)} · {String(run.summary?.cases ?? cases.length)} cases</p>
      <div className="ev-case-details">
        {cases.slice(0, 100).map((c, i) => <section key={i} className="ev-case-detail">
          <h3>Case {i + 1}</h3>
          <p className="ev-case-question">{String(c.question ?? '')}</p>
          {run.kind === 'answers' && <>
            <div className="ev-answer-head"><h4>Generated answer</h4>
              <button className="btn sm" onClick={() => void copyText(String(c.answer ?? '')).then(ok =>
                actions.showToast(ok ? 'Answer copied.' : 'Unable to copy answer.'))}>Copy answer</button></div>
            <pre className="ev-answer-text">{String(c.answer ?? 'No answer was recorded.')}</pre>
            {typeof c.expected_answer === 'string' && <details className="ev-answer-compare" open>
              <summary>Expected answer and difference</summary>
              <div className="ev-answer-head"><h4>Expected answer</h4>
                <button className="btn sm" onClick={() => void copyText(c.expected_answer as string).then(ok =>
                  actions.showToast(ok ? 'Expected answer copied.' : 'Unable to copy expected answer.'))}>Copy expected</button></div>
              <TextDiff before={String(c.expected_answer)} after={String(c.answer ?? '')}
                dark={document.documentElement.dataset.mode === 'dark'} />
            </details>}
          </>}
          {run.kind === 'retrieval' && <>
            <p className="ev-xs ev-mu">Target matches: {Array.isArray(c.relevant) && c.relevant.length
              ? c.relevant.map(String).join(', ') : 'None supplied'}</p>
            <div className="ev-top-docs">{(Array.isArray(c.top) ? c.top : []).map((raw, rank) => {
              const doc = raw as Record<string, unknown>
              return <article className={`ev-top-doc${doc.target_match ? ' is-match' : ''}`} key={String(doc.record_id ?? rank)}>
                <div className="ev-row between"><b>#{String(doc.rank ?? rank + 1)} · {String(doc.document_name ?? 'Untitled document')}</b>
                  <span>{doc.score == null ? 'Score unavailable' : `Score ${Number(doc.score).toFixed(3)}`}</span></div>
                {typeof doc.target_match === 'string' && <span className="ev-match-tag">Target match: {doc.target_match}</span>}
                <p>{String(doc.snippet ?? '')}</p>
                <small className="ev-mono">Record ID: {String(doc.record_id ?? '—')}</small>
              </article>
            })}</div>
          </>}
        </section>)}
      </div>
      <div className="table-wrap" style={{ maxHeight: '40vh', overflow: 'auto' }}>
        <table className="table">
          <thead><tr><th>Case</th>{keys.map(k => <th key={k} className="num">{k.replace(/_/g, ' ')}</th>)}</tr></thead>
          <tbody>{cases.slice(0, 100).map((c, i) => <tr key={i}>
            <td className="ev-sm" style={{ maxWidth: 320 }}>{String(c.question ?? '').slice(0, 140)}</td>
            {keys.map(k => <td key={k} className="ev-num ev-sm">{fmtCell(c[k])}</td>)}
          </tr>)}</tbody></table></div>
      <div className="ev-row end" style={{ marginTop: 12 }}>
        <button className="btn" onClick={onClose}>Close</button></div>
    </div></div>
}
const fmtCell = (v: unknown) => {
  if (v == null) return '—'
  if (typeof v === 'number') return v <= 1 && v > 0 ? pct(v) : String(Math.round(v * 100) / 100)
  if (typeof v === 'boolean') return v ? 'yes' : 'no'
  if (Array.isArray(v)) return v.map(String).join(', ')
  return String(v).slice(0, 120)
}

import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer,
  Tooltip, XAxis, YAxis,
} from 'recharts'
import { api } from '../../lib/api/client'
import { adminFetch } from '../../lib/api/admin'
import { intakeSources, library } from '../../lib/intake/intake'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import Icon from '../common/Icon'

// Evaluation page — live quality/latency metrics + repeatable retrieval
// and answer benchmarks. All data from /api/eval/* (admin session).

type Metrics = {
  requests?: {
    n?: number; errors?: number; avg_latency?: number | null
    p50_latency?: number | null; p95_latency?: number | null
    grounded_rate?: number | null; contract_rate?: number | null
    tokens?: number | null
    daily?: { day: string; requests: number; avg_latency: number | null;
      grounded_rate: number | null; errors: number }[]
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
  kind: string; name: string; summary: Record<string, unknown> }
type Col = { collection_id: string; name?: string }
type EvalCase = { question: string; expected_answer?: string; relevant?: string[] }

const pct = (v: unknown) => v == null ? '—' : `${Math.round(Number(v) * 100)}%`
const ms = (v: unknown) => v == null ? '—' : Number(v) >= 1000 ? `${(Number(v) / 1000).toFixed(1)} s` : `${Math.round(Number(v))} ms`
const secs = (v: unknown) => v == null ? '—' : `${(Number(v) / 1000).toFixed(1)} s`
const fmtDate = (t: number) => new Date(t * 1000).toLocaleString(undefined,
  { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return <div className="ev-kpi"><span className="ev-kpi-label">{label}</span>
    <span className="ev-kpi-value">{value}</span>{sub && <span className="ev-xs ev-mu">{sub}</span>}</div>
}

function parseCases(text: string): EvalCase[] {
  const t = text.trim()
  if (!t) return []
  if (t.startsWith('[')) {
    try {
      const arr = JSON.parse(t) as EvalCase[]
      return arr.filter(c => c?.question).map(c => ({
        question: String(c.question),
        expected_answer: c.expected_answer ? String(c.expected_answer) : undefined,
        relevant: Array.isArray(c.relevant) ? c.relevant.map(String) : undefined,
      }))
    } catch { /* fall through to line parsing */ }
  }
  return t.split('\n').map(l => l.trim()).filter(Boolean).map(l => {
    const [q, ...rest] = l.split('\t')
    return { question: q.trim(), expected_answer: rest.join('\t').trim() || undefined }
  }).filter(c => c.question)
}

export default function EvalPage() {
  const a = useAppActions()
  const [days, setDays] = useState(7)
  const [m, setM] = useState<Metrics | null>(null)
  const [runs, setRuns] = useState<Run[]>([])
  const [cols, setCols] = useState<Col[]>([])
  const [colCounts, setColCounts] = useState<Record<string, number>>({})
  const [err, setErr] = useState('')
  const [detail, setDetail] = useState<Run | null>(null)

  const load = useCallback(async () => {
    setErr('')
    try {
      const [met, rn] = await Promise.all([api.eval.metrics(days), api.eval.runs()])
      setM(met as Metrics); setRuns(rn as unknown as Run[])
    } catch (e) { setErr(e instanceof Error ? e.message : 'Failed to load evaluation data.') }
  }, [days])
  useEffect(() => { void load() }, [load])

  useEffect(() => {
    void intakeSources.collections().then(async r => {
      if (!r.ok) return
      const list = r.value as unknown as Col[]
      setCols(list)
      // Flat document list — one request instead of per-collection fan-out.
      const dr = await library.allDocuments()
      if (dr.ok) {
        const counts: Record<string, number> = {}
        for (const d of dr.value as unknown as { collection_id?: string }[])
          if (d.collection_id) counts[d.collection_id] = (counts[d.collection_id] ?? 0) + 1
        setColCounts(counts)
      }
    })
  }, [])

  const req = m?.requests ?? {}
  const fb = m?.feedback ?? {}
  const kn = m?.knowledge ?? {}
  const daily = useMemo(() => (req.daily ?? []).map(d => ({
    day: d.day.slice(5), requests: d.requests ?? 0,
    avg_latency: d.avg_latency != null ? Math.round(d.avg_latency) : null,
    grounded: d.grounded_rate != null ? Math.round(d.grounded_rate * 100) : null,
    errors: d.errors ?? 0,
  })), [req.daily])

  const openRun = async (id: string) => {
    try {
      const r = await api.eval.run(id)
      setDetail(r as unknown as Run & { details?: { cases?: Record<string, unknown>[] } })
    } catch (e) { a.showToast(e instanceof Error ? e.message : 'Failed to load run.') }
  }

  return <div className="page ev-page">
    <header className="ev-hd">
      <div><h1 className="ev-h1">Evaluation</h1>
        <p className="ev-mu">Live quality and latency, plus repeatable benchmarks for retrieval and answers.</p></div>
      <select className="ev-in" style={{ width: 'auto' }} value={days} onChange={e => setDays(+e.target.value)} aria-label="Period">
        <option value={1}>Last 24 hours</option><option value={7}>Last 7 days</option>
        <option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
      </select>
    </header>

    {err && <div className="notice error" role="alert">{err} <button className="btn sm" onClick={() => void load()}>Retry</button></div>}

    <div className="ev-grid4">
      <Stat label="Requests" value={String(req.n ?? 0)} sub={`${req.errors ?? 0} errors`} />
      <Stat label="Latency p50 / p95" value={secs(req.p50_latency)} sub={`p95 ${secs(req.p95_latency)}`} />
      <Stat label="Grounded answers" value={pct(req.grounded_rate)} sub={`Contract pass ${pct(req.contract_rate)}`} />
      <Stat label="User feedback" value={`${fb.total ?? 0}`} sub={`${fb.corrections ?? 0} corrections · ${fb.trusted ?? 0} trusted`} />
    </div>

    <div className="ev-grid2" style={{ marginTop: 16 }}>
      <div className="card"><h2 className="card-title">Requests per day</h2>
        <div className="ev-chart">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={daily} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="day" tick={{ fontSize: 11, fill: 'var(--text-faint)' }} />
              <YAxis tick={{ fontSize: 11, fill: 'var(--text-faint)' }} allowDecimals={false} />
              <Tooltip />
              <Bar dataKey="requests" fill="var(--accent)" radius={[4, 4, 0, 0]} name="Requests" />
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
              <Line type="monotone" dataKey="avg_latency" stroke="var(--accent)" strokeWidth={2} dot={{ r: 3 }} name="Avg latency" connectNulls />
            </LineChart>
          </ResponsiveContainer>
        </div></div>
    </div>

    <div className="ev-grid3" style={{ marginTop: 16 }}>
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
    </div>

    <Benchmark cols={cols} colCounts={colCounts} runs={runs} onDone={() => { void load(); a.showToast('Evaluation run saved.') }} />

    <div className="ev-grid2" style={{ marginTop: 24 }}>
      <RunTable runs={runs.filter(r => r.kind === 'retrieval')} onOpen={openRun} />
      <RunTable runs={runs.filter(r => r.kind === 'answers')} onOpen={openRun} empty="No answer runs yet" />
    </div>

    <RunCharts runs={runs} />

    <SystemCard />

    {detail && <RunDetail run={detail} onClose={() => setDetail(null)} />}
  </div>
}

/* ---------- system card (admin monitor snapshot) ---------- */

type MonSnap = {
  overview: {
    version: string; uptime_s: number
    model: Record<string, unknown>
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
  if (!snap) return null
  const ov = snap.overview, m = ov.model ?? {}, met = ov.metrics ?? {}, kn = ov.counts?.knowledge ?? {}
  const row = (k: string, v: ReactNode) => <div className="ev-rowline"><span>{k}</span><span className="ev-num">{v}</span></div>
  return <div className="card" style={{ marginTop: 24, padding: 12 }}>
    <h2 className="card-title">System</h2>
    <div className="ev-grid4" style={{ gap: '4px 16px' }}>
      <div>
        <div className="ev-kpi-label">Backend</div>
        {row('Model', `${String(m.backend ?? '—')}${m.loaded ? ' · loaded' : ''}`)}
        {row('Queue', String(m.queue ?? '—'))}
        {row('Uptime', fmtUp(ov.uptime_s))}
        {row('Active / tasks', `${ov.active_generations} · ${ov.background_tasks}`)}
        {m.last_error ? row('Last error', <span className="ev-mu">{String(m.last_error).slice(0, 60)}</span>) : null}
      </div>
      <div>
        <div className="ev-kpi-label">Requests · 24h</div>
        {row('Total', n2(met.n))}{row('Avg latency', met.avg_latency != null ? `${Math.round(Number(met.avg_latency))} ms` : '—')}
        {row('p95 latency', met.p95_latency != null ? `${Math.round(Number(met.p95_latency))} ms` : '—')}
        {row('Errors', n2(met.errors ?? 0))}{row('Tokens', n2(met.tokens))}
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

function Benchmark({ cols, colCounts, runs, onDone }: {
  cols: Col[]; colCounts: Record<string, number>; runs: Run[]; onDone: () => void }) {
  const a = useAppActions()
  const [tab, setTab] = useState<'retrieval' | 'answers'>('retrieval')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [k, setK] = useState(5)
  const [mode, setMode] = useState('standard')
  const [autoCases, setAutoCases] = useState(30)
  const [casesText, setCasesText] = useState('')
  const [maxTokens, setMaxTokens] = useState(384)
  const [busy, setBusy] = useState(false)

  const toggle = (id: string) => setPicked(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })
  const ids = [...picked]
  const parsed = useMemo(() => parseCases(casesText), [casesText])

  const run = async () => {
    if (!ids.length) return a.showToast('Select at least one collection.')
    setBusy(true)
    try {
      if (tab === 'retrieval') {
        await api.eval.retrieval({ collection_ids: ids, k, mode,
          auto_cases: autoCases, ...(parsed.length ? { cases: parsed } : {}) })
      } else {
        if (!parsed.length) return a.showToast('Answer runs need at least one case — paste questions (with optional expected answers) in the cases box.')
        await api.eval.answers({ collection_ids: ids, cases: parsed, max_new_tokens: maxTokens })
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
      <label className="ev-field"><span>Collections</span>
        <div className="ev-colpick">
          {cols.map(c => <label key={c.collection_id} className="ev-check">
            <input type="checkbox" checked={picked.has(c.collection_id)} onChange={() => toggle(c.collection_id)} />
            {c.name ?? c.collection_id} <span className="ev-xs ev-faint ev-num">({colCounts[c.collection_id] ?? '…'})</span></label>)}
          {!cols.length && <span className="ev-xs ev-mu">No collections found.</span>}
        </div></label>
      {tab === 'retrieval' ? <div className="ev-grid3">
        <label className="ev-field"><span>k</span><input className="ev-in" type="number" min={1} max={50} value={k} onChange={e => setK(+e.target.value)} /></label>
        <label className="ev-field"><span>Mode</span>
          <select className="ev-in" value={mode} onChange={e => setMode(e.target.value)}>
            <option value="fast">Fast</option><option value="standard">Standard</option><option value="deep">Deep</option></select></label>
        <label className="ev-field"><span>Auto cases</span><input className="ev-in" type="number" min={1} max={500} value={autoCases} onChange={e => setAutoCases(+e.target.value)} /></label>
      </div> : <label className="ev-field"><span>Max new tokens</span>
        <input className="ev-in" type="number" min={16} max={4096} value={maxTokens} onChange={e => setMaxTokens(+e.target.value)} /></label>}
      <label className="ev-field"><span>Cases (optional{tab === 'answers' ? '' : ' — retrieval only'})</span>
        <textarea className="ev-in ev-mono" rows={5} style={{ fontSize: 12 }} value={casesText}
          onChange={e => setCasesText(e.target.value)} placeholder="One question per line, optionally followed by a tab and the expected answer." />
        <small className="ev-xs ev-mu">{'One question per line, optionally followed by a tab and the expected answer. Or paste JSON: [{"question","expected_answer","relevant":[…]}]'}</small></label>
      <button className="btn primary" disabled={busy || !ids.length || (tab === 'answers' && !parsed.length)} onClick={() => void run()}>
        <Icon name="activity" size={15} /> {busy ? 'Running…' : 'Run evaluation'}</button>
    </div>
    <LatestResult runs={runs.filter(r => r.kind === (tab === 'retrieval' ? 'retrieval' : 'answers'))} />
  </div>
}

function LatestResult({ runs }: { runs: Run[] }) {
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
        return <tr key={r.run_id} style={{ cursor: 'pointer' }} onClick={() => onOpen(r.run_id)}>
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

function RunDetail({ run, onClose }: { run: Run & { details?: { cases?: Record<string, unknown>[] } }; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k)
  }, [onClose])
  const cases = run.details?.cases ?? []
  const keys = cases.length ? Object.keys(cases[0]).filter(k => !['top', 'sources', 'answer'].includes(k)) : []
  return <div className="dialog-overlay" role="presentation" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <div className="dialog-card ev-detail" role="dialog" aria-modal="true" aria-label={run.name}>
      <h2>{run.name}</h2>
      <p className="ev-mu ev-sm">{run.kind} · {fmtDate(run.created_at)} · {String(run.summary?.cases ?? cases.length)} cases</p>
      <div className="table-wrap" style={{ maxHeight: '50vh', overflow: 'auto' }}>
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
  return String(v).slice(0, 40)
}

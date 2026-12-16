import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  compute,
  datasetUri,
  fmtBytes,
  fmtTime,
  shortHash,
  type ComputeDataset,
  type ComputeOpInfo,
  type ComputePreview,
  type ComputeResult,
  type ComputeRunOutcome,
} from '../../lib/compute/compute'
import type { ApiErrorKind } from '../../lib/api/result'
import { useAppActions } from '../../lib/store/AppStore'
import PlotlyChart from '../chat/renderers/PlotlyChart'

// Final monolith Phase 3 — Compute: data-compute workbench over
// /api/v5/compute/* (flag v5.data_compute). All state is backend truth via
// the compute ApiResult boundary — the page renders exactly what the API
// returns: dataset registry records, op catalog, ComputeResult artifacts
// (output + provenance manifest). Queued runs (Sydney durable path) are
// polled through /api/v5/tasks/{job_id}; when that endpoint is
// admin-only/flag-off the UI says so honestly instead of faking progress.

function errText(kind: ApiErrorKind | undefined, fallback: string,
                 message?: string): string {
  if (kind === 'validation' && message) return message
  switch (kind) {
    case 'unauthorized': return 'Your session expired — sign in again.'
    case 'forbidden': return 'You do not have permission for this action.'
    case 'not_found': return 'Compute is not available (feature off, or the dataset/run is not visible to you).'
    case 'network': return 'Network problem — check your connection and retry.'
    default: return 'The server could not complete the request.'
  }
}

function statusBadge(status: string | undefined) {
  const s = status ?? 'unknown'
  const cls = s === 'succeeded' ? 'ok'
    : s === 'failed' || s === 'rejected' ? 'err' : ''
  return <span className={`badge ${cls}`.trim()}>{s}</span>
}

// ------------------------------------------------------------ arg parsing
// Bounded to the op contract: aggregate needs group_by + metrics,
// correlate takes method/pairs/columns, describe takes none. Anything the
// server rejects still surfaces as an honest FAILED/4xx — never hidden.

type RunArgs =
  | { ok: true; args: Record<string, unknown> }
  | { ok: false; error: string }

function parseRunArgs(op: string, f: {
  groupBy: string; metricsJson: string; method: string;
  columns: string; pairs: string;
}): RunArgs {
  if (op === 'describe') return { ok: true, args: {} }
  if (op === 'aggregate') {
    const group_by = f.groupBy.split(',').map(s => s.trim()).filter(Boolean)
    if (!group_by.length)
      return { ok: false, error: 'aggregate requires at least one group_by column.' }
    let metrics: unknown
    try { metrics = JSON.parse(f.metricsJson) }
    catch { return { ok: false, error: 'metrics must be valid JSON, e.g. {"amount": ["sum","mean"]}.' } }
    if (!metrics || typeof metrics !== 'object' || Array.isArray(metrics) ||
        !Object.keys(metrics as object).length)
      return { ok: false, error: 'metrics must be a non-empty JSON object mapping column → aggregation list.' }
    return { ok: true, args: { group_by, metrics } }
  }
  if (op === 'correlate') {
    const args: Record<string, unknown> = { method: f.method || 'pearson' }
    const cols = f.columns.split(',').map(s => s.trim()).filter(Boolean)
    if (cols.length) args.columns = cols
    const pairLines = f.pairs.split('\n').map(s => s.trim()).filter(Boolean)
    if (pairLines.length) {
      const pairs: string[][] = []
      for (const line of pairLines) {
        const parts = line.split(',').map(s => s.trim()).filter(Boolean)
        if (parts.length !== 2)
          return { ok: false, error: `Each pairs line must be "columnA,columnB" — got: ${line}` }
        pairs.push(parts)
      }
      args.pairs = pairs
    }
    return { ok: true, args }
  }
  return { ok: false, error: `No argument mapping for op '${op}'.` }
}

// ------------------------------------------------------------ result view

type Json = Record<string, unknown>
const isObj = (v: unknown): v is Json =>
  Boolean(v) && typeof v === 'object' && !Array.isArray(v)
const asNum = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null
const fmtVal = (v: unknown): string => {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(4)
  if (typeof v === 'boolean') return String(v)
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

function DescribeView({ output }: { output: Json }) {
  const tables = Array.isArray(output.tables) ? output.tables as Json[] : []
  return <div>
    {tables.map((t, ti) => {
      const cols = Array.isArray(t.columns) ? t.columns as Json[] : []
      return <div key={ti} style={{ marginBottom: 12 }}>
        <p className="muted" style={{ fontSize: 12 }}>
          input {String(t.input_index ?? ti)} · format {String(t.format ?? '—')} ·{' '}
          {String(t.rows ?? '—')} rows{t.truncated_cells ? ' · cells truncated at load cap' : ''}
        </p>
        <div className="table-scroll"><table className="rb-table">
          <thead><tr>
            <th>column</th><th>type</th><th>non-null</th><th>nulls</th>
            <th>min</th><th>max</th><th>mean</th><th>std</th><th>distinct</th>
          </tr></thead>
          <tbody>
            {cols.map((c, ci) => <tr key={ci}>
              <td>{String(c.name ?? '')}</td>
              <td>{String(c.type ?? '')}</td>
              <td>{fmtVal(c.non_null)}</td>
              <td>{fmtVal(c.nulls)}</td>
              <td>{fmtVal(c.min)}</td>
              <td>{fmtVal(c.max)}</td>
              <td>{fmtVal(c.mean)}</td>
              <td>{fmtVal(c.std)}</td>
              <td>{fmtVal(c.distinct)}</td>
            </tr>)}
          </tbody>
        </table></div>
      </div>
    })}
    {tables.length === 0 && <p className="muted">No tables in describe output.</p>}
  </div>
}

function AggregateView({ output }: { output: Json }) {
  const groupBy = Array.isArray(output.group_by)
    ? output.group_by.map(String) : []
  const groups = Array.isArray(output.groups) ? output.groups as Json[] : []
  // metric columns = union of metrics keys across groups
  const metricCols = useMemo(() => {
    const cols = new Set<string>()
    for (const g of groups) {
      const m = isObj(g.metrics) ? g.metrics : {}
      for (const c of Object.keys(m)) cols.add(c)
    }
    return [...cols]
  }, [groups])
  // aggregation names per metric column (union, stable order)
  const aggNames = useMemo(() => {
    const names = new Set<string>()
    for (const g of groups) {
      const m = isObj(g.metrics) ? g.metrics : {}
      for (const c of Object.keys(m)) {
        const mv = m[c]
        if (isObj(mv)) for (const k of Object.keys(mv)) names.add(k)
      }
    }
    return [...names].filter(n => n !== 'nulls' && n !== 'distinct')
  }, [groups])
  const chart = useMemo(() => {
    const metric = metricCols[0]
    const aggregate = aggNames[0]
    if (!metric || !aggregate || !groupBy.length) return null
    const points = groups.flatMap(group => {
      const key = isObj(group.key) ? group.key : {}
      const metrics = isObj(group.metrics) ? group.metrics : {}
      const values = isObj(metrics[metric]) ? metrics[metric] : {}
      const value = asNum(values[aggregate])
      return value === null ? [] : [{
        label: groupBy.map(column => fmtVal(key[column])).join(' / '),
        value,
      }]
    })
    return points.length ? { metric, aggregate, points } : null
  }, [aggNames, groupBy, groups, metricCols])
  return <div>
    <p className="muted" style={{ fontSize: 12 }}>
      group_by: {groupBy.join(', ') || '—'} · {String(output.group_count ?? groups.length)} groups
    </p>
    {chart && <PlotlyChart spec={{
      data: [{
        type: 'bar',
        x: chart.points.map(point => point.label),
        y: chart.points.map(point => point.value),
        name: `${chart.metric}.${chart.aggregate}`,
      }],
      layout: { title: { text: `${chart.metric}.${chart.aggregate} by ${groupBy.join(' / ')}` } },
    }} />}
    <div className="table-scroll"><table className="rb-table">
      <thead><tr>
        {groupBy.map(c => <th key={c}>{c}</th>)}
        <th>rows</th>
        {metricCols.flatMap(c =>
          aggNames.map(a => <th key={`${c}.${a}`}>{c}.{a}</th>))}
      </tr></thead>
      <tbody>
        {groups.map((g, gi) => {
          const key = isObj(g.key) ? g.key : {}
          const metrics = isObj(g.metrics) ? g.metrics : {}
          return <tr key={gi}>
            {groupBy.map(c => <td key={c}>{fmtVal(key[c])}</td>)}
            <td>{fmtVal(g.row_count)}</td>
            {metricCols.flatMap(c => {
              const mv = isObj(metrics[c]) ? metrics[c] as Json : {}
              return aggNames.map(a => <td key={a}>{fmtVal(mv[a])}</td>)
            })}
          </tr>
        })}
      </tbody>
    </table></div>
    {groups.length === 0 && <p className="muted">No groups returned.</p>}
  </div>
}

function CorrelateView({ output }: { output: Json }) {
  const pairs = Array.isArray(output.pairs) ? output.pairs as Json[] : []
  return <div>
    <p className="muted" style={{ fontSize: 12 }}>
      method: {String(output.method ?? 'pearson')} · {pairs.length} pairs
    </p>
    <div className="table-scroll"><table className="rb-table">
      <thead><tr>
        <th>x</th><th>y</th><th>n</th><th>method</th>
        <th>correlation</th><th>note</th>
      </tr></thead>
      <tbody>
        {pairs.map((p, pi) => <tr key={pi}>
          <td>{String(p.x ?? '')}</td>
          <td>{String(p.y ?? '')}</td>
          <td>{fmtVal(p.n)}</td>
          <td>{String(p.method ?? '')}</td>
          <td>{p.correlation === null || p.correlation === undefined
            ? '—' : asNum(p.correlation) !== null
              ? asNum(p.correlation)!.toFixed(4) : String(p.correlation)}</td>
          <td className="muted">{String(p.note ?? '')}</td>
        </tr>)}
      </tbody>
    </table></div>
    {pairs.length === 0 && <p className="muted">No correlation pairs returned.</p>}
  </div>
}

function JsonFallback({ output }: { output: Json }) {
  return <pre className="src-transient-body">
    {JSON.stringify(output, null, 2).slice(0, 8000)}
  </pre>
}

export function ResultView({ result }: { result: ComputeResult }) {
  const op = result.manifest?.transformation_spec?.op ?? ''
  const output = result.output
  const downloadResult = () => {
    const url = URL.createObjectURL(new Blob(
      [JSON.stringify(result, null, 2)],
      { type: 'application/json;charset=utf-8' },
    ))
    const link = document.createElement('a')
    link.href = url
    link.download = `${result.result_id || 'rama-compute-result'}.json`
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <div>
    <div className="src-detail-head">
      <h3 className="panel-title-sm">Result</h3>
      {statusBadge(result.status)}
    </div>
    <button type="button" className="btn s" onClick={downloadResult}>Download result JSON</button>
    <dl className="src-meta">
      <dt>result_id</dt><dd><code>{result.result_id}</code></dd>
      <dt>job_id</dt><dd><code>{result.job_id}</code></dd>
      <dt>op</dt><dd>{op || '—'}</dd>
      <dt>duration</dt><dd>{result.duration_ms ? `${result.duration_ms.toFixed(0)} ms` : '—'}</dd>
      <dt>created</dt><dd>{fmtTime(result.created_at)}</dd>
    </dl>
    {result.error &&
      <div className="notice error" role="alert">
        {result.error.code ? <strong>{result.error.code}: </strong> : null}
        {result.error.detail ?? JSON.stringify(result.error)}
      </div>}
    {result.status === 'succeeded' && output && <>
      {op === 'describe' && <DescribeView output={output} />}
      {op === 'aggregate' && <AggregateView output={output} />}
      {op === 'correlate' && <CorrelateView output={output} />}
      {!['describe', 'aggregate', 'correlate'].includes(op) &&
        <JsonFallback output={output} />}
    </>}
    {result.status === 'succeeded' && !output &&
      <p className="muted">Run succeeded but returned no output payload.</p>}

    <h3 className="panel-title-sm" style={{ marginTop: 16 }}>Provenance</h3>
    <dl className="src-meta">
      <dt>code_hash</dt><dd><code>{shortHash(result.manifest?.code_hash, 16)}</code></dd>
      <dt>executor</dt><dd>{result.manifest?.executor_version || '—'}</dd>
      <dt>reproducibility</dt><dd>{result.manifest?.reproducibility || '—'}</dd>
      <dt>schema</dt><dd>{result.schema_version || '—'}</dd>
    </dl>
    {result.manifest?.inputs?.length ? <>
      <h4 className="panel-title-sm" style={{ fontSize: 12 }}>Inputs</h4>
      <div className="table-scroll"><table className="rb-table">
        <thead><tr>
          <th>uri</th><th>dataset</th><th>sha256</th><th>bytes</th>
          <th>rows</th><th>format</th>
        </tr></thead>
        <tbody>
          {result.manifest.inputs.map((inp, ii) => <tr key={ii}>
            <td><code style={{ fontSize: 11 }}>{inp.uri}</code></td>
            <td>{inp.dataset_id ?? '—'}</td>
            <td><code style={{ fontSize: 11 }}>{shortHash(inp.sha256)}</code></td>
            <td>{fmtBytes(inp.size_bytes)}</td>
            <td>{inp.row_count ?? '—'}</td>
            <td>{inp.format ?? '—'}</td>
          </tr>)}
        </tbody>
      </table></div>
    </> : null}
    {result.manifest?.params && Object.keys(result.manifest.params).length > 0 &&
      <details><summary className="muted" style={{ fontSize: 12 }}>params</summary>
        <pre className="src-transient-body">
          {JSON.stringify(result.manifest.params, null, 2)}</pre></details>}
  </div>
}

// ------------------------------------------------------------ page

type RunPhase =
  | { kind: 'idle' }
  | { kind: 'submitting' }
  | { kind: 'queued'; jobId: string; status: string }
  | { kind: 'done'; result: ComputeResult }
  | { kind: 'error'; message: string }

const POLL_MS = 2000
const POLL_MAX = 60 // ~2 minutes of worker wait, then honest timeout

export default function ComputePage() {
  const { send } = useAppActions()
  const [ops, setOps] = useState<ComputeOpInfo[] | null>(null)
  const [opsErr, setOpsErr] = useState<string | null>(null)
  const [datasets, setDatasets] = useState<ComputeDataset[] | null>(null)
  const [listErr, setListErr] = useState<{ kind?: ApiErrorKind; msg: string } | null>(null)
  const [selected, setSelected] = useState<ComputeDataset | null>(null)
  const [preview, setPreview] = useState<ComputePreview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [previewFilter, setPreviewFilter] = useState('')
  const [dataQuestion, setDataQuestion] = useState('')
  const [askingDataQuestion, setAskingDataQuestion] = useState(false)

  // register forms
  const [uploadName, setUploadName] = useState('')
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [workbookSheets, setWorkbookSheets] = useState<{ name: string; csv: string }[]>([])
  const [selectedSheet, setSelectedSheet] = useState('')
  const [importAllSheets, setImportAllSheets] = useState(false)
  const [parsingWorkbook, setParsingWorkbook] = useState(false)
  const [localPath, setLocalPath] = useState('')
  const [localName, setLocalName] = useState('')

  // run form
  const [op, setOp] = useState('describe')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [groupBy, setGroupBy] = useState('')
  const [metricsJson, setMetricsJson] = useState('{"column_name": ["count"]}')
  const [method, setMethod] = useState('pearson')
  const [columns, setColumns] = useState('')
  const [pairs, setPairs] = useState('')
  const [runPhase, setRunPhase] = useState<RunPhase>({ kind: 'idle' })
  const [pollNote, setPollNote] = useState<string | null>(null)
  const [resultIdInput, setResultIdInput] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [actionErr, setActionErr] = useState<string | null>(null)
  const pollCount = useRef(0)

  const chooseUploadFile = async (file: File | undefined) => {
    setUploadFile(file ?? null)
    setWorkbookSheets([])
    setSelectedSheet('')
    setImportAllSheets(false)
    setActionErr(null)
    if (!file || !/\.xlsx?$/i.test(file.name)) return
    setParsingWorkbook(true)
    try {
      const XLSX = await import('xlsx')
      const workbook = XLSX.read(await file.arrayBuffer(), { type: 'array', cellDates: true })
      const sheets = workbook.SheetNames.flatMap(name => {
        const sheet = workbook.Sheets[name]
        const csv = sheet ? XLSX.utils.sheet_to_csv(sheet) : ''
        return csv.trim() ? [{ name, csv }] : []
      })
      if (!sheets.length) {
        setActionErr('This workbook has no non-empty sheets to import.')
        return
      }
      setWorkbookSheets(sheets)
      setSelectedSheet(sheets[0].name)
    } catch {
      setActionErr('This workbook could not be read. Try exporting the sheet as CSV and importing that file.')
    } finally {
      setParsingWorkbook(false)
    }
  }

  const load = useCallback(async () => {
    setListErr(null)
    const res = await compute.listDatasets()
    if (res.ok) { setDatasets(res.value); return true }
    setListErr({ kind: res.kind,
      msg: errText(res.kind, 'Could not load datasets.', res.message) })
    return false
  }, [])

  useEffect(() => {
    void load()
    void compute.ops().then(r => {
      if (r.ok) {
        setOps(r.value)
        setOp(prev => r.value.some(o => o.name === prev) ? prev : (r.value[0]?.name ?? prev))
      } else setOpsErr(errText(r.kind, 'Could not load the op catalog.', r.message))
    })
  }, [load])

  useEffect(() => {
    let active = true
    setPreview(null)
    setPreviewError(null)
    setPreviewFilter('')
    if (!selected) {
      setPreviewLoading(false)
      return () => { active = false }
    }
    setPreviewLoading(true)
    void compute.previewDataset(selected.dataset_id).then(result => {
      if (!active) return
      if (result.ok) setPreview(result.value)
      else setPreviewError(errText(result.kind, 'Could not load the data preview.', result.message))
    }).finally(() => {
      if (active) setPreviewLoading(false)
    })
    return () => { active = false }
  }, [selected?.dataset_id])

  const opInfo = useMemo(() => ops?.find(o => o.name === op) ?? null, [ops, op])
  const maxInputs = opInfo?.inputs?.max ?? 16

  const select = useCallback((d: ComputeDataset | null) => {
    setSelected(d)
    setDataQuestion('')
    setRunPhase({ kind: 'idle' })
    setPollNote(null)
    setPicked(d ? new Set([d.dataset_id]) : new Set())
    setActionErr(null); setNotice(null)
  }, [])

  // ---- queued-run polling: /api/v5/tasks/{job_id} is admin-only
  // server-side, so a 403/404 means "queued, status not visible to you" —
  // we stop polling and say exactly that.
  useEffect(() => {
    if (runPhase.kind !== 'queued') return
    const jobId = runPhase.jobId
    let cancelled = false
    pollCount.current = 0
    const tick = async () => {
      if (cancelled) return
      pollCount.current += 1
      const t = await compute.getTask(jobId)
      if (cancelled) return
      if (!t.ok) {
        setPollNote(t.kind === 'forbidden' || t.kind === 'not_found'
          ? 'Run is queued on the durable job runtime; live status is only visible to admins. The result artifact will persist under GET /api/v5/compute/runs/{result_id} once the worker finishes.'
          : `Status check failed (${t.kind}) — the run may still be queued.`)
        setRunPhase({ kind: 'queued', jobId, status: 'queued' })
        return false // stop polling on persistent authz/flag failure
      }
      const status = t.value.status
      setRunPhase({ kind: 'queued', jobId, status })
      if (!t.value.terminal) return pollCount.current < POLL_MAX
      if (status === 'succeeded') {
        const rid = typeof t.value.result?.result_id === 'string'
          ? t.value.result.result_id : null
        if (rid) {
          const r = await compute.getRun(rid)
          if (cancelled) return false
          if (r.ok) { setRunPhase({ kind: 'done', result: r.value }); return false }
          setRunPhase({ kind: 'error',
            message: `Job succeeded but the result artifact could not be fetched: ${r.message}` })
          return false
        }
        setRunPhase({ kind: 'error',
          message: 'Job reported success but returned no result_id.' })
        return false
      }
      const detail = isObj(t.value.error)
        ? String(t.value.error.detail ?? t.value.error.code ?? '') : ''
      setRunPhase({ kind: 'error',
        message: `Compute job ${status}${detail ? `: ${detail}` : '.'}` })
      return false
    }
    const id = window.setInterval(() => {
      void tick().then(cont => { if (cont === false) window.clearInterval(id) })
    }, POLL_MS)
    void tick().then(cont => { if (cont === false) window.clearInterval(id) })
    return () => { cancelled = true; window.clearInterval(id) }
  }, [runPhase.kind === 'queued' ? (runPhase as { jobId: string }).jobId : ''])

  // ---- actions

  const doUpload = async () => {
    if (!uploadFile) { setActionErr('Choose a CSV/TSV/JSONL file first.'); return }
    setBusy('upload'); setActionErr(null); setNotice(null)
    try {
      const sheets = workbookSheets.length
        ? importAllSheets ? workbookSheets
          : workbookSheets.filter(item => item.name === selectedSheet)
        : []
      const imported: ComputeDataset[] = []
      const failures: string[] = []
      const failedSheets: { name: string; csv: string }[] = []
      const uploadEntries = sheets.length ? sheets : [{ name: '', csv: '' }]
      for (const sheet of uploadEntries) {
        const fileToUpload = sheet.name
          ? new File([sheet.csv], `${uploadFile.name.replace(/\.xlsx?$/i, '')}-${sheet.name}.csv`, { type: 'text/csv' })
          : uploadFile
        const datasetName = uploadName.trim()
          ? (sheet.name && importAllSheets ? `${uploadName.trim()} — ${sheet.name}` : uploadName.trim())
          : (sheet.name ? `${uploadFile.name.replace(/\.xlsx?$/i, '')} — ${sheet.name}` : undefined)
        const res = await compute.registerUpload(fileToUpload, datasetName)
        if (res.ok) imported.push(res.value)
        else {
          failures.push(`${sheet.name || uploadFile.name}: ${errText(res.kind, 'Upload failed.', res.message)}`)
          if (sheet.name) failedSheets.push(sheet)
        }
      }
      if (!imported.length) {
        setActionErr(failures.join(' · ') || 'No workbook sheets were selected.')
        return
      }
      await load()
      select(imported.at(-1) ?? null)
      if (failures.length) {
        setWorkbookSheets(failedSheets)
        setSelectedSheet(failedSheets[0]?.name ?? '')
        setImportAllSheets(failedSheets.length > 1)
        setNotice(`Imported ${imported.length} dataset(s); failed sheets remain selected for retry: ${failures.join(' · ')}`)
      } else {
        setUploadFile(null); setUploadName(''); setWorkbookSheets([]); setSelectedSheet('')
        setImportAllSheets(false)
        setNotice(!sheets.length && imported.length === 1
          ? `Dataset “${imported[0].name}” registered (${imported[0].dataset_id}).`
          : `Imported ${imported.length} dataset(s)${sheets.length > 1 ? ` from ${uploadFile.name}` : ''}.`)
      }
    } finally { setBusy(null) }
  }

  const doLocal = async () => {
    const p = localPath.trim()
    if (!p) { setActionErr('Enter a server-local file path.'); return }
    setBusy('local'); setActionErr(null); setNotice(null)
    try {
      const res = await compute.registerLocal(p, localName.trim() || undefined)
      if (res.ok) {
        setLocalPath(''); setLocalName('')
        await load()
        select(res.value)
        setNotice(`Dataset “${res.value.name}” registered (${res.value.dataset_id}).`)
      } else {
        setActionErr(errText(res.kind, 'Registration failed.', res.message))
      }
    } finally { setBusy(null) }
  }

  const doRun = async (forDataset?: ComputeDataset) => {
    const ds = forDataset ?? selected
    const inputs = (forDataset
      ? [forDataset.dataset_id]
      : [...picked]).map(id => {
        const d = (datasets ?? []).find(x => x.dataset_id === id)
        return { uri: d ? datasetUri(d) : `rama://dataset/${id}`,
                 ...(d ? { name: d.name } : {}) }
      })
    if (!inputs.length) { setActionErr('Pick at least one dataset input.'); return }
    if (inputs.length > maxInputs) {
      setActionErr(`Op '${op}' accepts at most ${maxInputs} input(s).`); return
    }
    const parsed = parseRunArgs(op, { groupBy, metricsJson, method, columns, pairs })
    if (!parsed.ok) { setActionErr(parsed.error); return }
    setBusy('run'); setActionErr(null); setNotice(null); setPollNote(null)
    setRunPhase({ kind: 'submitting' })
    try {
      const res = await compute.run(op, inputs, parsed.args)
      if (!res.ok) {
        setRunPhase({ kind: 'error', message: errText(res.kind, 'Run failed.', res.message) })
        return
      }
      const outcome: ComputeRunOutcome = res.value
      if (outcome.kind === 'result') {
        setRunPhase({ kind: 'done', result: outcome.result })
      } else {
        const jobId = outcome.sydneyJob?.job_id ?? outcome.job?.job_id ?? ''
        setRunPhase({ kind: 'queued',
          jobId, status: outcome.sydneyJob?.status ?? 'queued' })
        if (!jobId) setPollNote(
          'Run accepted by the durable job runtime but no job id was returned — status cannot be polled.')
      }
    } finally { setBusy(null) }
  }

  const doFetchRun = async () => {
    const id = resultIdInput.trim()
    if (!id) { setActionErr('Enter a result_id (cmp_…).'); return }
    setBusy('fetch'); setActionErr(null); setNotice(null); setPollNote(null)
    try {
      const res = await compute.getRun(id)
      if (res.ok) setRunPhase({ kind: 'done', result: res.value })
      else setRunPhase({ kind: 'error',
        message: errText(res.kind, 'Could not load the run.', res.message) })
    } finally { setBusy(null) }
  }

  const togglePick = (id: string) => {
    setPicked(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }

  const visible = useMemo(() => datasets ?? [], [datasets])
  const filteredPreviewRows = useMemo(() => {
    if (!preview) return []
    const needle = previewFilter.trim().toLowerCase()
    return needle
      ? preview.rows.filter(row => Object.values(row).some(value => value.toLowerCase().includes(needle)))
      : preview.rows
  }, [preview, previewFilter])

  const downloadPreviewCsv = () => {
    if (!preview) return
    const quote = (value: string) => `"${value.replace(/"/g, '""')}"`
    const csv = [
      preview.columns.map(column => quote(column.name)).join(','),
      ...preview.rows.map(row => preview.columns.map(column => quote(row[column.name] ?? '')).join(',')),
    ].join('\r\n')
    const url = URL.createObjectURL(new Blob([`\uFEFF${csv}`], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `${selected?.name || 'dataset'}-preview.csv`
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const askAboutDataset = async () => {
    if (!selected || !preview || !dataQuestion.trim() || askingDataQuestion) return
    setAskingDataQuestion(true)
    setActionErr(null)
    setNotice(null)
    try {
      const columns = preview.columns.slice(0, 20).map(column => ({
        ...column,
        name: column.name.slice(0, 80),
      }))
      const context: Record<string, unknown> = {
        dataset: {
          name: selected.name,
          id: selected.dataset_id,
          sha256: selected.sha256,
          format: preview.format,
          total_rows: preview.row_count,
          columns,
          sample_rows: [],
          sample_is_truncated: preview.truncated,
          omitted_columns: Math.max(0, preview.columns.length - columns.length),
        },
      }
      const sampleRows: Record<string, string>[] = []
      for (const row of preview.rows) {
        sampleRows.push(Object.fromEntries(columns.map((column, index) => [
          column.name,
          (row[preview.columns[index]?.name ?? column.name] ?? '').slice(0, 500),
        ])))
        context.dataset = { ...(context.dataset as Record<string, unknown>), sample_rows: sampleRows }
        if (JSON.stringify(context).length > 16000) {
          sampleRows.pop()
          context.dataset = { ...(context.dataset as Record<string, unknown>), sample_rows: sampleRows }
          break
        }
      }
      const sent = await send(
        `Analyze "${selected.name}" for this question: ${dataQuestion.trim()}. Use the provided dataset context, show the transformation or reasoning, and do not claim the sample rows represent the full dataset.`,
        undefined,
        { attachmentsText: JSON.stringify(context), useKnowledge: false, depth: 'standard' },
      )
      if (sent) {
        setDataQuestion('')
        setNotice(`Question sent to Chat with ${sampleRows.length} preview rows from ${preview.row_count} total rows. The answer will be based on the bounded preview and must not be treated as a full-dataset computation.`)
      } else {
        setActionErr('The dataset question could not be sent to Chat.')
      }
    } catch (cause) {
      setActionErr(cause instanceof Error
        ? cause.message
        : 'The dataset question could not be sent to Chat.')
    } finally {
      setAskingDataQuestion(false)
    }
  }

  return <div className="page sources-page">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Data compute</span>
        <h1 className="page-title">Compute</h1>
        <p className="page-sub">Register tabular datasets (CSV/TSV/JSONL),
          run allowlisted operations — describe, aggregate, correlate — and
          inspect results with full provenance (input digests, code hash,
          executor version).</p>
      </div>
      <button className="btn" onClick={() => void load()}
        disabled={busy === 'refresh'}>
        {busy === 'refresh' ? 'Refreshing…' : 'Refresh'}
      </button>
    </header>

    {opsErr && <div className="notice error" role="alert">
      {opsErr}{' '}
      <button className="text-button" onClick={() => void compute.ops().then(r => {
        if (r.ok) { setOps(r.value); setOpsErr(null) }
        else setOpsErr(errText(r.kind, 'Could not load the op catalog.', r.message))
      })}>Retry</button>
    </div>}
    {listErr && <div className="notice error" role="alert">
      {listErr.msg}{' '}
      <button className="text-button" onClick={() => void load()}>Retry</button>
    </div>}
    {notice && <div className="notice" role="status">{notice}</div>}
    {actionErr && <div className="notice error" role="alert">{actionErr}</div>}

    <section className="sources-grid">
      <div className="sources-list-panel">
        <form className="src-register" onSubmit={e => {
          e.preventDefault(); void doUpload() }}>
          <h2 className="panel-title-sm">Register from file</h2>
          <input className="input" type="file" accept=".csv,.tsv,.jsonl,.json,.xlsx,.xls"
            aria-label="Dataset file"
            onChange={e => void chooseUploadFile(e.target.files?.[0])} />
          {parsingWorkbook && <p role="status" className="muted">Reading workbook sheets…</p>}
          {workbookSheets.length > 0 && <>
            <label className="automation-checkbox">
              <input type="checkbox" checked={importAllSheets}
                onChange={event => setImportAllSheets(event.target.checked)} />
              Import all {workbookSheets.length} non-empty sheets as separate datasets
            </label>
            <label className="compute-sheet-select">Sheet to import
              <select className="input" value={selectedSheet} onChange={event => setSelectedSheet(event.target.value)}
                disabled={importAllSheets}>
                {workbookSheets.map(sheet => <option key={sheet.name} value={sheet.name}>{sheet.name}</option>)}
              </select>
            </label>
            <p className="muted">Sheets are converted to CSV in your browser; the original workbook is unchanged.</p>
            {selectedSheet && <pre className="src-transient-body compute-sheet-preview" aria-label="Selected sheet preview">
              {(workbookSheets.find(sheet => sheet.name === selectedSheet)?.csv ?? '').split(/\r?\n/).slice(0, 6).join('\n')}
            </pre>}
          </>}
          <input className="input" placeholder="Name (optional — defaults to filename)"
            value={uploadName} onChange={e => setUploadName(e.target.value)}
            aria-label="Dataset name" />
          <button className="btn primary" type="submit"
            disabled={busy === 'upload' || parsingWorkbook || !uploadFile || (workbookSheets.length > 0 && !selectedSheet && !importAllSheets)}>
            {busy === 'upload' ? 'Uploading…' : importAllSheets ? 'Import selected workbook sheets' : 'Upload dataset'}</button>
        </form>

        <form className="src-register" onSubmit={e => {
          e.preventDefault(); void doLocal() }}>
          <h2 className="panel-title-sm">Register local path</h2>
          <input className="input" placeholder="/abs/path/under/allowed_roots/data.csv"
            value={localPath} onChange={e => setLocalPath(e.target.value)}
            aria-label="Local dataset path" />
          <input className="input" placeholder="Name (optional)"
            value={localName} onChange={e => setLocalName(e.target.value)}
            aria-label="Local dataset name" />
          <button className="btn" type="submit" disabled={busy === 'local'}>
            {busy === 'local' ? 'Registering…' : 'Register path'}</button>
          <p className="muted" style={{ fontSize: 12 }}>
            Path must resolve under the server's compute allowed roots.</p>
        </form>

        {datasets === null && !listErr && <p className="muted">Loading datasets…</p>}
        {datasets !== null && visible.length === 0 && !listErr &&
          <div className="empty-inline"><strong>No datasets yet.</strong>
            <span>Upload a CSV/TSV/JSONL file above — datasets are private to your account.</span></div>}

        <ul className="src-list">
          {visible.map(d => <li key={d.dataset_id}>
            <button type="button"
              className={`src-item ${selected?.dataset_id === d.dataset_id ? 'active' : ''}`}
              onClick={() => select(d)}>
              <span className="src-item-name">{d.name}</span>
              <span className="src-item-meta">
                {d.row_count} rows · {d.format || '—'} · {fmtBytes(d.size_bytes)}
              </span>
              <span className="src-item-status">
                <code style={{ fontSize: 10 }}>{d.dataset_id}</code>
              </span>
            </button>
          </li>)}
        </ul>
      </div>

      <div className="sources-detail-panel">
        {!selected && <div className="empty-inline"><strong>Select a dataset.</strong>
          <span>Inspect its record, then run describe / aggregate / correlate against it.</span></div>}
        {selected && <>
          <div className="src-detail-head">
            <h2 className="panel-title-sm">{selected.name}</h2>
            <span className="badge ok">registered</span>
          </div>
          <dl className="src-meta">
            <dt>dataset_id</dt><dd><code>{selected.dataset_id}</code></dd>
            <dt>owner</dt><dd>{selected.owner_id ?? '—'}</dd>
            <dt>rows</dt><dd>{selected.row_count}</dd>
            <dt>format</dt><dd>{selected.format || '—'}</dd>
            <dt>size</dt><dd>{fmtBytes(selected.size_bytes)}</dd>
            <dt>sha256</dt><dd><code>{shortHash(selected.sha256, 16)}</code></dd>
            <dt>version</dt><dd><code>{shortHash(selected.version, 16)}</code></dd>
            <dt>created</dt><dd>{fmtTime(selected.created_at)}</dd>
          </dl>

          <h3 className="panel-title-sm">Validated data preview</h3>
          {previewLoading && <p className="muted" role="status">Loading rows and validating columns…</p>}
          {previewError && <div className="notice error" role="alert">{previewError}</div>}
          {preview && <>
            <p className="muted" style={{ fontSize: 12 }}>
              Column types and empty-cell counts are checked across all {preview.row_count} rows.
              Showing {preview.rows.length} preview rows{preview.truncated ? ' (sample only)' : ''}.
              {preview.truncated_cells > 0 && ` ${preview.truncated_cells} long cells were truncated during import.`}
            </p>
            <div className="src-actions" style={{ alignItems: 'center' }}>
              <input className="input" type="search" value={previewFilter}
                onChange={event => setPreviewFilter(event.target.value)}
                placeholder="Filter preview rows" aria-label="Filter preview rows" />
              <button type="button" className="btn" onClick={downloadPreviewCsv}>
                Download preview CSV
              </button>
            </div>
            <div className="table-scroll">
              <table className="rb-table">
                <thead><tr>{preview.columns.map((column, index) => (
                  <th key={`${column.name}-${index}`}>
                    {column.name}<br /><small>{column.type} · {column.empty} empty</small>
                  </th>
                ))}</tr></thead>
                <tbody>{filteredPreviewRows.map((row, rowIndex) => (
                  <tr key={rowIndex}>{preview.columns.map((column, columnIndex) => (
                    <td key={`${column.name}-${columnIndex}`}>{row[column.name] ?? ''}</td>
                  ))}</tr>
                ))}</tbody>
              </table>
            </div>
            <h3 className="panel-title-sm">Ask Rama about this dataset</h3>
            <p className="muted" style={{ fontSize: 12 }}>
              Opens Chat with validated column metadata and a bounded row sample. Use Compute operations below for exact whole-dataset statistics.
            </p>
            <textarea className="input" rows={3} value={dataQuestion}
              onChange={event => setDataQuestion(event.target.value)}
              placeholder="Ask a question about this data…" aria-label="Question about dataset" />
            <button type="button" className="btn primary"
              disabled={!dataQuestion.trim() || askingDataQuestion || previewLoading}
              onClick={() => void askAboutDataset()}>
              {askingDataQuestion ? 'Opening Chat…' : 'Ask Rama'}
            </button>
          </>}

          <h3 className="panel-title-sm">Run computation</h3>
          {ops === null && !opsErr && <p className="muted">Loading op catalog…</p>}
          {ops !== null && <>
            <label className="src-vis-row" style={{ display: 'block' }}>
              Operation
              <select className="input" value={op}
                onChange={e => setOp(e.target.value)}
                aria-label="Compute operation" style={{ marginTop: 4 }}>
                {ops.map(o => <option key={o.name} value={o.name}>{o.name}</option>)}
              </select>
              {opInfo?.summary &&
                <span className="muted" style={{ fontSize: 12, display: 'block', marginTop: 4 }}>
                  {opInfo.summary}</span>}
            </label>

            <fieldset style={{ border: 'none', padding: 0, margin: '8px 0' }}>
              <legend className="muted" style={{ fontSize: 12 }}>
                Inputs (rama://dataset/…) — {picked.size}/{maxInputs}
              </legend>
              {(datasets ?? []).map(d => <label key={d.dataset_id}
                className="src-vis-row" style={{ display: 'block' }}>
                <input type="checkbox" checked={picked.has(d.dataset_id)}
                  disabled={!picked.has(d.dataset_id) && picked.size >= maxInputs}
                  onChange={() => togglePick(d.dataset_id)} />
                {' '}{d.name} <code style={{ fontSize: 10 }}>{d.dataset_id}</code>
              </label>)}
              {picked.size === 0 &&
                <p className="muted" style={{ fontSize: 12 }}>
                  No inputs selected — pick at least one dataset.</p>}
            </fieldset>

            {op === 'aggregate' && <>
              <input className="input" placeholder="group_by columns, comma-separated (e.g. region,year)"
                value={groupBy} onChange={e => setGroupBy(e.target.value)}
                aria-label="Group by columns" />
              <textarea className="input" rows={3}
                placeholder='metrics JSON: {"amount": ["sum","mean"], "qty": ["count","min","max"]}'
                value={metricsJson} onChange={e => setMetricsJson(e.target.value)}
                aria-label="Aggregate metrics JSON" />
            </>}
            {op === 'correlate' && <>
              <select className="input" value={method}
                onChange={e => setMethod(e.target.value)}
                aria-label="Correlation method">
                <option value="pearson">pearson</option>
                <option value="spearman">spearman</option>
              </select>
              <input className="input"
                placeholder="columns to restrict auto-pairing (comma-separated, optional)"
                value={columns} onChange={e => setColumns(e.target.value)}
                aria-label="Correlate columns" />
              <textarea className="input" rows={3}
                placeholder={'Explicit pairs, one per line: "colA,colB" (optional — default: all numeric pairs)'}
                value={pairs} onChange={e => setPairs(e.target.value)}
                aria-label="Correlation pairs" />
            </>}
            {op === 'describe' &&
              <p className="muted" style={{ fontSize: 12 }}>
                describe takes no arguments — it profiles every input table.</p>}

            <div className="src-actions">
              <button className="btn primary"
                disabled={busy === 'run' || runPhase.kind === 'submitting' ||
                  runPhase.kind === 'queued' || picked.size === 0}
                onClick={() => void doRun()}>
                {runPhase.kind === 'submitting' ? 'Submitting…'
                  : runPhase.kind === 'queued' ? 'Run queued…' : 'Run'}</button>
              <button className="btn" disabled={busy === 'run'}
                onClick={() => void doRun(selected)}>
                Run on this dataset</button>
            </div>
          </>}

          {runPhase.kind === 'queued' && <div className="notice" role="status">
            <strong>Queued.</strong> Compute job accepted by the durable job
            runtime{runPhase.jobId ? <> (<code>{runPhase.jobId}</code>)</> : null}
            {' '}— status: <strong>{runPhase.status}</strong>.
            {pollNote && <> {pollNote}</>}
          </div>}
          {runPhase.kind === 'submitting' &&
            <p className="muted">Submitting computation…</p>}
          {runPhase.kind === 'error' &&
            <div className="notice error" role="alert">{runPhase.message}</div>}
          {runPhase.kind === 'done' &&
            <ResultView result={runPhase.result} />}

          <h3 className="panel-title-sm" style={{ marginTop: 16 }}>
            Load a previous run</h3>
          <div className="src-actions" style={{ alignItems: 'center' }}>
            <input className="input" placeholder="result_id (cmp_…)"
              value={resultIdInput}
              onChange={e => setResultIdInput(e.target.value)}
              aria-label="Result id" style={{ maxWidth: 320 }} />
            <button className="btn" disabled={busy === 'fetch'}
              onClick={() => void doFetchRun()}>
              {busy === 'fetch' ? 'Loading…' : 'Fetch result'}</button>
          </div>
          <p className="muted" style={{ fontSize: 12 }}>
            Runs are owner-scoped artifacts — only results you submitted
            (or legacy unowned artifacts) are fetchable.</p>
        </>}
      </div>
    </section>
  </div>
}

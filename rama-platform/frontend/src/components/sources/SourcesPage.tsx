import { useCallback, useEffect, useMemo, useState } from 'react'
import { intakeSources, library, type IntakeSource, type IntakeSnapshot,
         type IntakeActionResult } from '../../lib/intake/intake'
import type { ApiErrorKind } from '../../lib/api/result'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import { parseRoute } from '../../lib/navigation/routes'
import LibraryPanel from './LibraryPanel'

// FE-03.1 — Sources & Library: first real user-facing intake slice.
// All state is backend truth via the intakeSources ApiResult boundary.
// Browse/inspect are transient probes (never persisted); capture,
// import and index are separate durable actions shown in lifecycle
// order. Queued indexing is NEVER displayed as completed.

const NONTERMINAL = new Set(['captured', 'imported', 'queued',
  'running', 'processing', 'indexing', 'parsing'])
const SOURCE_BUSY = new Set(['queued', 'running', 'processing', 'indexing', 'parsing'])
const PHASE_IDX: Record<string, number> = {
  registered: 0, captured: 1, imported: 2, indexed: 3,
}
const NEXT_STEP: Record<string, string> = {
  registered: 'Next: capture a snapshot to version this source.',
  captured: 'Next: import the latest snapshot into a collection.',
  imported: 'Next: index the imported document for retrieval.',
  indexed: 'Indexed — searchable in its collection.',
  failed: 'The last step failed — check the error, then retry or capture again.',
}
const IMPORT_KEY = 'rama.intake.importCollection'

function errText(kind: ApiErrorKind | undefined, fallback: string): string {
  switch (kind) {
    case 'unauthorized': return 'Your session expired — sign in again.'
    case 'forbidden': return 'You do not have permission for this action.'
    case 'not_found': return 'This capability is not available (feature off or source not found).'
    case 'validation': return fallback
    case 'network': return 'Network problem — check your connection and retry.'
    default: return 'The server could not complete the request.'
  }
}

function statusBadge(status: string | undefined) {
  const s = status ?? 'unknown'
  const cls = s === 'failed' ? 'error'
    : s === 'indexed' || s === 'ready' || s === 'complete' ? 'success'
    : NONTERMINAL.has(s) || s === 'proposed' ? 'warning' : 'info'
  return <span className={`badge ${cls}`}>{s}</span>
}

function phaseIndex(src: IntakeSource | null): number {
  if (!src) return -1
  if (src.phase && src.phase !== 'failed' && src.phase in PHASE_IDX)
    return PHASE_IDX[src.phase]
  if (src.document_id)
    return src.status === 'indexed' || src.status === 'ready' ? 3 : 2
  return (src.snapshot_count ?? 0) > 0 || src.status === 'captured' ? 1 : 0
}

function lifecycleSteps(src: IntakeSource | null) {
  const steps = ['registered', 'captured', 'imported', 'indexed']
  const cur = phaseIndex(src)
  const failed = src?.status === 'failed' || src?.phase === 'failed'
  return <div className="src-steps">{steps.map((s, i) =>
    <span key={s} className={`src-step ${i <= cur ? 'done' : ''} ${failed && i === cur ? 'fail' : ''}`}>{s}</span>)}
  </div>
}

function nextStepText(src: IntakeSource): string {
  if (SOURCE_BUSY.has(String(src.status)) || NONTERMINAL.has(String(src.status)))
    return 'Lifecycle action in progress — this page updates automatically.'
  const phase = src.phase ?? (src.status === 'failed' ? 'failed'
    : phaseIndex(src) === 3 ? 'indexed' : phaseIndex(src) === 2 ? 'imported'
    : phaseIndex(src) === 1 ? 'captured' : 'registered')
  return NEXT_STEP[phase] ?? ''
}

/** Short imperative label for the aggregate "what needs attention" queue. */
function nextActionLabel(src: IntakeSource): string {
  if (src.status === 'failed' || src.phase === 'failed') return 'retry'
  const phase = src.phase ?? (phaseIndex(src) === 3 ? 'indexed'
    : phaseIndex(src) === 2 ? 'imported' : phaseIndex(src) === 1 ? 'captured'
    : 'registered')
  return { registered: 'capture', captured: 'import', imported: 'index',
           indexed: '' }[phase] ?? ''
}

/** Formatted view of a transient browse/inspect probe — the honest
 *  fields first, raw JSON behind a disclosure. */
function TransientResult({ label, res }: { label: string; res: IntakeActionResult }) {
  const r = res as Record<string, unknown>
  const fetchInfo = r.fetch as Record<string, unknown> | undefined
  const extraction = r.extraction as Record<string, unknown> | undefined
  const warnings = Array.isArray(r.warnings) ? r.warnings as string[] : []
  const text = typeof r.text === 'string' ? r.text : ''
  return <div className="src-transient">
    <strong>{label} — transient, not saved</strong>{' '}
    {typeof r.ok === 'boolean' &&
      <span className={`badge ${r.ok ? 'success' : 'error'}`}>{r.ok ? 'ok' : 'failed'}</span>}
    {r.status != null && <span className="badge info">{String(r.status)}</span>}
    {r.detail != null && <div className="muted" style={{ marginTop: 6 }}>{String(r.detail)}</div>}
    {fetchInfo && <dl className="src-meta">
      {fetchInfo.status_code != null && <><dt>HTTP</dt><dd>{String(fetchInfo.status_code)}</dd></>}
      {fetchInfo.final_url != null && <><dt>Final URL</dt><dd className="mono">{String(fetchInfo.final_url)}</dd></>}
      {Array.isArray(fetchInfo.redirect_chain) && fetchInfo.redirect_chain.length > 0 &&
        <><dt>Redirects</dt><dd>{(fetchInfo.redirect_chain as unknown[]).length}</dd></>}
      {fetchInfo.mime != null && <><dt>MIME</dt><dd>{String(fetchInfo.mime)}</dd></>}
    </dl>}
    {extraction && <dl className="src-meta">
      {extraction.parser_kind != null && <><dt>Parser</dt><dd>{String(extraction.parser_kind)}</dd></>}
      {extraction.section_count != null && <><dt>Sections</dt><dd>{String(extraction.section_count)}</dd></>}
      {extraction.page_count != null && <><dt>Pages</dt><dd>{String(extraction.page_count)}</dd></>}
      {extraction.record_count != null && <><dt>Records</dt><dd>{String(extraction.record_count)}</dd></>}
      {Array.isArray(extraction.fields) && (extraction.fields as unknown[]).length > 0 &&
        <><dt>Fields</dt><dd>{(extraction.fields as unknown[]).slice(0, 12).map(String).join(', ')}</dd></>}
    </dl>}
    {warnings.map((w, i) => <div key={i} className="form-error" style={{ marginTop: 4 }}>{w}</div>)}
    {text && <pre className="src-transient-body">{text.slice(0, 1500)}{text.length > 1500 ? '…' : ''}</pre>}
    <details className="src-raw">
      <summary className="muted" style={{ cursor: 'pointer', fontSize: 12 }}>Raw response</summary>
      <pre className="src-transient-body">{JSON.stringify(res, null, 2).slice(0, 4000)}</pre>
    </details>
  </div>
}

export default function SourcesPage() {
  const a = useAppActions()
  const [standaloneDocumentId, setStandaloneDocumentId] = useState(
    () => parseRoute(window.location.pathname)?.sourceDocumentId ?? null,
  )
  const [tab, setTab] = useState<'sources' | 'library'>('library')
  const [activeCol, setActiveCol] = useState<string | null>(null)
  const [libFocusTick, setLibFocusTick] = useState(0)

  const [sources, setSources] = useState<IntakeSource[] | null>(null)
  const [listErr, setListErr] = useState<{ kind?: ApiErrorKind; msg: string } | null>(null)
  const [filter, setFilter] = useState('')
  const [showArchived, setShowArchived] = useState(false)
  const [selected, setSelected] = useState<IntakeSource | null>(null)
  const [snapshots, setSnapshots] = useState<IntakeSnapshot[]>([])
  const [detailErr, setDetailErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [actionErr, setActionErr] = useState<string | null>(null)
  const [transient, setTransient] = useState<{ label: string; res: IntakeActionResult } | null>(null)
  const [collections, setCollections] = useState<{ collection_id: string; name?: string;
    description?: string; documents?: number; chunks?: number }[] | null>(null)
  const [importTarget, setImportTargetState] = useState<string>(() => {
    try { return localStorage.getItem(IMPORT_KEY) ?? '' } catch { return '' }
  })
  const setImportTarget = useCallback((v: string) => {
    setImportTargetState(v)
    try { localStorage.setItem(IMPORT_KEY, v) } catch { /* private mode */ }
  }, [])
  const [regName, setRegName] = useState('')
  const [regUri, setRegUri] = useState('')
  const [regVis] = useState<'private'>('private')
  const [regErr, setRegErr] = useState<string | null>(null)
  const [renaming, setRenaming] = useState(false)
  const [renameVal, setRenameVal] = useState('')
  const [newColName, setNewColName] = useState('')
  const [newColOpen, setNewColOpen] = useState(false)
  const [comparing, setComparing] = useState(false)
  const [cmpSel, setCmpSel] = useState<string[]>([])
  const [cmpBusy, setCmpBusy] = useState(false)
  const [cmpErr, setCmpErr] = useState<string | null>(null)
  const [cmpRes, setCmpRes] = useState<{ a: IntakeSnapshot; b: IntakeSnapshot;
    wa: number; wb: number; onlyA: number; onlyB: number } | null>(null)
  const [snapView, setSnapView] = useState<{ snap: IntakeSnapshot;
    res: IntakeActionResult | null; loading: boolean; err: string | null } | null>(null)

  useEffect(() => {
    const syncDocumentRoute = () => {
      setStandaloneDocumentId(parseRoute(window.location.pathname)?.sourceDocumentId ?? null)
    }
    window.addEventListener('popstate', syncDocumentRoute)
    return () => window.removeEventListener('popstate', syncDocumentRoute)
  }, [])

  const load = useCallback(async (q?: string) => {
    setListErr(null)
    const res = await intakeSources.list(q ?? filter, showArchived)
    if (res.ok) { setSources(res.value); return true }
    setListErr({ kind: res.kind, msg: errText(res.kind, 'Could not load sources.') })
    return false
  }, [filter, showArchived])

  // Debounced server-side filter — the registry query covers name+uri.
  useEffect(() => {
    const t = setTimeout(() => { void load() }, 300)
    return () => clearTimeout(t)
  }, [filter, showArchived, load])

  const refreshDetail = useCallback(async (id: string) => {
    const [g, sn] = await Promise.all([intakeSources.get(id), intakeSources.snapshots(id)])
    if (g.ok) setSelected(g.value)
    else setDetailErr(errText(g.kind, 'Could not load source details.'))
    if (sn.ok) setSnapshots(sn.value)
  }, [])

  // Event-driven refresh while a source is in a non-terminal lifecycle
  // state: poll the unified activity feed and re-read only when a new
  // v5.intake_source.* event lands for THIS source. When the activity
  // surface is unavailable (flag off / older backend) fall back to the
  // bounded interval refresh. Stops on terminal status, unmount, hidden tab.
  useEffect(() => {
    if (!selected || !NONTERMINAL.has(String(selected.status))) return
    const id = selected.source_id
    const subject = `v5_intake_source:${id}`
    let lastTs = ''
    let feedDown = false
    const tick = async () => {
      if (document.visibilityState === 'hidden') return
      if (feedDown) { void refreshDetail(id); return }
      const r = await intakeSources.activity({ limit: 50, source: 'domain_event' })
      if (!r.ok) { feedDown = true; void refreshDetail(id); return }
      const items = ((r.value as { items?: { subject?: string; ts?: string }[] })
        .items ?? [])
      const hit = items.find(i => i.subject === subject && (i.ts ?? '') > lastTs)
      if (hit) {
        lastTs = hit.ts ?? lastTs
        void refreshDetail(id)
      } else if (!lastTs && items.length) {
        lastTs = items[0]?.ts ?? ''
      }
    }
    void tick()
    const t = setInterval(() => { void tick() }, 5000)
    return () => clearInterval(t)
  }, [selected?.source_id, selected?.status, refreshDetail])
  useEffect(() => {
    if (!collections) void intakeSources.collections().then(r => {
      if (r.ok) setCollections(r.value)
    })
  }, [collections])
  // A remembered import target that no longer exists is ignored (the
  // stored key is left alone — the collection may come back).
  const effectiveImportTarget = collections && importTarget &&
    !collections.some(c => c.collection_id === importTarget) ? '' : importTarget

  const run = useCallback(async (key: string, fn: () => Promise<
      { ok: boolean; kind?: ApiErrorKind; value?: unknown;
        error?: { kind: ApiErrorKind } }>, okMsg: string) => {
    setBusy(key); setNotice(null)
    try {
      const res = await fn()
      if (res.ok) { setNotice(okMsg); setActionErr(null); await load() }
      else { setActionErr(errText(res.kind, 'The action failed.')); setNotice(null) }
    } finally { setBusy(null) }
  }, [load])

  const select = useCallback(async (s: IntakeSource) => {
    setSelected(s); setDetailErr(null); setTransient(null); setNotice(null)
    setSnapshots([]); setSnapView(null); setRenaming(false)
    setComparing(false); setCmpSel([]); setCmpRes(null); setCmpErr(null)
    await refreshDetail(s.source_id)
  }, [refreshDetail])

  const refreshAll = async () => {
    setBusy('refresh')
    try {
      await load()
      if (selected) await refreshDetail(selected.source_id)
      const cols = await intakeSources.collections()
      if (cols.ok) setCollections(cols.value)
      // Remounts LibraryPanel so its collections/documents reload too.
      setLibFocusTick(t => t + 1)
    } finally { setBusy(null) }
  }

  const doRegister = async () => {
    setRegErr(null)
    const uri = regUri.trim()
    if (!uri) { setRegErr('Enter a URL to register.'); return }
    if (!/^https?:\/\//i.test(uri)) { setRegErr('Only http(s) URLs can be registered in this slice.'); return }
    setBusy('register')
    const res = await intakeSources.register({ kind: 'url', uri,
      name: regName.trim() || undefined, visibility: regVis })
    setBusy(null)
    if (!res.ok) { setRegErr(errText(res.kind, 'Registration failed.')); return }
    setRegUri(''); setRegName('')
    setNotice(`Source “${res.value.name}” registered.`)
    await load()
    if (res.value.source_id) await select(res.value)
  }

  const doCreateCollection = async () => {
    const name = newColName.trim()
    if (!name) return
    setBusy('newcol')
    const res = await library.createCollection(name)
    setBusy(null)
    if (!res.ok) { setActionErr(errText(res.kind, 'Could not create collection.')); return }
    setActionErr(null); setNewColName(''); setNewColOpen(false)
    setNotice(`Collection “${name}” created.`)
    const cols = await intakeSources.collections()
    if (cols.ok) {
      setCollections(cols.value)
      const created = cols.value.find(c => c.name === name)
      if (created) setImportTarget(created.collection_id)
    }
  }

  const doRename = async () => {
    if (!selected) return
    const name = renameVal.trim()
    if (!name) { setActionErr('Name cannot be empty.'); return }
    setBusy('rename')
    const res = await intakeSources.rename(selected.source_id, name)
    setBusy(null)
    if (!res.ok) { setActionErr(errText(res.kind, 'Rename failed.')); return }
    setActionErr(null); setRenaming(false)
    setNotice('Source renamed.')
    setSelected(res.value)
    await load()
  }

  const viewSnapshot = async (sn: IntakeSnapshot) => {
    if (!selected) return
    setSnapView({ snap: sn, res: null, loading: true, err: null })
    const r = await intakeSources.content(selected.source_id,
      { snapshot_id: sn.snapshot_id, max_chars: 50000 })
    if (r.ok) setSnapView({ snap: sn, res: r.value, loading: false, err: null })
    else setSnapView({ snap: sn, res: null, loading: false,
      err: errText(r.kind, 'Could not load snapshot content.') })
  }

  const toggleCmp = (id: string) => setCmpSel(s =>
    s.includes(id) ? s.filter(x => x !== id)
      : s.length < 2 ? [...s, id] : [s[1], id])

  /** Rough line-multiset diff between two captured snapshots — honest
   *  about being approximate (reordered/duplicate lines counted by
   *  multiplicity, not position). */
  const runCompare = async () => {
    if (!selected || cmpSel.length !== 2) return
    setCmpBusy(true); setCmpErr(null); setCmpRes(null)
    const [sa, sb] = cmpSel
    const [ra, rb] = await Promise.all([
      intakeSources.content(selected.source_id,
        { snapshot_id: sa, max_chars: 100000 }),
      intakeSources.content(selected.source_id,
        { snapshot_id: sb, max_chars: 100000 }),
    ])
    setCmpBusy(false)
    if (!ra.ok || !rb.ok) {
      setCmpErr('Could not load one or both snapshots.')
      return
    }
    const ta = String((ra.value as { text?: string }).text ?? '')
    const tb = String((rb.value as { text?: string }).text ?? '')
    const lines = (t: string) => t.split('\n')
    const countLines = (arr: string[]) => {
      const m = new Map<string, number>()
      for (const l of arr) m.set(l, (m.get(l) ?? 0) + 1)
      return m
    }
    const ma = countLines(lines(ta)), mb = countLines(lines(tb))
    let onlyA = 0, onlyB = 0
    for (const [l, c] of ma) onlyA += Math.max(0, c - (mb.get(l) ?? 0))
    for (const [l, c] of mb) onlyB += Math.max(0, c - (ma.get(l) ?? 0))
    const words = (t: string) => (t.trim() ? t.trim().split(/\s+/).length : 0)
    const saRec = snapshots.find(s => s.snapshot_id === sa)
    const sbRec = snapshots.find(s => s.snapshot_id === sb)
    if (saRec && sbRec)
      setCmpRes({ a: saRec, b: sbRec, wa: words(ta), wb: words(tb),
                  onlyA, onlyB })
  }

  /** Latest snapshot hash vs target-collection document sha256 — warns
   *  BEFORE import instead of failing on the backend's dedupe 409. */
  const duplicateDocName = async (): Promise<string | null> => {
    const hash = snapshots[0]?.content_hash
    if (!hash || !effectiveImportTarget) return null
    const dr = await library.allDocuments()
    if (!dr.ok) return null
    const hit = (dr.value as unknown as
      { collection_id?: string; sha256?: string; name?: string }[])
      .find(d => d.collection_id === effectiveImportTarget && d.sha256 === hash)
    return hit?.name ?? null
  }

  const doImport = () => {
    void (async () => {
      const dup = await duplicateDocName()
      const runImport = () => act('import', 'Import',
        () => intakeSources.importSource(selected!.source_id, effectiveImportTarget),
        'Imported into collection.')
      if (dup) {
        a.requestConfirm({
          title: 'Identical content already indexed',
          detail: `“${dup}” in the target collection has the same content ` +
            'hash — the backend will reject a duplicate import. Import anyway?',
          confirmLabel: 'Import anyway',
          run: runImport,
        })
      } else runImport()
    })()
  }

  const act = (key: string, label: string, fn: () => Promise<
      { ok: boolean; kind?: ApiErrorKind; value?: unknown;
        error?: { kind: ApiErrorKind } }>, okMsg: string) => {
    void run(key, fn, okMsg).then(() => { if (selected) void refreshDetail(selected.source_id) })
  }

  const canImport = (selected?.snapshot_count ?? 0) > 0 && !!effectiveImportTarget
  const indexState = selected?.document_id
    ? (selected.status === 'indexed' || selected.status === 'ready' ? 'indexed'
       : selected.last_error ? 'failed' : 'imported')
    : null

  // Aggregate health + next-action queue across ALL sources — the page
  // answers "what needs attention?" without opening each one.
  const health = useMemo(() => {
    const rows = sources ?? []
    const out = { total: rows.length, indexed: 0, busy: 0, failed: 0 }
    const attention: { src: IntakeSource; action: string }[] = []
    for (const s of rows) {
      const phase = s.phase ?? (s.status === 'failed' ? 'failed'
        : phaseIndex(s) === 3 ? 'indexed' : phaseIndex(s) === 2 ? 'imported'
        : phaseIndex(s) === 1 ? 'captured' : 'registered')
      if (phase === 'indexed') out.indexed++
      else if (phase === 'failed' || s.status === 'failed') out.failed++
      else if (NONTERMINAL.has(String(s.status)) || SOURCE_BUSY.has(String(s.status))) out.busy++
      const action = nextActionLabel(s)
      if (action) attention.push({ src: s, action })
    }
    attention.sort((x, y) => (x.src.created_at ?? '').localeCompare(y.src.created_at ?? ''))
    return { ...out, attention: attention.slice(0, 5) }
  }, [sources])

  if (standaloneDocumentId) {
    return <LibraryPanel standaloneDocumentId={standaloneDocumentId} />
  }

  return <div className="page sources-page">
    <header className="page-header-row">
      <div>
        <span className="eyebrow">Rama</span>
        <h1 className="page-title">Rama library</h1>
        <p className="page-sub">Register public URLs, capture versioned snapshots, import them into a
          collection and index for retrieval. Lifecycle state always comes from the backend.</p>
      </div>
      <button className="btn" onClick={() => void refreshAll()} disabled={busy === 'refresh'}>
        {busy === 'refresh' ? 'Refreshing…' : 'Refresh'}</button>
    </header>

    {listErr && <div className="notice error" role="alert">
      {listErr.msg}{' '}
      <button className="text-button" onClick={() => void load()}>Retry</button>
    </div>}
    {notice && <div className="notice" role="status">{notice}</div>}

    <div className="src-tabs" role="tablist">
      <button role="tab" aria-selected={tab === 'sources'}
        className={tab === 'sources' ? 'active' : ''}
        onClick={() => setTab('sources')}>Sources</button>
      <button role="tab" aria-selected={tab === 'library'}
        className={tab === 'library' ? 'active' : ''}
        onClick={() => setTab('library')}>Library</button>
    </div>

    {tab === 'library' && <LibraryPanel key={libFocusTick} focusCol={activeCol} />}

    {tab === 'sources' && health.total > 0 && <div className="src-health">
      <span className="badge success">{health.indexed} indexed</span>
      <span className="badge warning">{health.busy} in progress</span>
      <span className="badge error">{health.failed} failed</span>
      <span className="muted" style={{ fontSize: 12 }}>{health.total} sources</span>
      {health.attention.length > 0 && <span className="src-attention">
        <span className="muted" style={{ fontSize: 12 }}>Up next:</span>
        {health.attention.map(({ src, action }) =>
          <button key={src.source_id} className="text-button"
            onClick={() => void select(src)}>
            {src.name} → {action}</button>)}
        {health.attention.length === 5 && <span className="muted" style={{ fontSize: 12 }}>…</span>}
      </span>}
    </div>}

    {tab === 'sources' && <section className="sources-grid">
      <div className="sources-list-panel">
        <form className="src-register" onSubmit={e => { e.preventDefault(); void doRegister() }}>
          <h2 className="panel-title-sm">Register a public URL</h2>
          <input className="input" placeholder="https://example.com/article"
            value={regUri} onChange={e => setRegUri(e.target.value)}
            aria-label="Source URL" inputMode="url" />
          <input className="input" placeholder="Name (optional)"
            value={regName} onChange={e => setRegName(e.target.value)}
            aria-label="Source name" />
          <div className="src-vis-row">
            <span className="badge info">Private</span>
            <span className="muted" style={{ fontSize: 12 }}>Workspace sharing is not yet
              backed by membership authorization — sources stay private.</span>
          </div>
          {regErr && <p className="form-error">{regErr}</p>}
          <button className="btn primary" type="submit" disabled={busy === 'register'}>
            {busy === 'register' ? 'Registering…' : 'Register source'}</button>
          <label className="btn" style={{ textAlign: 'center' }}>
            {busy === 'upload' ? 'Uploading…' : 'Upload file'}
            <input type="file" hidden aria-label="Upload source file"
              onChange={async e => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (!f) return
                setBusy('upload'); setRegErr(null)
                const res = await intakeSources.upload(f, { visibility: regVis })
                setBusy(null)
                if (!res.ok) { setRegErr(errText(res.kind, 'Upload failed.')); return }
                setNotice(`Uploaded ${f.name} — source registered.`)
                await load()
                if (res.value.source_id) await select(res.value)
              }} />
          </label>
        </form>

        <div className="src-filter-row">
          <input className="input" placeholder="Filter sources…"
            value={filter} onChange={e => setFilter(e.target.value)}
            aria-label="Filter sources" />
          <label className="muted" style={{ fontSize: 12, display: 'flex',
            gap: 6, alignItems: 'center', marginTop: 6 }}>
            <input type="checkbox" checked={showArchived}
              onChange={e => setShowArchived(e.target.checked)} />
            Show archived</label>
        </div>

        {sources === null && !listErr && <p className="muted">Loading sources…</p>}
        {sources !== null && sources.length === 0 && !listErr &&
          <div className="empty-inline"><strong>No sources yet.</strong>
            <span>{filter.trim() ? 'No sources match this filter.'
              : 'Register a public URL above to start building your library.'}</span></div>}

        <ul className="src-list">
          {(sources ?? []).map(s => <li key={s.source_id}>
            <button type="button"
              className={`src-item ${selected?.source_id === s.source_id ? 'active' : ''}`}
              onClick={() => void select(s)}>
              <span className="src-item-name">{s.name}</span>
              <span className="src-item-meta">{s.kind} · {s.visibility ?? 'private'} · v{s.version ?? 0}</span>
              <span className="src-item-status">{statusBadge(s.status)}</span>
            </button>
          </li>)}
        </ul>
      </div>

      <div className="sources-detail-panel">
        {!selected && <div className="empty-inline"><strong>Select a source.</strong>
          <span>Details, snapshots and lifecycle actions appear here.</span></div>}
        {selected && <>
          <div className="src-detail-head">
            {renaming
              ? <span className="src-rename">
                  <input className="input" value={renameVal} autoFocus
                    onChange={e => setRenameVal(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter') void doRename()
                      if (e.key === 'Escape') setRenaming(false)
                    }}
                    aria-label="Source name" />
                  <button className="btn primary" onClick={() => void doRename()}
                    disabled={busy === 'rename'}>Save</button>
                  <button className="btn" onClick={() => setRenaming(false)}>Cancel</button>
                </span>
              : <>
                  <h2 className="panel-title-sm">{selected.name}</h2>
                  <button className="text-button" onClick={() => {
                    setRenameVal(selected.name); setRenaming(true)
                  }}>Rename</button>
                </>}
            {statusBadge(selected.status)}
          </div>
          <dl className="src-meta">
            <dt>URI</dt><dd className="mono">{selected.uri}</dd>
            <dt>Kind</dt><dd>{selected.kind}</dd>
            <dt>Visibility</dt><dd>{selected.visibility ?? 'private'}</dd>
            <dt>Version</dt><dd>v{selected.version ?? 0} · {selected.snapshot_count ?? 0} snapshot(s)</dd>
            {selected.document_id && <><dt>Document</dt><dd className="mono">{selected.document_id}</dd></>}
            {selected.collection_id && <><dt>Collection</dt><dd className="mono">{selected.collection_id}</dd></>}
            {selected.last_error && <><dt>Last error</dt><dd className="form-error">{selected.last_error}</dd></>}
            {selected.created_at && <><dt>Created</dt><dd>{new Date(selected.created_at).toLocaleString()}</dd></>}
          </dl>
          {selected.document_id && selected.collection_id &&
            <button className="btn" onClick={() => {
              setTab('library'); setActiveCol(selected.collection_id!); setLibFocusTick(t => t + 1)
            }}>Open imported document in Library</button>}
          {lifecycleSteps(selected)}
          <p className="muted" style={{ fontSize: 12, margin: '0 0 10px' }}>{nextStepText(selected)}</p>
          {detailErr && <p className="form-error">{detailErr}</p>}
          {actionErr && <p className="form-error" role="alert">{actionErr}</p>}

          {transient && <TransientResult label={transient.label} res={transient.res} />}

          <div className="src-actions">
            <button className="btn" disabled={!!busy}
              onClick={() => { setBusy('browse'); setTransient(null)
                void intakeSources.browse(selected.source_id).then(r => {
                  setBusy(null)
                  if (r.ok) setTransient({ label: 'Browse', res: r.value })
                  else setNotice(errText(r.kind, 'Browse failed.'))
                }) }}>
              {busy === 'browse' ? 'Probing…' : 'Browse (transient)'}</button>
            <button className="btn" disabled={!!busy}
              onClick={() => { setBusy('inspect'); setTransient(null)
                void intakeSources.inspect(selected.source_id).then(r => {
                  setBusy(null)
                  if (r.ok) setTransient({ label: 'Inspect', res: r.value })
                  else setNotice(errText(r.kind, 'Inspect failed.'))
                }) }}>
              {busy === 'inspect' ? 'Inspecting…' : 'Inspect (transient)'}</button>
            <button className="btn" disabled={!!busy}
              onClick={() => act('capture', 'Capture',
                () => intakeSources.capture(selected.source_id),
                (selected.version ?? 0) > 0
                  ? 'New snapshot captured — version bumped.'
                  : 'Snapshot captured.')}>
              {busy === 'capture' ? 'Capturing…'
                : (selected.version ?? 0) > 0 ? 'Capture new snapshot' : 'Capture snapshot'}</button>
          </div>

          <div className="src-actions">
            {newColOpen
              ? <span className="src-rename">
                  <input className="input" placeholder="Collection name" autoFocus
                    value={newColName} onChange={e => setNewColName(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter') void doCreateCollection()
                      if (e.key === 'Escape') setNewColOpen(false)
                    }}
                    aria-label="New collection name" />
                  <button className="btn primary" onClick={() => void doCreateCollection()}
                    disabled={busy === 'newcol' || !newColName.trim()}>
                    {busy === 'newcol' ? 'Creating…' : 'Create'}</button>
                  <button className="btn" onClick={() => setNewColOpen(false)}>Cancel</button>
                </span>
              : <button className="btn" onClick={() => setNewColOpen(true)}
                  title="Create a collection without leaving this page">+ Collection</button>}
            <select className="input" value={effectiveImportTarget}
              onChange={e => setImportTarget(e.target.value)}
              aria-label="Import collection">
              <option value="">Import into collection…</option>
              {(collections ?? []).map(c =>
                <option key={c.collection_id} value={c.collection_id}>
                  {c.name ?? c.collection_id}
                  {typeof c.documents === 'number'
                    ? ` — ${c.documents} doc${c.documents === 1 ? '' : 's'}` : ''}
                </option>)}
            </select>
            <button className="btn" disabled={!!busy || !canImport}
              onClick={doImport}>
              {busy === 'import' ? 'Importing…' : 'Import'}</button>
            <button className="btn" disabled={!!busy || !selected.document_id || indexState === 'indexed'}
              onClick={() => act('index', 'Index',
                () => intakeSources.index(selected.source_id),
                'Index request sent — status below reflects backend truth.')}>
              {busy === 'index' ? 'Indexing…' : indexState === 'failed' ? 'Retry index' : 'Index'}</button>
          </div>
          {indexState === 'indexed' && <p className="muted">Document indexed — searchable in its collection.</p>}
          {indexState === 'imported' && <p className="muted">Imported — not yet indexed.</p>}
          {selected.document_id && selected.status !== 'indexed' && selected.status !== 'ready' &&
            !selected.last_error && <p className="muted">Index state: {selected.status} — refresh to update.</p>}

          <div className="src-actions">
            <button className="btn" disabled={!!busy}
              onClick={() => act('archive', 'Archive',
                () => intakeSources.archive(selected.source_id,
                  selected.status !== 'archived'),
                selected.status === 'archived'
                  ? 'Source restored.' : 'Source archived — hidden from the list.')}>
              {busy === 'archive' ? 'Working…'
                : selected.status === 'archived' ? 'Restore source' : 'Archive source'}</button>
            <button className="btn" disabled={!!busy ||
              SOURCE_BUSY.has(String(selected.status))}
              onClick={() => {
                a.requestConfirm({
                  title: `Delete “${selected.name}”?`,
                  detail: 'Its snapshots and imported Library document will also be removed. This cannot be undone.',
                  confirmLabel: 'Delete',
                  destructive: true,
                  run: async () => {
                    setBusy('delete'); setActionErr(null)
                    const res = await intakeSources.remove(selected.source_id)
                    setBusy(null)
                    if (!res.ok) { setActionErr(errText(res.kind, 'Delete failed.')); return }
                    setSelected(null); setSnapshots([]); setSnapView(null)
                    setNotice('Source, snapshots and linked document deleted.')
                    await load()
                  },
                })
              }}>Delete source and imported document</button>
            {SOURCE_BUSY.has(String(selected.status)) &&
              <span className="muted" style={{ fontSize: 12 }}>Wait for the current lifecycle action to finish before deleting.</span>}
          </div>

          <div className="src-snap-head">
            <h3 className="panel-title-sm">Snapshots</h3>
            {snapshots.length > 1 && <button className="text-button"
              onClick={() => { setComparing(c => !c); setCmpSel([]); setCmpRes(null); setCmpErr(null) }}>
              {comparing ? 'Done comparing' : 'Compare versions'}</button>}
          </div>
          {snapshots.length === 0 && <p className="muted">No snapshots yet — capture one above.</p>}
          {comparing && <p className="muted" style={{ fontSize: 12 }}>
            Select two snapshots to compare their extracted text.</p>}
          {comparing && cmpSel.length === 2 &&
            <button className="btn" disabled={cmpBusy} onClick={() => void runCompare()}>
              {cmpBusy ? 'Comparing…' : `Compare v${snapshots.find(s => s.snapshot_id === cmpSel[0])?.version} vs v${snapshots.find(s => s.snapshot_id === cmpSel[1])?.version}`}</button>}
          {cmpErr && <p className="form-error">{cmpErr}</p>}
          {cmpRes && <div className="src-transient">
            <strong>v{cmpRes.a.version} → v{cmpRes.b.version}</strong>
            <div className="muted" style={{ marginTop: 6 }}>
              {cmpRes.wa.toLocaleString()} → {cmpRes.wb.toLocaleString()} words ·{' '}
              ~{cmpRes.onlyA} line(s) only in v{cmpRes.a.version} ·{' '}
              ~{cmpRes.onlyB} line(s) only in v{cmpRes.b.version}
            </div>
            <p className="muted" style={{ fontSize: 11, marginTop: 4 }}>
              Approximate line-multiset diff of extracted text — identical
              snapshots show zero on both sides.</p>
          </div>}
          <ul className="src-snap-list">
            {snapshots.map(sn => <li key={sn.snapshot_id} className={cmpSel.includes(sn.snapshot_id) ? 'cmp-sel' : ''}>
              {comparing && <input type="checkbox" checked={cmpSel.includes(sn.snapshot_id)}
                onChange={() => toggleCmp(sn.snapshot_id)}
                aria-label={`Select snapshot v${sn.version} for comparison`} />}
              <span>v{sn.version}</span>
              <span className="mono muted">{sn.content_hash?.slice(0, 12) ?? '—'}</span>
              <span className="muted">{sn.method ?? ''}</span>
              <span className="muted">{sn.fetched_at ? new Date(sn.fetched_at).toLocaleString() : ''}</span>
              <button className="text-button" onClick={() => void viewSnapshot(sn)}>View</button>
            </li>)}
          </ul>
        </>}
      </div>
    </section>}

    {snapView && <div className="lv2-overlay" role="presentation"
      onMouseDown={e => { if (e.target === e.currentTarget) setSnapView(null) }}>
      <div className="lv2-modal" role="dialog" aria-modal="true"
        aria-label={`Snapshot v${snapView.snap.version} content`}>
        <header>
          <div>
            <h2 className="lv2-ser">Snapshot v{snapView.snap.version}</h2>
            <p className="lv2-sub">
              {snapView.snap.method ?? ''}
              {snapView.snap.content_hash ? ` · ${snapView.snap.content_hash.slice(0, 16)}` : ''}
              {snapView.snap.fetched_at ? ` · ${new Date(snapView.snap.fetched_at).toLocaleString()}` : ''}
            </p>
          </div>
          <button className="lv2-x" aria-label="Close" onClick={() => setSnapView(null)}>×</button>
        </header>
        {snapView.loading && <p className="muted">Loading snapshot content…</p>}
        {snapView.err && <p className="form-error">{snapView.err}</p>}
        {snapView.res && (() => {
          const r = snapView.res as IntakeActionResult & { text?: string }
          if (r.text)
            return <pre className="lv2-pre">{r.text}{r.truncated ? '\n\n— truncated —' : ''}</pre>
          return <TransientResult label="Snapshot content" res={snapView.res} />
        })()}
      </div>
    </div>}
  </div>
}

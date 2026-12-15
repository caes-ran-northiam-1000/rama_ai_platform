import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../lib/api/client'
import type { Citation } from '../../types'
import { intakeSources, library } from '../../lib/intake/intake'
import { fetchCompleteMarkdownPreview } from '../../lib/knowledge/markdownPreview'
import { useAppActions, useAppState, useAppSelector } from '../../lib/store/AppStore'
import Icon from '../common/Icon'
import SourceDocumentAction from './SourceDocumentAction'
import SourceDocumentWorkspace from './SourceDocumentWorkspace'

// Library redesign port wired to the real V5 backend: /api/knowledge
// collections+documents (flat list), the v5 intake lifecycle for ALL
// ingestion (URL register → capture → import → index, file upload →
// capture → import → index), document preview, search, reindex. Embeddings
// and index stats are managed in the backend apps, so the panel is a single
// page — files, search, and the per-document detail panel.

type RawCol = { collection_id: string; name?: string; description?: string; owner_id?: string | null; scope?: string }
type RawDoc = { document_id: string; name?: string; filename?: string; kind?: string;
  status?: string; collection_id?: string; created_at?: number | string; size?: number; bytes?: number;
  chunks?: number; sha256?: string; meta?: unknown; ingestion?: string; source?: string }
type Hit = { document_id?: string; document_name?: string; name?: string; text?: string;
  snippet?: string; relevance?: number; collection_id?: string }

const str = (v: unknown) => (v == null ? '' : String(v))
const num = (v: unknown) => { const n = Number(v); return Number.isFinite(n) ? n : 0 }
const fmtSize = (b: number) => !b ? '' : b < 1048576 ? `${Math.round(b / 1024)} KB` : `${(b / 1048576).toFixed(1)} MB`
const fmtDate = (t?: number | string | null) => {
  if (t == null || t === '') return '—'
  const d = new Date(typeof t === 'number' && t < 1e12 ? t * 1000 : t)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}
const escRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

interface DDoc {
  id: string; name: string; kind: string; size: number; col: string
  stage: number; state: 'ok' | 'busy' | 'fail'; err?: string
  passages: number; added: string; url?: string; sourceId?: string; snapshotId?: string
  readOnly?: boolean
}
const KIND_LABEL: Record<string, string> = { pdf: 'PDF', docx: 'Word document', xlsx: 'Spreadsheet',
  csv: 'Spreadsheet', txt: 'Text', md: 'Text', py: 'Code', ts: 'Code', js: 'Code' }
const kindOf = (n: string) => { const ext = n.split('.').pop()?.toLowerCase() ?? ''
  return KIND_LABEL[ext] ?? (ext ? ext.toUpperCase() + ' file' : 'Document') }
const isMarkdownRecord = (d: DDoc) => d.state !== 'busy' && /\.md$/i.test(d.name)
const isEditableTextDocument = (d: DDoc) => d.state === 'ok' && Boolean(d.sourceId)
  && /\.(txt|md|markdown|rst|py|pyi|js|jsx|mjs|cjs|ts|tsx|java|c|h|cc|cpp|hpp|go|rs|sh|bash|zsh|sql|ya?ml|toml|xml|css|scss|ini|conf|log)$/i.test(d.name)
const isEditableRecord = (d: DDoc) => !d.readOnly
  && (isMarkdownRecord(d) || isEditableTextDocument(d))

function recordOf(value: unknown): Record<string, unknown> | null {
  if (typeof value === 'string') {
    try {
      const parsed: unknown = JSON.parse(value)
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
        ? parsed as Record<string, unknown> : null
    } catch { return null }
  }
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : null
}

function toDoc(d: RawDoc): DDoc {
  const name = str(d.name ?? d.filename ?? 'untitled')
  const status = str(d.status ?? 'processing')
  const stage = status === 'ready' || status === 'indexed' ? 4 : 3
  const meta = recordOf(d.meta)
  return {
    id: str(d.document_id), name, kind: str(d.kind) || kindOf(name),
    size: num(d.size ?? d.bytes), col: str(d.collection_id),
    stage,
    state: status === 'failed' || status === 'error' ? 'fail'
      : status === 'ready' || status === 'indexed' ? 'ok' : 'busy',
    err: status === 'failed' || status === 'error' ? `Ingestion ${status}` : undefined,
    passages: num(d.chunks), added: fmtDate(d.created_at),
    sourceId: typeof meta?.v5_source_id === 'string' ? meta.v5_source_id : undefined,
    snapshotId: typeof meta?.v5_snapshot_id === 'string' ? meta.v5_snapshot_id : undefined,
    readOnly: d.source === 'canonical',
  }
}

const label = (d: DDoc): [string, string, string] => {
  if (d.state === 'fail') return ['Failed at indexing', d.err ?? '', 'fail']
  if (d.state === 'busy') return ['Indexing', 'Not searchable yet', 'busy']
  return ['Indexed', '', 'ok']
}
const sub = (d: DDoc) => `${d.kind}${d.size ? ', ' + fmtSize(d.size) : ''}`

/* ---------- small UI atoms (redesign) ---------- */

const P: Record<string, string> = {
  file: 'M6 3h8l4 4v14H6zM14 3v4h4',
  search: 'M11 4a7 7 0 100 14 7 7 0 000-14zM16 16l5 5', plus: 'M12 5v14M5 12h14',
  up: 'M12 19V6M6 12l6-6 6 6M5 20h14', chev: 'M6 9l6 6 6-6', chevr: 'M9 6l6 6-6 6', check: 'M5 12l5 5 9-10',
}
const Ico = ({ n, s = 16 }: { n: string; s?: number }) =>
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={P[n]} /></svg>

function Modal({ title, sub, onClose, small, children }: { title: string; sub?: string; onClose: () => void; small?: boolean; children: React.ReactNode }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k)
  }, [onClose])
  return <div className="lv2-overlay" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <div className={`lv2-modal ${small ? 'small' : ''}`} role="dialog" aria-modal="true" aria-label={title}>
      <header><div><h2 className="lv2-ser">{title}</h2>{sub && <p className="lv2-sub">{sub}</p>}</div>
        <button className="lv2-x" aria-label="Close" onClick={onClose}>×</button></header>
      {children}
    </div></div>
}

const Bar = ({ d }: { d: DDoc }) => <div className="lv2-bar" aria-hidden="true">
  {[0, 1, 2, 3].map(i => <i key={i} className={i < d.stage ? 'on' : i === d.stage && d.state !== 'ok' ? d.state : ''} />)}</div>

function Hl({ t, q }: { t: string; q: string }) {
  const w = [q.trim(), ...q.trim().split(/\s+/)].filter(Boolean).map(escRe)
  if (!w.length) return <>{t}</>
  return <>{t.split(new RegExp(`(${w.join('|')})`, 'ig')).map((p, i) => i % 2 ? <mark key={i}>{p}</mark> : p)}</>
}

/* ---------- data hook ---------- */

function useLibrary() {
  const [cols, setCols] = useState<RawCol[] | null>(null)
  const [docs, setDocs] = useState<Record<string, DDoc[]>>({})
  const [err, setErr] = useState('')

  const refresh = useCallback(async () => {
    setErr('')
    // One flat documents call across all visible collections — the old
    // per-collection fan-out was N+1 requests on every refresh/poll.
    const [cr, dr] = await Promise.all([
      intakeSources.collections(), library.allDocuments()])
    if (!cr.ok) { setErr(cr.message ?? 'Failed to load collections.'); return }
    if (!dr.ok) { setErr(dr.message ?? 'Failed to load library documents.'); return }
    const list = cr.value as unknown as RawCol[]
    setCols(list)
    const flat = dr.value as unknown as RawDoc[]
    const out: Record<string, DDoc[]> = {}
    for (const c of list) out[c.collection_id] = []
    for (const d of flat) {
      const cid = str(d.collection_id)
      if (!out[cid]) out[cid] = []
      out[cid].push(toDoc(d))
    }
    setDocs(out)
  }, [])

  useEffect(() => { void refresh() }, [refresh])

  // Poll while any document is still indexing — uploads ingest via
  // background Sydney jobs, so status only changes on the backend.
  const anyBusy = useMemo(() => Object.values(docs).flat().some(d => d.state === 'busy'), [docs])
  useEffect(() => {
    if (!anyBusy) return
    const t = setInterval(() => {
      if (document.visibilityState === 'hidden') return
      void refresh()
    }, 5000)
    return () => clearInterval(t)
  }, [anyBusy, refresh])

  const allDocs = useMemo(() => Object.values(docs).flat(), [docs])

  // All ingestion goes through the v5 intake lifecycle so Library and the
  // Sources tab share one pipeline: register/upload → capture → import →
  // index. Each step is a distinct backend action; the first failure
  // stops the chain and surfaces honestly (the source stays registered
  // and can be finished from the Sources tab).
  const runLifecycle = async (sourceId: string, collectionId: string) => {
    const cap = await intakeSources.capture(sourceId)
    if (!cap.ok) throw new Error(`Capture failed: ${cap.message}`)
    const imp = await intakeSources.importSource(sourceId, collectionId)
    if (!imp.ok) throw new Error(`Import failed: ${imp.message}`)
    const idx = await intakeSources.index(sourceId)
    if (!idx.ok) throw new Error(`Index failed: ${idx.message}`)
    return imp.value.document_id
  }
  const upload = async (colId: string, file: File) => {
    const up = await intakeSources.upload(file, { visibility: 'private' })
    if (!up.ok) throw new Error(up.message || 'Upload failed.')
    const sid = up.value.source_id
    if (!sid) throw new Error('Upload did not return a source.')
    const documentId = await runLifecycle(sid, colId)
    if (!documentId) throw new Error('Import did not return a document.')
    return documentId
  }
  const addUrl = async (url: string, colId: string) => {
    const reg = await intakeSources.register({ kind: 'url', uri: url,
      visibility: 'private' })
    if (!reg.ok) throw new Error(reg.message || 'Could not register that URL.')
    const sid = reg.value.source_id
    if (!sid) throw new Error('Registration did not return a source.')
    await runLifecycle(sid, colId)
  }
  const removeDoc = async (id: string) => {
    const r = await api.library.deleteDocument(id)
    if (!r.ok) throw new Error(String(r.message ?? 'Delete failed.'))
    await refresh()
  }
  const removeCollection = async (id: string) => {
    const r = await library.deleteCollection(id)
    if (!r.ok) throw new Error(r.message || 'Could not delete collection.')
    await refresh()
  }
  const newCol = async (name: string) => {
    const r = await library.createCollection(name)
    if (!r.ok) throw new Error(String(r.message ?? 'Could not create collection.'))
    await refresh()
  }
  const preview = async (id: string, maxChars?: number, offsetChars?: number) => {
    const r = await library.documentPreview(id, maxChars, offsetChars)
    if (!r.ok) throw new Error(r.message || 'Could not load this record preview.')
    return r.value
  }
  const fullMarkdownPreview = async (id: string) => {
    return fetchCompleteMarkdownPreview(
      (maxChars, offsetChars) => preview(id, maxChars, offsetChars))
  }
  const waitUntilIndexed = async (id: string) => {
    const deadline = Date.now() + 5 * 60 * 1000
    while (Date.now() < deadline) {
      const r = await library.document(id)
      if (!r.ok) throw new Error(`Could not verify reindexing: ${r.message}`)
      const status = str((r.value as { status?: unknown }).status).toLowerCase()
      if (status === 'ready' || status === 'indexed') return
      if (status === 'failed' || status === 'error') {
        throw new Error(`Reindexing failed (${status}); the original document was kept.`)
      }
      await new Promise(resolve => window.setTimeout(resolve, 1500))
    }
    throw new Error('Reindexing is still in progress; the original document was kept.')
  }
  const search = async (q: string, colId?: string | null) => {
    const r = await library.search(q, colId ? [colId] : undefined)
    return r.ok ? (r.value as unknown as { results?: Hit[]; hits?: Hit[] } | Hit[]) : []
  }
  const formats = async () => { const r = await api.library.formats(); return r.ok ? r.value : null }

  return { cols: cols ?? [], docs, allDocs, err, loading: cols === null, refresh, upload, addUrl, removeDoc,
    removeCollection, newCol, preview, fullMarkdownPreview, waitUntilIndexed, search, formats }
}

/* ---------- Files tab ---------- */

type Chip = 'all' | 'ready' | 'processing' | 'failed'
const kindOfChip = (d: DDoc): Chip => d.state === 'fail' ? 'failed' : d.stage === 4 ? 'ready' : 'processing'

function FilesTab({ L, q, focusCol, standaloneDocumentId }: {
  L: ReturnType<typeof useLibrary>; q: string; focusCol?: string | null
  standaloneDocumentId?: string
}) {
  const a = useAppActions()
  const [view, setView] = useState('all')
  const [fmts, setFmts] = useState<string[] | null>(null)
  useEffect(() => {
    void L.formats().then(f => {
      const ext = (f as { extensions?: string[] } | null)?.extensions
      if (Array.isArray(ext)) setFmts(ext)
    })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (focusCol) setView(focusCol) }, [focusCol])
  const [chip, setChip] = useState<Chip>('all')
  const [flt, setFlt] = useState('')
  const [sel, setSel] = useState<string[]>([])
  const [open, setOpen] = useState<string | null>(null)
  const [url, setUrl] = useState(''), [uerr, setUerr] = useState('')
  const [newColName, setNewColName] = useState('')
  const [upd, setUpd] = useState<DDoc | null>(null)
  const [deleteDoc, setDeleteDoc] = useState<DDoc | null>(null)
  const [deleteCol, setDeleteCol] = useState<RawCol | null>(null)
  const [collectionsMenu, setCollectionsMenu] = useState(false)
  const [prev, setPrev] = useState<DDoc | null>(null)
  const [prevText, setPrevText] = useState('')
  const [previewElements, setPreviewElements] = useState<Array<{
    id: string; type: string; page: number | null; text: string
  }>>([])
  const [previewOriginal, setPreviewOriginal] = useState('')
  const [editedText, setEditedText] = useState('')
  const [previewNotice, setPreviewNotice] = useState('')
  const [canEditPreview, setCanEditPreview] = useState(false)
  const [editingPreview, setEditingPreview] = useState(false)
  const [loadingEditor, setLoadingEditor] = useState(false)
  const [savingPreview, setSavingPreview] = useState(false)
  const [documentAnswer, setDocumentAnswer] = useState('')
  const [documentCitations, setDocumentCitations] = useState<Citation[]>([])
  const [documentAsking, setDocumentAsking] = useState(false)
  const [documentAskError, setDocumentAskError] = useState('')
  const [highlightedElementId, setHighlightedElementId] = useState('')
  const [documentConversationId, setDocumentConversationId] = useState('')
  const [hits, setHits] = useState<Hit[] | null>(null)
  const [drag, setDrag] = useState(false)
  const [busy, setBusy] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const newColRef = useRef<HTMLInputElement>(null)
  const openedDocumentRoute = useRef<string | null>(null)
  const cancelDocumentQuestion = useRef<(() => void) | null>(null)
  useEffect(() => () => cancelDocumentQuestion.current?.(), [])

  const col = L.cols.find(c => c.collection_id === view) ?? null
  const target = col?.collection_id ?? L.cols[0]?.collection_id ?? ''
  const base = view === 'progress' ? L.allDocs.filter(d => d.state === 'busy')
    : view === 'attention' ? L.allDocs.filter(d => d.state === 'fail')
    : col ? (L.docs[col.collection_id] ?? []) : L.allDocs
  const rows = base.filter(d => (chip === 'all' || kindOfChip(d) === chip)
    && `${d.name} ${d.kind}`.toLowerCase().includes(flt.toLowerCase()))
  const shown = rows
  const o = L.allDocs.find(d => d.id === open) ?? null
  const cn = (id: string) => L.cols.find(c => c.collection_id === id)?.name ?? '—'
  const title = col?.name ?? (view === 'progress' ? 'In progress' : view === 'attention' ? 'Needs attention' : 'All collections')
  const n = (k: Chip) => base.filter(d => k === 'all' || kindOfChip(d) === k).length

  useEffect(() => {
    const t = q.trim()
    if (!t) { setHits(null); return }
    const h = setTimeout(() => {
      void L.search(t, col?.collection_id ?? null).then(r => {
        const arr = Array.isArray(r) ? r : ((r as { results?: Hit[]; hits?: Hit[] })?.results ?? (r as { hits?: Hit[] })?.hits ?? [])
        setHits(arr as Hit[])
      })
    }, 350)
    return () => clearTimeout(h)
  }, [q, col?.collection_id]) // eslint-disable-line react-hooks/exhaustive-deps

  const tog = (id: string) => setSel(s => s.includes(id) ? s.filter(x => x !== id) : [...s, id])
  const pick = (id: string) => { setOpen(id); setPrev(null) }
  const showPreview = async (d: DDoc) => {
    cancelDocumentQuestion.current?.()
    cancelDocumentQuestion.current = null
    setDocumentAnswer('')
    setDocumentCitations([])
    setDocumentAsking(false)
    setDocumentAskError('')
    setHighlightedElementId('')
    setDocumentConversationId('')
    setPrev(d)
    setCanEditPreview(false)
    setEditingPreview(false)
    setPreviewNotice('')
    setPreviewOriginal('')
    setEditedText('')
    setPreviewElements([])
    setPrevText('Loading…')
    const markdown = !d.readOnly && isMarkdownRecord(d)
    if (markdown) {
      setLoadingEditor(true)
      setPrevText('Loading the complete Markdown record…')
      setPreviewNotice('Loading the complete Markdown record…')
      try {
        const fullText = await L.fullMarkdownPreview(d.id)
        setPreviewOriginal(fullText)
        setEditedText(fullText)
        setPrevText(fullText)
        setCanEditPreview(true)
        setEditingPreview(false)
        setPreviewNotice('The complete Markdown record is loaded. Saving reindexes a replacement before removing the current record.')
      } catch (e) {
        setEditingPreview(false)
        setPrevText('Could not load the complete Markdown record.')
        setPreviewNotice(e instanceof Error
          ? `Could not load the complete Markdown record: ${e.message}`
          : 'Could not load the complete Markdown record.')
      } finally {
        setLoadingEditor(false)
      }
      return
    }
    try {
      const p = await L.preview(d.id)
      const rawElements = Array.isArray(p.elements) ? p.elements : []
      setPreviewElements(rawElements.flatMap((item, index) => {
        if (!item || typeof item !== 'object') return []
        const element = item as Record<string, unknown>
        if (typeof element.text !== 'string' || !element.text.trim()) return []
        return [{
          id: typeof element.id === 'string' ? element.id : `element-${index + 1}`,
          type: typeof element.type === 'string' ? element.type : 'text',
          page: typeof element.page === 'number' ? element.page : null,
          text: element.text,
        }]
      }))
      const text = p.text ?? p.preview ?? p.content
      const previewTruncated = p.truncated === true
      const previewText = typeof text === 'string' ? text : ''
      const preview = previewText
        ? previewText.slice(0, 20_000) : 'No preview available for this document.'
      setPrevText(preview)
      if (markdown) {
        setCanEditPreview(true)
        setPreviewNotice(previewTruncated
          ? 'Preview excerpt shown. Edit loads the complete Markdown record before saving.'
          : 'Edit loads the complete Markdown record before saving.')
        return
      }
      const sourceId = d.sourceId
      if (!isEditableTextDocument(d) || !sourceId) {
        setPreviewNotice(previewTruncated
          ? 'This preview is truncated and has no editable plain-text source snapshot.'
          : 'This document has no editable plain-text source snapshot. It remains preview-only.')
        return
      }
      const source = await intakeSources.content(sourceId, {
        snapshot_id: d.snapshotId, max_chars: 1_000_000,
      })
      if (!source.ok) {
        setPreviewNotice(`The source snapshot could not be loaded: ${source.message}`)
        return
      }
      const content = source.value
      const fullText = typeof content.text === 'string' ? content.text : ''
      if (content.status !== 'complete' || content.truncated === true) {
        setPreviewNotice('The source text is incomplete, so editing is disabled.')
        if (fullText) setPrevText(fullText)
        return
      }
      if (!fullText) {
        setPreviewNotice('The source snapshot contains no editable text.')
        return
      }
      setPreviewOriginal(fullText)
      setEditedText(fullText)
      setPrevText(fullText)
      setCanEditPreview(true)
      setEditingPreview(false)
      setPreviewNotice('Saving creates a text replacement and reindexes it. The original source snapshot is retained.')
    } catch (e) {
      setPrevText(e instanceof Error
        ? `Preview failed: ${e.message}`
        : 'Preview failed.')
    }
  }
  useEffect(() => {
    if (!standaloneDocumentId) {
      openedDocumentRoute.current = null
      return
    }
    const doc = L.allDocs.find(item => item.id === standaloneDocumentId)
    if (!doc || openedDocumentRoute.current === standaloneDocumentId) return
    openedDocumentRoute.current = standaloneDocumentId
    void showPreview(doc)
  }, [standaloneDocumentId, L.allDocs]) // eslint-disable-line react-hooks/exhaustive-deps
  const returnToLibrary = () => {
    cancelDocumentQuestion.current?.()
    cancelDocumentQuestion.current = null
    setPrev(null)
    window.history.pushState(null, '', '/sources')
    window.dispatchEvent(new PopStateEvent('popstate'))
  }
  const savePreview = async () => {
    if (!prev || !canEditPreview || savingPreview || editedText === previewOriginal) return
    setSavingPreview(true)
    try {
      const replacement = new File([editedText], prev.name, {
        type: isMarkdownRecord(prev) ? 'text/markdown;charset=utf-8' : 'text/plain;charset=utf-8',
      })
      const newDocumentId = await L.upload(prev.col, replacement)
      await L.waitUntilIndexed(newDocumentId)
      await L.removeDoc(prev.id)
      setPrev(null)
      setOpen(id => id === prev.id ? null : id)
      setSel(ids => ids.filter(id => id !== prev.id))
      a.showToast('Edited text saved and reindexed.')
      returnToLibrary()
    } catch (e) {
      await L.refresh()
      a.showToast(e instanceof Error ? e.message : 'Could not save and reindex the edited text.')
    } finally {
      setSavingPreview(false)
    }
  }
  const askDocument = async (prompt: string, page: number | 'all', quote?: string) => {
    if (!prev || documentAsking) return
    setDocumentAsking(true)
    setDocumentAnswer('')
    setDocumentCitations([])
    setDocumentAskError('')
    const threadId = documentConversationId
      || `pending:${crypto.randomUUID()}:${prev.name}`
    try {
      cancelDocumentQuestion.current = await api.chat.streamAnswer(threadId, prompt, {
        onToken: token => setDocumentAnswer(answer => answer + token),
        onReplace: answer => setDocumentAnswer(answer),
        onSaved: info => setDocumentConversationId(info.conversationId),
        onDone: message => {
          setDocumentAnswer(message.content)
          setDocumentCitations(message.citations ?? [])
          setDocumentAsking(false)
          if (message.status === 'error') setDocumentAskError('The document question could not be completed.')
          cancelDocumentQuestion.current = null
        },
        onError: message => setDocumentAskError(message),
      }, {
        collectionIds: [prev.col],
        documentScope: {
          documentId: prev.id,
          ...(page === 'all' ? {} : { page }),
          ...(quote ? { quote } : {}),
        },
        depth: 'standard',
      })
    } catch (error) {
      setDocumentAskError(error instanceof Error ? error.message : 'The document question failed.')
      setDocumentAsking(false)
      cancelDocumentQuestion.current = null
    }
  }
  const workspace = prev && <SourceDocumentWorkspace
    title={prev.name}
    text={editingPreview ? editedText : prevText}
    elements={previewElements}
    answer={documentAnswer}
    citations={documentCitations}
    asking={documentAsking}
    askError={documentAskError}
    highlightedElementId={highlightedElementId}
    notice={previewNotice}
    editing={editingPreview}
    canEdit={canEditPreview}
    canSave={editedText !== previewOriginal}
    loading={loadingEditor}
    saving={savingPreview}
    onClose={returnToLibrary}
    onEdit={() => setEditingPreview(true)}
    onTextChange={setEditedText}
    onCancel={() => { setEditedText(previewOriginal); setEditingPreview(false) }}
    onSave={() => void savePreview()}
    onAsk={(question, page, quote) => void askDocument(question, page, quote)}
    onCitationSelect={citation => {
      const quote = citation.quote?.trim()
      const target = previewElements.find(element =>
        (citation.page == null || element.page === citation.page)
        && Boolean(quote)
        && (element.text.includes(quote!) || quote!.includes(element.text.slice(0, 80))))
      setHighlightedElementId(target?.id ?? '')
    }}
  />
  const confirmDeleteDoc = async () => {
    if (!deleteDoc) return
    setBusy('delete-doc')
    try {
      await L.removeDoc(deleteDoc.id)
      setOpen(current => current === deleteDoc.id ? null : current)
      setSel(current => current.filter(id => id !== deleteDoc.id))
      setDeleteDoc(null)
      a.showToast('Document deleted.')
    } catch (e) {
      a.showToast(e instanceof Error ? e.message : 'Could not delete document.')
    } finally { setBusy('') }
  }
  const confirmDeleteCollection = async () => {
    if (!deleteCol) return
    setBusy('delete-collection')
    try {
      await L.removeCollection(deleteCol.collection_id)
      setView('all'); setSel([]); setOpen(null); setDeleteCol(null)
      a.showToast('Collection and its documents deleted.')
    } catch (e) {
      a.showToast(e instanceof Error ? e.message : 'Could not delete collection.')
    } finally { setBusy('') }
  }
  const collectionMenuRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!collectionsMenu) return
    const close = (event: MouseEvent) => {
      if (!collectionMenuRef.current?.contains(event.target as Node)) setCollectionsMenu(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [collectionsMenu])
  const addFiles = (fs: FileList | null) => {
    if (!fs?.length || !target) { if (!target) a.showToast('Create a collection first.'); return }
    void (async () => {
      let ok = 0
      for (const f of [...fs]) {
        try { await L.upload(target, f); ok++ }
        catch (e) { a.showToast(e instanceof Error ? e.message : `Upload of ${f.name} failed.`) }
      }
      await L.refresh()
      if (ok) a.showToast(`${ok} file(s) uploaded — indexing in the background.`)
    })()
  }
  const addUrl = async () => {
    if (!/^https?:\/\/\S+/i.test(url.trim())) return setUerr('Enter a public web address that starts with http:// or https://')
    if (!target) return setUerr('Create a collection first — URLs are captured, imported and indexed into one.')
    setBusy('url')
    try {
      await L.addUrl(url.trim(), target)
      await L.refresh()
      setUrl(''); setUerr('')
      a.showToast('URL captured, imported and indexing.')
    }
    catch (e) { setUerr(e instanceof Error ? e.message : 'Could not add that URL.') }
    finally { setBusy('') }
  }
  const row = (d: DDoc) => { const [t, s, tone] = label(d)
    return <tr key={d.id} className={open === d.id ? 'hot' : ''} onClick={() => pick(d.id)}>
      <td onClick={e => e.stopPropagation()}><input type="checkbox" checked={sel.includes(d.id)} onChange={() => tog(d.id)} aria-label={`Select ${d.name}`} /></td>
      <td><b className="lv2-ser">{d.name}</b><div className="lv2-sub">{sub(d)}</div></td>
      <td><Bar d={d} /><div className={`lv2-st ${tone}`}>{t}</div>{s && <div className="lv2-sub">{s}</div>}</td>
      <td className="num">{d.stage === 4 ? (d.passages || '—') : '—'}</td><td>{d.added}</td>
      <td className="act" onClick={e => e.stopPropagation()}>
        {d.state === 'busy' && <span className="lv2-sub">indexing…</span>}
        {d.stage === 4 && <SourceDocumentAction className="lv2-ib" documentId={d.id}
          documentName={d.name} editable={isEditableRecord(d)} icon={<Ico n="file" />} />}
      </td></tr> }

  if (standaloneDocumentId) {
    return <div className="lv2 lv2-document-route">
      {workspace ?? <section className="lv2-source-workspace" role="region" aria-label="Document workspace">
        <header className="lv2-workspace-header">
          <div><p className="lv2-sub">Sources / Library</p><h1 className="lv2-ser">Document</h1></div>
          <button type="button" className="lv2-btn"
            disabled={loadingEditor || savingPreview} onClick={returnToLibrary}>Back to Library</button>
        </header>
        <div className="lv2-workspace-content" role="status">
          {L.loading ? 'Loading document…' : L.err || 'This document is unavailable.'}
        </div>
      </section>}
    </div>
  }

  return <div className={`lv2-files ${o ? 'withdetail' : ''}`}
    onDragOver={e => { e.preventDefault(); setDrag(true) }} onDragLeave={e => { if (e.currentTarget === e.target) setDrag(false) }}
    onDrop={e => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files) }}>

    <nav className="lv2-rail">
      <div className="lv2-row lv2-between lv2-collection-head">
        <h6>Collections</h6>
        <div className="lv2-menu-wrap" ref={collectionMenuRef}>
          <button className="lv2-ib lv2-more" aria-label="Manage collections"
            aria-haspopup="menu" aria-expanded={collectionsMenu}
            onClick={() => setCollectionsMenu(open => !open)}>⋯</button>
          {collectionsMenu && <div className="lv2-menu" role="menu">
            <button role="menuitem" onClick={() => {
              setCollectionsMenu(false); newColRef.current?.focus()
            }}>New collection</button>
            <button role="menuitem" disabled={!col?.owner_id}
              onClick={() => { if (col) { setDeleteCol(col); setCollectionsMenu(false) } }}>
              Delete selected collection…
            </button>
          </div>}
        </div>
      </div>
      <button className={`lv2-colbtn ${view === 'all' ? 'on' : ''}`} onClick={() => { setView('all'); setSel([]); setChip('all') }}>
        <span className="lv2-row lv2-between"><b>All collections</b></span>
        <span className="lv2-sub">{L.allDocs.length} documents</span></button>
      {L.cols.map(c => { const ds = L.docs[c.collection_id] ?? []
        return <button key={c.collection_id} className={`lv2-colbtn ${view === c.collection_id ? 'on' : ''}`}
          onClick={() => { setView(c.collection_id); setSel([]); setChip('all') }}>
          <span className="lv2-row lv2-between"><b>{c.name ?? c.collection_id}</b>
            <span className={`lv2-pill ${c.owner_id == null ? 'sh' : ''}`}>{c.owner_id == null ? 'Shared' : 'Mine'}</span></span>
          <span className="lv2-sub">{ds.length} documents, {ds.reduce((x, d) => x + d.passages, 0).toLocaleString()} passages</span></button> })}
      <input ref={newColRef} placeholder="New collection" aria-label="New collection name" value={newColName}
        onChange={e => setNewColName(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && newColName.trim()) {
          void L.newCol(newColName.trim()).then(() => setNewColName('')).catch(err2 => a.showToast(err2 instanceof Error ? err2.message : 'Failed.')) } }} />
      <h6>Intake</h6>
      {([['progress', 'In progress', 'Indexing right now', L.allDocs.filter(d => d.state === 'busy').length],
         ['attention', 'Needs attention', 'Failed — re-upload to retry', L.allDocs.filter(d => d.state === 'fail').length]] as const).map(([k, t, s, c]) =>
        <button key={k} className={`lv2-colbtn ${view === k ? 'on' : ''}`} onClick={() => { setView(k); setSel([]); setChip('all') }}>
          <span className="lv2-row lv2-between"><b>{t}</b><span className="lv2-cnt">{c}</span></span><span className="lv2-sub">{s}</span></button>)}
      <div className="grow" />
      <p className="lv2-sub">{L.allDocs.filter(d => d.stage < 4).length} documents still indexing — search can’t find them yet.</p>
    </nav>

    <section className="lv2-main">
      <h1 className="lv2-ser lv2-big">{title}</h1>
      <p className="lv2-sub">{col?.description || (view === 'progress' ? 'Documents being indexed right now.' : view === 'attention' ? 'Documents that failed. Re-upload the file to retry.' : 'Everything in your knowledge collections.')}</p>

      <div className={`lv2-addbox ${drag ? 'over' : ''}`}>
        <div className="lv2-row"><Ico n="up" s={18} />
          <input id="lv2-add-url" placeholder="Paste a public URL, or drop files anywhere on this page" aria-label="Public URL"
            value={url} onChange={e => setUrl(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') void addUrl() }} />
          <button className="lv2-btn primary" onClick={() => void addUrl()} disabled={busy === 'url'}>Add URL</button>
          <button className="lv2-btn" onClick={() => fileRef.current?.click()}>Choose files</button>
          <input ref={fileRef} type="file" multiple hidden
            accept={fmts?.map(e => `.${String(e).replace(/^\./, '')}`).join(',')}
            onChange={e => { addFiles(e.target.files); e.target.value = '' }} /></div>
        <p className="lv2-sub">{uerr ? <span className="bad">{uerr}</span> : `Files upload into ${col ? 'this collection' : target ? cn(target) : 'a collection'}. ${fmts?.length ? `Supported: ${fmts.slice(0, 12).join(', ')}${fmts.length > 12 ? '…' : ''}. ` : ''}Sources stay private.`}</p>
      </div>

      <div className="lv2-row lv2-between">
        <div className="lv2-row">{(['all', 'ready', 'processing', 'failed'] as Chip[]).map(k =>
          <button key={k} className={`lv2-chip ${chip === k ? 'on' : ''}`} onClick={() => setChip(k)}>{k[0].toUpperCase() + k.slice(1)} {n(k)}</button>)}</div>
        <input className="lv2-flt" placeholder="Filter documents by name or type" aria-label="Filter documents"
          value={flt} onChange={e => setFlt(e.target.value)} />
      </div>

      {sel.length > 0 && <div className="lv2-bulk"><b>{sel.length} selected</b><div className="grow" />
        {sel.length === 1 && !L.allDocs.find(d => d.id === sel[0])?.readOnly &&
          <button className="lv2-btn sm" onClick={() => setUpd(L.allDocs.find(d => d.id === sel[0]) ?? null)}>Replace file…</button>}</div>}

      <div className="lv2-card lv2-tblwrap" role="region" aria-label="Documents">
        <table className="lv2-tbl">
        <thead><tr><th><input type="checkbox" aria-label="Select all" checked={shown.length > 0 && shown.every(d => sel.includes(d.id))}
          onChange={e => setSel(e.target.checked ? shown.map(d => d.id) : [])} /></th>
          <th>Document</th><th>Progress</th><th className="num">Passages</th><th>Added</th><th /></tr></thead>
        <tbody>
          {shown.map(d => row(d))}
          {!shown.length && <tr><td colSpan={6} className="lv2-empty">{base.length ? 'No documents match this filter.' : 'Nothing here yet. Paste a URL or drop files above.'}</td></tr>}
        </tbody></table>
        <p className="lv2-foot lv2-sub">Showing {shown.length} of {rows.length} documents.</p>
      </div>

      {L.err && <div className="notice error" role="alert">{L.err}</div>}

      {hits && <div className="lv2-card lv2-pass"><h3 className="lv2-ser">Passages matching “{q.trim()}”</h3>
        <p className="lv2-sub">Searching {col ? `${col.name ?? 'this collection'} only` : 'all collections'}. {hits.length ? `Showing the ${hits.length} closest passage${hits.length === 1 ? '' : 's'}.` : 'No passages found.'}</p>
        {hits.slice(0, 12).map((h, i) => { const hid = str(h.document_id)
          const rel = typeof h.relevance === 'number' ? h.relevance : null
          const tag = rel == null ? (i === 0 ? 'Strong match' : 'Good match')
            : rel >= 0.8 ? 'Strong match' : rel >= 0.5 ? 'Good match' : 'Related'
          return <div key={i} className="lv2-hit"><button className="lv2-link" onClick={() => hid && pick(hid)}>{str(h.document_name ?? h.name ?? 'document')}</button>
            <span className="lv2-sub">{tag}{rel != null ? ` · ${Math.round(rel * 100)}%` : ''}</span>
            <p><Hl t={str(h.text ?? h.snippet)} q={q} /></p></div> })}
        {!hits.length && <p className="lv2-sub">Documents still indexing can’t be searched yet.</p>}</div>}
    </section>

    {o && <aside className="lv2-detail">
      <div className="lv2-row lv2-between"><h2 className="lv2-ser">{o.name}</h2><button className="lv2-x" aria-label="Close details" onClick={() => setOpen(null)}>×</button></div>
      <p className="lv2-sub lv2-brk">{sub(o)}</p>
      <ul className="lv2-life">{['Registered', 'Uploaded', 'Parsed', 'Indexed'].map((s, i) => {
        const st = i < o.stage ? 'done' : i === o.stage && o.state !== 'ok' ? o.state : ''
        const T = [o.added, o.added, 'Parsed into passages', `${o.passages} passages, searchable`]
        return <li key={s} className={st}><span className="lv2-dot">{st === 'done' ? <Ico n="check" s={13} /> : st === 'fail' ? '!' : ''}</span>
          <div><b>{s}</b><div className="lv2-sub">{st === 'done' ? T[i] : st === 'fail' ? (o.err ?? 'Failed') : st === 'busy' ? 'In progress' : 'Not yet'}</div></div></li> })}</ul>
      <div className="lv2-row lv2-detail-actions">
        <SourceDocumentAction className="lv2-btn" documentId={o.id}
          documentName={o.name} editable={isEditableRecord(o)} />
        {!o.readOnly && <button className="lv2-btn" disabled={o.state === 'busy'} onClick={() => setUpd(o)}>Replace file…</button>}
        {!o.readOnly && <button type="button" className="lv2-btn danger" disabled={o.state === 'busy'}
          onClick={() => setDeleteDoc(o)}>Delete</button>}</div>
      <h4>Collection</h4><p className="lv2-sub">{cn(o.col)}</p>
      <div className="grow" />
    </aside>}

    {upd && <UpdateModal doc={upd} colName={cn(upd.col)} onClose={() => setUpd(null)}
      onDone={async (file) => {
        await L.upload(upd.col, file)
        await L.removeDoc(upd.id)
        await L.refresh()
      }} />}
    {deleteDoc && <Modal title="Delete document?"
      sub={`This permanently deletes “${deleteDoc.name}” and its indexed passages.`}
      onClose={() => { if (busy !== 'delete-doc') setDeleteDoc(null) }} small>
      <div className="lv2-row lv2-end">
        <button type="button" className="lv2-btn" disabled={busy === 'delete-doc'} onClick={() => setDeleteDoc(null)}>Cancel</button>
        <button type="button" className="lv2-btn danger" disabled={busy === 'delete-doc'} onClick={() => void confirmDeleteDoc()}>
          {busy === 'delete-doc' ? 'Deleting…' : 'Delete document'}</button>
      </div>
    </Modal>}
    {deleteCol && <Modal title="Delete collection?"
      sub={`This permanently deletes “${deleteCol.name ?? 'this collection'}”, all its documents, and all indexed passages.`}
      onClose={() => setDeleteCol(null)} small>
      <div className="lv2-row lv2-end">
        <button className="lv2-btn" disabled={busy === 'delete-collection'} onClick={() => setDeleteCol(null)}>Cancel</button>
        <button className="lv2-btn danger" disabled={busy === 'delete-collection'} onClick={() => void confirmDeleteCollection()}>
          {busy === 'delete-collection' ? 'Deleting…' : 'Delete collection'}</button>
      </div>
    </Modal>}
  </div>
}

function UpdateModal({ doc, colName, onClose, onDone }: { doc: DDoc; colName: string; onClose: () => void; onDone: (f: File) => Promise<void> }) {
  const a = useAppActions()
  const ref = useRef<HTMLInputElement>(null)
  const [f, setF] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const pick = (x?: File | null) => { if (x) setF(x) }
  return <Modal title={`Replace ${doc.name}`} sub="Uploads the new file, then removes the old document. No version history is kept." onClose={onClose}>
    <div className="lv2-well lv2-row lv2-between"><div><b>Current</b><div className="lv2-sub">{sub(doc)}</div></div>
      <span className="lv2-sub">{doc.passages} passages</span></div>
    <label className="lv2-lbl">Replacement file</label>
    <div className="lv2-drop lv2-row lv2-between" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); e.stopPropagation(); pick(e.dataTransfer.files[0]) }}>
      <div className="lv2-row"><Ico n="file" s={22} />{f ? <div><b className="lv2-ser">{f.name}</b><div className="lv2-sub">{fmtSize(f.size)}</div></div> : <span className="lv2-sub">No file chosen yet</span>}</div>
      <button className="lv2-btn" onClick={() => ref.current?.click()}>{f ? 'Choose a different file' : 'Choose a file'}</button>
      <input ref={ref} type="file" hidden onChange={e => pick(e.target.files?.[0])} /></div>
    <p className="lv2-sub">PDF, Word, Excel, text, code and data files work. The file is indexed into {colName}.</p>
    <div className="lv2-row lv2-end"><button className="lv2-btn" onClick={onClose}>Cancel</button>
      <button className="lv2-btn primary" disabled={!f || busy} onClick={async () => {
        setBusy(true)
        try { await onDone(f!); a.showToast('Replacement uploaded — old document removed.'); onClose() }
        catch (e) { a.showToast(e instanceof Error ? e.message : 'Replace failed.') }
        finally { setBusy(false) }
      }}>{busy ? 'Working…' : 'Replace document'}</button></div>
  </Modal>
}

/* ---------- panel ---------- */

export default function LibraryPanel({ focusCol, standaloneDocumentId }: {
  focusCol?: string | null; standaloneDocumentId?: string
}) {
  const L = useLibrary()
  const [q, setQ] = useState('')

  if (standaloneDocumentId) {
    return <FilesTab L={L} q={q} focusCol={focusCol}
      standaloneDocumentId={standaloneDocumentId} />
  }
  return <div className="lv2">
    <header className="lv2-top">
      <div><h1 className="lv2-ser lv2-brand">Library</h1>
        <p className="lv2-sub">Everything you’ve collected, and where each document is in indexing.</p></div>
      <div className="grow" />
      <label className="lv2-srch"><Icon name="search" size={15} /><input type="search" placeholder="Search passages in this collection" aria-label="Search passages" value={q} onChange={e => setQ(e.target.value)} /></label>
    </header>
    <FilesTab L={L} q={q} focusCol={focusCol} />
  </div>
}

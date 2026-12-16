// Plan 11 RG-00 — Studio Documents workbench.
// Real canonical ContentBlock documents via /api/v5/documents:
// list → create → edit blocks → save revision → preview via the shared
// RichBlocks renderer → export markdown/html/text.
import { useCallback, useEffect, useState } from 'react'
import RichBlocks from '../chat/RichBlocks'
import {
  documentsApi, type ContentDocument,
  type ContentDocumentSummary, type DocumentBlockInput,
} from '../../lib/content/documents'
import type { RichBlock } from '../../types'

function toRich(blocks: Array<Record<string, unknown>>): RichBlock[] {
  return blocks.map(b => ({
    block_id: String(b.block_id ?? ''),
    type: String(b.type ?? 'markdown'),
    schema_version: String(b.schema_version ?? 'v5.content/1'),
    state: (b.state as RichBlock['state']) ?? 'complete',
    text: String(b.text ?? ''),
    data: (b.data as Record<string, unknown>) ?? {},
    provenance: (b.provenance as Record<string, unknown>) ?? {},
    truncated: Boolean(b.truncated),
  })).filter(b => b.block_id)
}

function revisionText(document: ContentDocument): string {
  return document.blocks.map((block, index) => {
    const type = String(block.type ?? 'unknown')
    const content = typeof block.text === 'string'
      ? block.text
      : JSON.stringify(block.data ?? {}, null, 2)
    return `Block ${index + 1} (${type})\n${content}`
  }).join('\n\n')
}

export default function StudioDocuments() {
  const [docs, setDocs] = useState<ContentDocumentSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [open, setOpen] = useState<ContentDocument | null>(null)
  const [title, setTitle] = useState('')
  const [blockText, setBlockText] = useState('')
  const [busy, setBusy] = useState(false)
  const [revisions, setRevisions] = useState<Array<{ revision: number;
    title: string; saved_at: number }> | null>(null)
  const [comparison, setComparison] = useState<ContentDocument | null>(null)
  const [newBlockText, setNewBlockText] = useState('')

  const refresh = useCallback(async () => {
    setLoading(true)
    const r = await documentsApi.list({ limit: 100 })
    if (r.ok) { setDocs(r.value.items); setError('') }
    else setError(r.message)
    setLoading(false)
  }, [])

  useEffect(() => { void refresh() }, [refresh])

  async function openDoc(id: string) {
    setBusy(true)
    const r = await documentsApi.get(id)
    setBusy(false)
    if (r.ok) { setOpen(r.value); setComparison(null) }
    else setError(r.message)
  }

  async function createDoc() {
    if (!title.trim() || busy) return
    setBusy(true)
    const blocks: DocumentBlockInput[] = blockText.trim()
      ? [{ type: 'markdown', text: blockText }]
      : []
    const r = await documentsApi.create({ title: title.trim(), blocks })
    setBusy(false)
    if (r.ok) {
      setTitle(''); setBlockText('')
      setOpen(r.value); void refresh()
    } else setError(r.message)
  }

  async function saveDoc() {
    if (!open || busy) return
    setBusy(true)
    // editable model: one markdown block per non-empty segment is overkill;
    // documents edit their markdown blocks' text in place via blockText
    // appended as a new revision only when the user explicitly saves.
    const r = await documentsApi.save(open.document_id, {
      title: open.title,
      blocks: (open.blocks as unknown as DocumentBlockInput[]).map(b => ({
        block_id: b.block_id, type: b.type ?? 'markdown',
        schema_version: b.schema_version, state: b.state,
        text: b.text, data: b.data, provenance: b.provenance,
      })),
    })
    setBusy(false)
    if (r.ok) { setOpen(r.value); setComparison(null); void refresh() }
    else setError(r.message)
  }

  async function loadRevisions() {
    if (!open || busy) return
    setBusy(true)
    const r = await documentsApi.revisions(open.document_id)
    setBusy(false)
    if (r.ok) setRevisions(r.value.revisions)
    else setError(r.message)
  }

  async function restoreRev(rev: number) {
    if (!open || busy) return
    setBusy(true)
    const r = await documentsApi.restore(open.document_id, rev)
    setBusy(false)
    if (r.ok) { setOpen(r.value); setRevisions(null); setComparison(null); void refresh() }
    else setError(r.message)
  }

  async function compareRev(rev: number) {
    if (!open || busy) return
    setBusy(true)
    const r = await documentsApi.getRevision(open.document_id, rev)
    setBusy(false)
    if (r.ok) setComparison(r.value)
    else setError(r.message)
  }

  function updateBlockText(index: number, text: string) {
    if (!open) return
    setOpen({
      ...open,
      blocks: open.blocks.map((block, blockIndex) =>
        blockIndex === index ? { ...block, text } : block),
    })
  }

  async function removeDoc(id: string) {
    if (busy) return
    setBusy(true)
    const r = await documentsApi.remove(id)
    setBusy(false)
    if (r.ok) { if (open?.document_id === id) setOpen(null); void refresh() }
    else setError(r.message)
  }

  if (open) {
    return (
      <div>
        <div className="inline-form" style={{ maxWidth: 720 }}>
          <input className="input" value={open.title}
            onChange={e => setOpen({ ...open, title: e.target.value })}
            aria-label="Document title" />
          <button className="btn primary" disabled={busy} onClick={() => void saveDoc()}>
            Save revision</button>
          <a className="btn" href={documentsApi.exportUrl(open.document_id, 'markdown')}>MD</a>
          <a className="btn" href={documentsApi.exportUrl(open.document_id, 'html')}>HTML</a>
          <a className="btn" href={documentsApi.exportUrl(open.document_id, 'text')}>TXT</a>
          <a className="btn" href={documentsApi.exportUrl(open.document_id, 'pdf')}>PDF</a>
          <a className="btn" href={documentsApi.exportUrl(open.document_id, 'docx')}>DOCX</a>
          <a className="btn" href={documentsApi.exportUrl(open.document_id, 'xlsx')}>XLSX</a>
          <button className="btn" onClick={() => void loadRevisions()}>History</button>
          <button className="btn" onClick={() => setOpen(null)}>Back</button>
        </div>
        {revisions && (
          <div className="panel-note" style={{ maxWidth: 720 }}>
            <strong>Revision history</strong>{' '}
            <button className="btn" onClick={() => setRevisions(null)}>close</button>
            <ul>
              {revisions.map(r => (
                <li key={r.revision}>
                  rev {r.revision} · {new Date(r.saved_at * 1000).toLocaleString()}
                  {r.revision !== open.revision && (
                    <>
                      <button className="btn" disabled={busy}
                        onClick={() => void compareRev(r.revision)}>Compare</button>
                      <button className="btn" disabled={busy}
                        onClick={() => void restoreRev(r.revision)}>Restore</button>
                    </>
                  )}
                  {r.revision === open.revision && ' (current)'}
                </li>
              ))}
            </ul>
          </div>
        )}
        {comparison && (
          <section aria-label="Document revision comparison" style={{ maxWidth: 960, marginTop: 16 }}>
            <div className="source-actions">
              <strong>Comparing revision {comparison.revision} with current revision {open.revision}</strong>
              <button className="btn" type="button" onClick={() => setComparison(null)}>Close comparison</button>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12 }}>
              <div><h4>Revision {comparison.revision}</h4><pre className="src-transient-body">{revisionText(comparison).slice(0, 20000)}</pre></div>
              <div><h4>Current revision {open.revision}</h4><pre className="src-transient-body">{revisionText(open).slice(0, 20000)}</pre></div>
            </div>
          </section>
        )}
        <p className="panel-note">
          revision {open.revision} · {open.block_count} blocks ·{' '}
          {open.scope_type === 'project' ? `project ${open.project_id}` : 'personal'}
        </p>
        {error && <p className="panel-note" role="alert">{error}</p>}
        <section aria-label="Edit document blocks" style={{ maxWidth: 720 }}>
          <h3>Edit content blocks</h3>
          <p className="panel-note">Text edits preserve each block's type, data, and provenance. Save revision when ready.</p>
          {open.blocks.map((block, index) => (
            <fieldset key={String(block.block_id ?? index)} className="card" style={{ margin: '8px 0' }}>
              <legend>Block {index + 1} · {String(block.type ?? 'unknown')}</legend>
              <textarea className="input" rows={Math.min(14, Math.max(3, String(block.text ?? '').split('\n').length))}
                value={typeof block.text === 'string' ? block.text : ''}
                onChange={event => updateBlockText(index, event.target.value)}
                aria-label={`Edit block ${index + 1}`} />
              {block.data !== undefined && block.data !== null && <details><summary>Preserved structured data</summary>
                <pre className="src-transient-body">{JSON.stringify(block.data, null, 2)}</pre>
              </details>}
            </fieldset>
          ))}
          <label className="panel-note">Add a Markdown block
            <textarea className="input" rows={3} value={newBlockText}
              onChange={event => setNewBlockText(event.target.value)} />
          </label>
          <button className="btn" type="button" disabled={busy || !newBlockText.trim()}
            onClick={() => {
              const text = newBlockText.trim()
              if (!text) return
              setOpen({ ...open, blocks: [...open.blocks, {
                block_id: crypto.randomUUID(), type: 'markdown',
                schema_version: 'v5.content/1', state: 'complete', text,
                data: {}, provenance: {},
              }] })
              setNewBlockText('')
            }}>Add block</button>
        </section>
        <RichBlocks blocks={toRich(open.blocks as Array<Record<string, unknown>>)} />
      </div>
    )
  }

  return (
    <div>
      <p className="panel-note">
        Canonical content documents — the same block model chat streams
        and the shared renderer draws. Create, edit, version and export.
      </p>
      {error && <p className="panel-note" role="alert">{error}</p>}
      <div className="inline-form" style={{ maxWidth: 720 }}>
        <input className="input" value={title} placeholder="Document title"
          onChange={e => setTitle(e.target.value)} aria-label="New document title" />
        <button className="btn primary" disabled={busy || !title.trim()}
          onClick={() => void createDoc()}>New document</button>
      </div>
      <textarea className="input" style={{ width: '100%', minHeight: 80, marginTop: 8 }}
        value={blockText} placeholder="Optional first content (markdown) — applied on create"
        onChange={e => setBlockText(e.target.value)} aria-label="Initial content" />
      {loading && <p className="panel-note">Loading…</p>}
      {!loading && docs.length === 0 &&
        <p className="panel-note">No documents yet.</p>}
      {docs.map(d => (
        <div key={d.document_id} className="source-card">
          <div className="source-top">
            <strong>{d.title}</strong>
            <span className="workspace-owner">
              r{d.revision} · {d.block_count} blocks · {d.scope_type}
            </span>
          </div>
          <div className="source-actions">
            <button className="btn" disabled={busy} onClick={() => void openDoc(d.document_id)}>Open</button>
            <button className="btn" disabled={busy} onClick={() => void removeDoc(d.document_id)}>Delete</button>
          </div>
        </div>
      ))}
    </div>
  )
}

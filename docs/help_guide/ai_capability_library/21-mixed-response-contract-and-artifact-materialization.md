# Mixed-response contract and artifact materializer

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
One response can contain text, tables, charts, images, files, docs, callouts, citations and follow-ups.

## Rama integration review
Reconcile with existing v5/content, RichReducer, renderer and asset/document stores. Model must not forge server-owned notices. Validate ownership, size limits and idempotency.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
1. Mixed-response contract and artifact materializer

The model can return text, tables, charts, images, files, docs, callouts, citations and follow-ups in one reply. It can also ask the server to create a file or doc, which becomes a real, owned artifact. Parts are validated one at a time, so one bad part never loses the answer. The model cannot emit notice parts, which stops it from spoofing safety or crisis UI.

python
# rama_server/v5/compose.py
from __future__ import annotations
import hashlib, re, uuid
from typing import Annotated, Literal, Union
from urllib.parse import urlparse
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator, model_validator
from ..config import get_settings
from ..db import tx

ID = r"^[A-Za-z0-9_.:-]{1,64}$"
Cell = Union[str, int, float, None]

class Text(BaseModel):
    type: Literal["text"]; id: str = Field(pattern=ID)
    markdown: str = Field(max_length=100_000)

class Column(BaseModel):
    key: str = Field(max_length=40); label: str = Field(max_length=80)
    align: Literal["start", "end"] = "start"; kind: Literal["text", "number"] = "text"

class Table(BaseModel):
    type: Literal["table"]; id: str = Field(pattern=ID)
    title: str = Field(max_length=200); caption: str = Field(default="", max_length=500)
    columns: list[Column] = Field(min_length=1, max_length=30)
    rows: list[list[Cell]] = Field(max_length=2000)
    @model_validator(mode="after")
    def _rectangular(self):
        if any(len(r) != len(self.columns) for r in self.rows):
            raise ValueError("ragged table")
        return self

class Image(BaseModel):
    type: Literal["image"]; id: str = Field(pattern=ID)
    asset_id: str = Field(max_length=64)
    alt: str = Field(min_length=1, max_length=300)         # accessibility is mandatory
    caption: str = Field(default="", max_length=300)

class FilePart(BaseModel):
    type: Literal["file"]; id: str = Field(pattern=ID)
    asset_id: str = Field(max_length=64); name: str = Field(max_length=100)
    description: str = Field(default="", max_length=300)

class DocPart(BaseModel):
    type: Literal["doc"]; id: str = Field(pattern=ID)
    doc_id: str = Field(max_length=64); title: str = Field(max_length=200)
    summary: str = Field(default="", max_length=300)

class Axis(BaseModel):
    key: str = Field(default="", max_length=64); label: str | None = Field(default=None, max_length=80)
    unit: str | None = Field(default=None, max_length=24)

class Series(BaseModel):
    key: str = Field(max_length=64); label: str = Field(max_length=80)

class Chart(BaseModel):                                    # same shape as your ChartSpec, plus type and id
    type: Literal["chart"]; id: str = Field(pattern=ID)
    kind: Literal["line", "bar"]; title: str = Field(max_length=200)
    summary: str = Field(min_length=1, max_length=1000)    # text alternative is mandatory
    x: Axis; y: Axis = Axis()
    series: list[Series] = Field(min_length=1, max_length=12)
    data: list[dict[str, Cell]] = Field(max_length=5000)

class Callout(BaseModel):
    type: Literal["callout"]; id: str = Field(pattern=ID)
    tone: Literal["info", "warn", "success"] = "info"
    title: str | None = Field(default=None, max_length=120); body: str = Field(max_length=4000)

class Resource(BaseModel):
    label: str = Field(max_length=120); detail: str = Field(max_length=300)

class Notice(BaseModel):                                   # SERVER-ONLY: never accepted from the model
    type: Literal["notice"]; id: str = Field(pattern=ID)
    kind: Literal["safety", "privacy", "limitation", "info"]
    title: str = Field(max_length=200); body: str = Field(max_length=2000)
    resources: list[Resource] = Field(default_factory=list, max_length=6)

class Cite(BaseModel):
    n: int = Field(ge=1, le=999); title: str = Field(max_length=300); url: str | None = None
    @field_validator("url")
    @classmethod
    def _http_only(cls, v):
        return v if v and urlparse(v).scheme in ("http", "https") else None

class Citations(BaseModel):
    type: Literal["citations"]; id: str = Field(pattern=ID); items: list[Cite] = Field(max_length=50)

class Followups(BaseModel):
    type: Literal["followups"]; id: str = Field(pattern=ID)
    items: list[Annotated[str, Field(max_length=120)]] = Field(max_length=5)

class FileRequest(BaseModel):                              # the model asks the server to CREATE a file
    type: Literal["file_request"]; id: str = Field(pattern=ID)
    name: str = Field(min_length=1, max_length=100); content: str = Field(max_length=500_000)
    description: str = Field(default="", max_length=300)

class DocRequest(BaseModel):                               # the model asks the server to CREATE a doc
    type: Literal["doc_request"]; id: str = Field(pattern=ID)
    title: str = Field(min_length=1, max_length=200); markdown: str = Field(max_length=200_000)
    summary: str = Field(default="", max_length=300)

Part = Annotated[Union[Text, Table, Image, FilePart, DocPart, Chart, Callout, Notice, Citations, Followups],
                 Field(discriminator="type")]
_ModelPart = TypeAdapter(Annotated[Union[Text, Table, Image, FilePart, DocPart, Chart, Callout, Citations,
                                         Followups, FileRequest, DocRequest], Field(discriminator="type")])

class MixedResponse(BaseModel):                            # what gets persisted with a message
    version: Literal[1] = 1
    parts: list[Part] = Field(max_length=60)

_SAFE_NAME = re.compile(r"[^\w.\- ]+", re.UNICODE)
_OWN_TABLES = {"assets": "assets", "docs": "docs"}         # fixed whitelist: table names are never user-supplied

def _owns(table: str, ident: str, user_id: str) -> bool:
    with tx() as db:
        return db.execute(f"SELECT 1 FROM {_OWN_TABLES[table]} WHERE id=? AND owner=?", (ident, user_id)).fetchone() is not None

def _store_text_asset(user_id: str, name: str, content: str) -> str:
    data, s = content.encode("utf-8"), get_settings()
    if len(data) > s.max_upload_bytes:
        raise ValueError("too large")
    sha = hashlib.sha256(data).hexdigest()
    path = s.asset_dir / sha
    if not path.exists():
        tmp = path.with_suffix(".part"); tmp.write_bytes(data); tmp.replace(path)
    with tx() as db:
        row = db.execute("SELECT id FROM assets WHERE owner=? AND sha256=?", (user_id, sha)).fetchone()
        if row:
            return row["id"]                                # same bytes, same owner: deduplicated
        aid = uuid.uuid4().hex
        db.execute("INSERT INTO assets(id,sha256,mime,size,name,owner) VALUES(?,?,?,?,?,?)",
                   (aid, sha, "text/plain", len(data), name, user_id))   # mime stays text/plain; the extension drives previews
        return aid

def _create_doc(user_id: str, title: str, markdown: str) -> str:
    from .docs.model import Insert
    from .docs.portable import md_to_blocks
    from .docs.service import commit
    did = uuid.uuid4().hex
    with tx() as db:
        db.execute("INSERT INTO docs(id,owner,title) VALUES(?,?,?)", (did, user_id, title))
    prev, ops = None, []
    for b in md_to_blocks(markdown)[:2000]:
        ops.append(Insert(op="insert", block=b, after=prev)); prev = b.id
    if ops:
        commit(did, user_id, ops, author="agent")
    return did

def finalize_part(raw: object, user_id: str) -> tuple[Part | None, str | None]:
    """Never raises. Returns (part, problem). One bad part must not cost the user the whole answer."""
    try:
        p = _ModelPart.validate_python(raw)
    except ValidationError:
        return None, "invalid_part"
    try:
        if isinstance(p, FileRequest):
            name = _SAFE_NAME.sub("_", p.name).strip(". ")[:100] or "file.txt"
            return FilePart(type="file", id=p.id, asset_id=_store_text_asset(user_id, name, p.content),
                            name=name, description=p.description), None
        if isinstance(p, DocRequest):
            return DocPart(type="doc", id=p.id, doc_id=_create_doc(user_id, p.title, p.markdown),
                           title=p.title, summary=p.summary), None
        if isinstance(p, (Image, FilePart)) and not _owns("assets", p.asset_id, user_id):
            return None, "unknown_asset"
        if isinstance(p, DocPart) and not _owns("docs", p.doc_id, user_id):
            return None, "unknown_doc"
        return p, None
    except Exception:
        return None, "materialize_failed"

def limitation_notice(n: int) -> dict:
    return {"type": "notice", "id": "limits", "kind": "limitation",
            "title": "Part of this answer could not be shown",
            "body": f"{n} section(s) were invalid and were skipped.", "resources": []}
2. Mixed-response view: stream state, renderers, styles

The reducer upserts parts by ID, so a replaced or retracted part updates in place. Each part renders independently inside an error boundary. Consecutive images become a gallery. Tables sort, copy and download as CSV with spreadsheet-formula protection. Files and docs become cards that open in the right panel.

ts
// src/lib/chat/turn.ts   (schema, reducer and SSE hook; lives in lib/chat because it uses fetch)
import { useCallback, useEffect, useReducer, useRef } from 'react'
import { z } from 'zod'
import { csrfHeaders, notifyUnauthenticated } from '../api/http'
import { parseSse } from './sse'

const Id = z.string().regex(/^[A-Za-z0-9_.:-]{1,64}$/)
const Cell = z.union([z.string(), z.number(), z.null()])
export const PartSchema = z.discriminatedUnion('type', [
  z.object({ type: z.literal('text'), id: Id, markdown: z.string() }),
  z.object({ type: z.literal('table'), id: Id, title: z.string(), caption: z.string().default(''),
    columns: z.array(z.object({ key: z.string(), label: z.string(),
      align: z.enum(['start', 'end']).default('start'), kind: z.enum(['text', 'number']).default('text') })).min(1),
    rows: z.array(z.array(Cell)) }),
  z.object({ type: z.literal('image'), id: Id, asset_id: z.string(), alt: z.string().min(1), caption: z.string().default('') }),
  z.object({ type: z.literal('file'), id: Id, asset_id: z.string(), name: z.string(), description: z.string().default('') }),
  z.object({ type: z.literal('doc'), id: Id, doc_id: z.string(), title: z.string(), summary: z.string().default('') }),
  z.looseObject({ type: z.literal('chart'), id: Id }),     // full validation happens in ChartPart via ChartSpec
  z.object({ type: z.literal('callout'), id: Id, tone: z.enum(['info', 'warn', 'success']).default('info'),
    title: z.string().nullish(), body: z.string() }),
  z.object({ type: z.literal('notice'), id: Id, kind: z.enum(['safety', 'privacy', 'limitation', 'info']),
    title: z.string(), body: z.string(), resources: z.array(z.object({ label: z.string(), detail: z.string() })).default([]) }),
  z.object({ type: z.literal('citations'), id: Id,
    items: z.array(z.object({ n: z.number(), title: z.string(), url: z.string().nullish() })) }),
  z.object({ type: z.literal('followups'), id: Id, items: z.array(z.string()) }),
])
export type Part = z.infer<typeof PartSchema>
export type Slot = Part | { type: 'invalid'; id: string }

export interface TurnState {
  order: string[]; slots: Record<string, Slot>
  status: 'idle' | 'streaming' | 'done' | 'interrupted' | 'failed'; action: string | null
}
export const initialTurn: TurnState = { order: [], slots: {}, status: 'idle', action: null }
type A = { t: 'start' } | { t: 'meta'; action: string } | { t: 'part'; raw: unknown }
  | { t: 'delta'; id: string; delta: string } | { t: 'status'; status: 'done' | 'failed' } | { t: 'end' }

export function turnReducer(s: TurnState, a: A): TurnState {
  switch (a.t) {
    case 'start': return { ...initialTurn, status: 'streaming' }
    case 'meta': return { ...s, action: a.action }
    case 'part': {
      const id = (a.raw as { id?: unknown } | null)?.id
      if (typeof id !== 'string') return s
      const p = PartSchema.safeParse(a.raw)
      return { ...s, order: s.order.includes(id) ? s.order : [...s.order, id],
               slots: { ...s.slots, [id]: p.success ? p.data : { type: 'invalid', id } } }
    }
    case 'delta': {                                            // streamed text for a part that is still being written
      const cur = s.slots[a.id]
      const md = (cur && cur.type === 'text' ? cur.markdown : '') + a.delta
      return { ...s, order: s.order.includes(a.id) ? s.order : [...s.order, a.id],
               slots: { ...s.slots, [a.id]: { type: 'text', id: a.id, markdown: md } } }
    }
    case 'status': return { ...s, status: a.status }
    case 'end': return s.status === 'streaming' ? { ...s, status: 'interrupted' } : s
  }
}

export function useTurn() {
  const [state, dispatch] = useReducer(turnReducer, initialTurn)
  const ctrl = useRef<AbortController | null>(null)
  const stop = useCallback(() => ctrl.current?.abort(), [])
  useEffect(() => () => ctrl.current?.abort(), [])

  const send = useCallback(async (body: unknown) => {
    ctrl.current?.abort()
    const ac = new AbortController(); ctrl.current = ac
    const live = () => ctrl.current === ac                      // a newer send supersedes this one
    dispatch({ t: 'start' })
    try {
      const res = await fetch('/api/v5/turn', { method: 'POST', credentials: 'same-origin', cache: 'no-store', signal: ac.signal,
        headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json', ...csrfHeaders('POST') },
        body: JSON.stringify(body) })
      if (res.status === 401) notifyUnauthenticated()
      if (!res.ok || !res.body) { if (live()) dispatch({ t: 'status', status: 'failed' }); return }
      for await (const e of parseSse(res.body)) {
        if (!live()) return
        let d: any; try { d = JSON.parse(e.data) } catch { continue }          // eslint-disable-line @typescript-eslint/no-explicit-any
        if (e.event === 'meta') dispatch({ t: 'meta', action: String(d.action) })
        else if (e.event === 'part') dispatch({ t: 'part', raw: d })
        else if (e.event === 'delta') dispatch({ t: 'delta', id: String(d.id), delta: String(d.delta) })
        else if (e.event === 'done') dispatch({ t: 'status', status: 'done' })
        else if (e.event === 'error') dispatch({ t: 'status', status: 'failed' })
      }
      if (live()) dispatch({ t: 'end' })
    } catch { if (live() && !ac.signal.aborted) dispatch({ t: 'status', status: 'failed' }) }
  }, [])
  return { state, send, stop }
}
tsx
// src/components/mixed/MixedResponse.tsx
import { Component, lazy, memo, Suspense, useMemo, useRef, useState, type ReactNode } from 'react'
import RichMarkdown from '../chat/RichMarkdown'
import AssetImage from '../chat/AssetImage'
import { SpeakButton } from '../../lib/tts/SpeakButton'
import { classifyUrl } from '../../lib/links/safeUrl'
import { ChartSpec } from '../chat/blocks/chartSpec'
import type { Part, Slot, TurnState } from '../../lib/chat/turn'
import './mixed.css'

const ChartBlock = lazy(() => import('../chat/blocks/ChartBlock'))
type P<T extends Part['type']> = Extract<Part, { type: T }>
type Cell = string | number | null

class PartBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? <p role="note" className="mx-note">This part could not be displayed.</p> : this.props.children }
}

// ---- tables -----------------------------------------------------------------------------------------------
const csvCell = (v: Cell) => {
  if (typeof v === 'number') return String(v)
  let s = v ?? ''
  if (/^[=+\-@\t\r]/.test(s)) s = "'" + s                         // stops spreadsheet formula injection
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}
const toCsv = (cols: P<'table'>['columns'], rows: Cell[][]) =>
  [cols.map((c) => csvCell(c.label)), ...rows.map((r) => r.map(csvCell))].map((r) => r.join(',')).join('\r\n')

const TablePart = memo(function TablePart({ p }: { p: P<'table'> }) {
  const [sort, setSort] = useState<{ col: number; dir: 1 | -1 } | null>(null)
  const [copied, setCopied] = useState(false)
  const rows = useMemo(() => {
    if (!sort) return p.rows
    const num = p.columns[sort.col].kind === 'number'
    return [...p.rows].sort((a, b) => {
      const x = a[sort.col], y = b[sort.col]
      if (x === y) return 0
      if (x === null) return 1
      if (y === null) return -1
      return (num && typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })) * sort.dir
    })
  }, [p, sort])
  const download = () => {
    const url = URL.createObjectURL(new Blob(['\uFEFF' + toCsv(p.columns, rows)], { type: 'text/csv;charset=utf-8' }))   // BOM keeps Devanagari intact in Excel
    const a = Object.assign(document.createElement('a'), { href: url, download: `${p.title.replace(/[^\w-]+/g, '_').slice(0, 60) || 'table'}.csv` })
    a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const copy = async () => {
    try { await navigator.clipboard.writeText([p.columns.map((c) => c.label), ...rows].map((r) => r.join('\t')).join('\n')); setCopied(true); setTimeout(() => setCopied(false), 1500) } catch { /* clipboard blocked */ }
  }
  return (
    <figure className="mx-card mx-table">
      <figcaption><strong>{p.title}</strong>{p.caption && <span>{p.caption}</span>}</figcaption>
      <div className="mx-scroll" role="region" aria-label={`Table: ${p.title}`} tabIndex={0}>
        <table>
          <thead><tr>{p.columns.map((c, i) => (
            <th key={c.key} scope="col" aria-sort={sort?.col === i ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'}
                className={c.align === 'end' ? 'mx-end' : ''}>
              <button type="button" onClick={() => setSort(sort?.col === i ? (sort.dir === 1 ? { col: i, dir: -1 } : null) : { col: i, dir: 1 })}>{c.label}</button>
            </th>))}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={p.columns[j].align === 'end' ? 'mx-end' : ''}>{v ?? '—'}</td>)}</tr>)}</tbody>
        </table>
      </div>
      <div className="mx-tools"><button type="button" onClick={copy}>{copied ? 'Copied' : 'Copy'}</button><button type="button" onClick={download}>Download CSV</button></div>
    </figure>
  )
})

// ---- images, artifacts, notices, citations, follow-ups -------------------------------------------------
function ImagePart({ p }: { p: P<'image'> }) {
  const dlg = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  return (
    <figure className="mx-figure">
      <button type="button" className="mx-imgbtn" aria-label={`Enlarge image: ${p.alt}`} onClick={() => { setOpen(true); dlg.current?.showModal() }}>
        <AssetImage assetId={p.asset_id} alt={p.alt} />
      </button>
      {p.caption && <figcaption>{p.caption}</figcaption>}
      <dialog ref={dlg} className="mx-dialog" aria-label={p.alt} onClose={() => setOpen(false)}
              onClick={(e) => { if (e.target === dlg.current) dlg.current?.close() }}>
        <button type="button" onClick={() => dlg.current?.close()}>Close</button>
        {open && <AssetImage assetId={p.asset_id} alt={p.alt} />}
      </dialog>
    </figure>
  )
}

function ArtifactCard({ badge, title, meta, children }: { badge: string; title: string; meta?: string; children: ReactNode }) {
  return (
    <div className="mx-card mx-artifact">
      <span className="mx-badge" aria-hidden="true">{badge}</span>
      <div className="mx-artifact-body"><strong>{title}</strong>{meta && <span>{meta}</span>}</div>
      <div className="mx-tools">{children}</div>
    </div>
  )
}

function NoticePart({ p }: { p: P<'notice'> }) {
  return (
    <aside className={`mx-card mx-notice mx-notice--${p.kind}`} role="region" aria-label={p.title}>
      <h4>{p.title}</h4><p>{p.body}</p>
      {p.resources.length > 0 && <ul>{p.resources.map((r, i) => <li key={i}><strong>{r.label}</strong> {r.detail}</li>)}</ul>}
    </aside>
  )
}

function ChartPart({ p }: { p: Slot }) {
  const spec = ChartSpec.safeParse(p)
  if (!spec.success) return <p role="note" className="mx-note">This chart could not be displayed.</p>
  return <Suspense fallback={<div className="mx-skel" role="status" aria-label="Loading chart" />}><ChartBlock id={(p as { id: string }).id} payload={spec.data} /></Suspense>
}

export interface Props {
  state: TurnState
  onFollowup: (text: string) => void
  onOpenArtifact: (a: { kind: 'doc' | 'file'; id: string }) => void
}
type Item = { kind: 'slot'; slot: Slot } | { kind: 'gallery'; items: P<'image'>[] }
const group = (slots: Slot[]): Item[] => slots.reduce<Item[]>((acc, s) => {
  const last = acc[acc.length - 1]
  if (s.type === 'image') { if (last?.kind === 'gallery') last.items.push(s); else acc.push({ kind: 'gallery', items: [s] }) }
  else acc.push({ kind: 'slot', slot: s })
  return acc
}, [])

export function MixedResponse({ state, onFollowup, onOpenArtifact }: Props) {
  const streaming = state.status === 'streaming'
  const items = useMemo(() => group(state.order.map((id) => state.slots[id])), [state.order, state.slots])
  const lastId = state.order[state.order.length - 1]

  const render = (s: Slot): ReactNode => {
    switch (s.type) {
      case 'text': return <div className="mx-text"><RichMarkdown text={s.markdown} streaming={streaming && s.id === lastId} /><div className="mx-tools"><SpeakButton text={s.markdown} /></div></div>
      case 'table': return <TablePart p={s} />
      case 'chart': return <ChartPart p={s} />
      case 'file': return <ArtifactCard badge={(s.name.split('.').pop() ?? 'FILE').slice(0, 4).toUpperCase()} title={s.name} meta={s.description}>
        <button type="button" onClick={() => onOpenArtifact({ kind: 'file', id: s.asset_id })}>Open</button>
        <a href={`/api/v5/assets/${encodeURIComponent(s.asset_id)}`} download>Download</a></ArtifactCard>
      case 'doc': return <ArtifactCard badge="DOC" title={s.title} meta={s.summary}>
        <button type="button" onClick={() => onOpenArtifact({ kind: 'doc', id: s.doc_id })}>Open in panel</button></ArtifactCard>
      case 'callout': return <aside className={`mx-card mx-callout mx-callout--${s.tone}`} role={s.tone === 'warn' ? 'alert' : 'note'}>{s.title && <strong>{s.title}</strong>}<p>{s.body}</p></aside>
      case 'notice': return <NoticePart p={s} />
      case 'citations': return <ol className="mx-cites" aria-label="Sources">{s.items.map((c) => (
        <li key={c.n} value={c.n}>{classifyUrl(c.url ?? undefined) === 'external'
          ? <a href={c.url!} target="_blank" rel="noopener noreferrer nofollow">{c.title}</a> : c.title}</li>))}</ol>
      case 'followups': return <div className="mx-chips" role="group" aria-label="Suggested follow-ups">{s.items.map((q) => <button key={q} type="button" onClick={() => onFollowup(q)}>{q}</button>)}</div>
      default: return <p role="note" className="mx-note">This part could not be displayed.</p>
    }
  }
  return (
    <div className="mx" aria-busy={streaming}>
      {items.map((it, i) => it.kind === 'gallery'
        ? <div key={`g${i}`} className="mx-gallery">{it.items.map((im) => <PartBoundary key={im.id}><ImagePart p={im} /></PartBoundary>)}</div>
        : <PartBoundary key={it.slot.id}>{render(it.slot)}</PartBoundary>)}
      {streaming && state.order.length === 0 && <div className="mx-skel" role="status" aria-label="Rama is responding" />}
      {state.status === 'interrupted' && <p role="status" className="mx-note">The response was interrupted. You can retry.</p>}
      {state.status === 'failed' && <p role="alert" className="mx-note">Something went wrong. Please try again.</p>}
      <span className="sr-only" role="status" aria-live="polite">{state.status === 'done' ? 'Response complete' : ''}</span>
    </div>
  )
}
css
/* src/components/mixed/mixed.css */
.mx { --bg:#fff; --fg:#14171f; --muted:#5b6475; --line:#e3e7ee; --card:#f7f8fb; --accent:#3b5bfd; --r:14px;
  display:grid; gap:14px; color:var(--fg); container-type:inline-size; }
@media (prefers-color-scheme: dark) { .mx { --bg:#0f1218; --fg:#e8ebf2; --muted:#9aa4b8; --line:#262c38; --card:#161b24; --accent:#7b93ff } }
.mx-card { background:var(--card); border:1px solid var(--line); border-radius:var(--r); padding:14px 16px; }
.mx-text :where(p,li){ line-height:1.65 } .mx-note { color:var(--muted); font-size:.9rem }
.mx-tools { display:flex; flex-wrap:wrap; gap:8px; margin-top:8px }
.mx button, .mx a.btn, .mx-tools a { font:inherit; font-size:.85rem; padding:6px 12px; border:1px solid var(--line); border-radius:999px;
  background:var(--bg); color:var(--fg); text-decoration:none; cursor:pointer }
.mx button:hover, .mx-tools a:hover { border-color:var(--accent) } .mx button:focus-visible, .mx a:focus-visible, .mx-scroll:focus-visible { outline:2px solid var(--accent); outline-offset:2px }
.mx-table figcaption { display:flex; gap:10px; align-items:baseline; flex-wrap:wrap; margin-bottom:8px } .mx-table figcaption span { color:var(--muted); font-size:.85rem }
.mx-scroll { overflow:auto; max-height:420px; border-radius:10px; border:1px solid var(--line); background:var(--bg) }
.mx-table table { border-collapse:collapse; width:100%; font-size:.9rem; font-variant-numeric:tabular-nums }
.mx-table th, .mx-table td { padding:8px 12px; text-align:start; border-bottom:1px solid var(--line); white-space:nowrap }
.mx-table thead th { position:sticky; top:0; background:var(--card); z-index:1 } .mx-table th button { all:unset; cursor:pointer; font-weight:600 }
.mx-end { text-align:end !important }
.mx-gallery { display:grid; gap:10px; grid-template-columns:repeat(auto-fit, minmax(min(100%,220px),1fr)) }
.mx-figure { margin:0 } .mx-imgbtn { all:unset; display:block; cursor:zoom-in; border-radius:12px; overflow:hidden } .mx-imgbtn img { width:100%; height:auto; display:block }
.mx-figure figcaption { color:var(--muted); font-size:.85rem; margin-top:6px }
.mx-dialog { border:0; border-radius:var(--r); padding:12px; max-width:min(92vw,1100px); max-height:92vh; background:var(--bg); color:var(--fg) } .mx-dialog::backdrop { background:rgb(0 0 0 / .6) } .mx-dialog img { max-width:100%; max-height:80vh }
.mx-artifact { display:flex; align-items:center; gap:12px; flex-wrap:wrap } .mx-artifact-body { display:grid; flex:1; min-width:140px } .mx-artifact-body span { color:var(--muted); font-size:.85rem }
.mx-badge { display:grid; place-items:center; width:44px; height:44px; border-radius:10px; background:color-mix(in srgb, var(--accent) 14%, transparent); color:var(--accent); font-weight:700; font-size:.75rem }
.mx-callout--warn { border-inline-start:4px solid #d97706 } .mx-callout--success { border-inline-start:4px solid #16a34a } .mx-callout--info { border-inline-start:4px solid var(--accent) }
.mx-notice { border-inline-start:4px solid #0d9488 } .mx-notice h4 { margin:0 0 4px } .mx-notice p { margin:0 0 6px }
.mx-cites { color:var(--muted); font-size:.9rem; padding-inline-start:1.4em } .mx-chips { display:flex; flex-wrap:wrap; gap:8px }
.mx-skel { height:72px; border-radius:var(--r); background:linear-gradient(90deg,var(--card),var(--line),var(--card)); background-size:200% 100%; animation:mx-shimmer 1.4s linear infinite }
@keyframes mx-shimmer { to { background-position:-200% 0 } }
@media (prefers-reduced-motion: reduce) { .mx-skel { animation:none } }
@container (max-width: 480px) { .mx-artifact { align-items:flex-start } }

SpeakButton is module 6. onOpenArtifact feeds your PanelTabs: a doc opens DocPane, and a file opens AttachmentViewer.

3. Image intake: validate, normalize, strip metadata, de-duplicate

Re-encoding through a canvas drops EXIF data, including GPS location. It also applies the correct orientation, downsizes large photos, and flattens transparency. A perceptual hash catches near-duplicates before upload. SVG is rejected because it can carry script.

ts
// src/lib/images/intake.ts
import { useCallback, useState, type ClipboardEvent, type DragEvent } from 'react'
import { sniffImageType } from '../assets/verify'

export type IntakeCode = 'too_many' | 'too_large' | 'unsupported' | 'decode_failed' | 'duplicate'
export const INTAKE_MESSAGES: Record<IntakeCode, string> = {
  too_many: 'Only the first few images were added.', too_large: 'This image is over 20 MB.',
  unsupported: 'Only PNG, JPEG, WebP and GIF images are supported.', decode_failed: 'This image could not be read.',
  duplicate: 'This looks like an image you already added.',
}
export interface PreparedImage {
  blob: Blob; name: string; mime: string; width: number; height: number
  bytesIn: number; bytesOut: number; hash: string; warnings: string[]
}
export interface IntakeOptions { target?: 'photo' | 'document'; maxEdge?: number; maxFiles?: number }
class IntakeFailure extends Error { constructor(public code: IntakeCode) { super(code) } }

const MAX_IN = 20 * 1024 * 1024
type AnyCanvas = OffscreenCanvas | HTMLCanvasElement
type Ctx = OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D
const makeCanvas = (w: number, h: number): AnyCanvas =>
  typeof OffscreenCanvas !== 'undefined' ? new OffscreenCanvas(w, h) : Object.assign(document.createElement('canvas'), { width: w, height: h })
const encode = (c: AnyCanvas, type: string, quality: number): Promise<Blob> =>
  'convertToBlob' in c ? c.convertToBlob({ type, quality })
    : new Promise((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error('encode'))), type, quality))

export function hammingHex(a: string, b: string): number {
  let x = BigInt('0x' + a) ^ BigInt('0x' + b), n = 0
  while (x) { n += Number(x & 1n); x >>= 1n }
  return n
}
async function dHash(bmp: ImageBitmap): Promise<string> {         // 64-bit difference hash: robust to resize and recompression
  const g = makeCanvas(9, 8).getContext('2d') as Ctx
  g.drawImage(bmp, 0, 0, 9, 8)
  const d = g.getImageData(0, 0, 9, 8).data
  const gray = (i: number) => d[i * 4] * 0.299 + d[i * 4 + 1] * 0.587 + d[i * 4 + 2] * 0.114
  let h = 0n
  for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++) h = (h << 1n) | (gray(y * 9 + x) > gray(y * 9 + x + 1) ? 1n : 0n)
  return h.toString(16).padStart(16, '0')
}

export async function prepareImage(file: File, o: IntakeOptions = {}): Promise<PreparedImage> {
  const target = o.target ?? 'photo', maxEdge = o.maxEdge ?? 2048
  if (file.size > MAX_IN) throw new IntakeFailure('too_large')
  const type = sniffImageType(new Uint8Array(await file.slice(0, 16).arrayBuffer()))   // trust bytes, not the file extension
  if (!type) throw new IntakeFailure('unsupported')
  let bmp: ImageBitmap
  try { bmp = await createImageBitmap(file, { imageOrientation: 'from-image' }) } catch { throw new IntakeFailure('decode_failed') }

  const warnings: string[] = []
  if (type === 'image/gif') warnings.push('Animated GIFs are reduced to their first frame.')
  const scale = Math.min(1, maxEdge / Math.max(bmp.width, bmp.height))
  const w = Math.max(1, Math.round(bmp.width * scale)), h = Math.max(1, Math.round(bmp.height * scale))
  if (scale < 1) warnings.push(`Resized to ${w}×${h}.`)

  const c = makeCanvas(w, h), g = c.getContext('2d') as Ctx
  g.fillStyle = '#fff'; g.fillRect(0, 0, w, h)                      // flatten transparency onto white
  if (target === 'document' && 'filter' in g) (g as { filter: string }).filter = 'grayscale(1) contrast(1.25)'   // helps OCR
  g.drawImage(bmp, 0, 0, w, h)

  let blob = target === 'document' ? await encode(c, 'image/png', 1) : await encode(c, 'image/webp', 0.86)
  if (target === 'photo' && blob.type !== 'image/webp') blob = await encode(c, 'image/jpeg', 0.86)   // Safari without WebP encoding
  const hash = await dHash(bmp)
  bmp.close()
  const ext = blob.type === 'image/png' ? 'png' : blob.type === 'image/webp' ? 'webp' : 'jpg'
  const stem = file.name.replace(/\.[^.]+$/, '').replace(/[^\w.-]+/g, '_').slice(0, 60) || 'image'
  return { blob, name: `${stem}.${ext}`, mime: blob.type, width: w, height: h, bytesIn: file.size, bytesOut: blob.size, hash, warnings }
}

export async function prepareMany(files: File[], o: IntakeOptions = {}) {
  const max = o.maxFiles ?? 6
  const ok: PreparedImage[] = [], failed: { name: string; code: IntakeCode }[] = []
  for (const f of files.slice(0, max)) {                              // sequential: decoded bitmaps are large
    try {
      const p = await prepareImage(f, o)
      if (ok.some((q) => hammingHex(q.hash, p.hash) <= 4)) failed.push({ name: f.name, code: 'duplicate' }); else ok.push(p)
    } catch (e) { failed.push({ name: f.name, code: e instanceof IntakeFailure ? e.code : 'decode_failed' }) }
  }
  files.slice(max).forEach((f) => failed.push({ name: f.name, code: 'too_many' }))
  return { ok, failed }
}

export function useImageIntake(onReady: (imgs: PreparedImage[]) => void, o: IntakeOptions = {}) {
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<{ name: string; code: IntakeCode }[]>([])
  const run = useCallback(async (files: File[]) => {
    if (!files.length) return
    setBusy(true)
    try { const r = await prepareMany(files, o); setFailed(r.failed); if (r.ok.length) onReady(r.ok) } finally { setBusy(false) }
  }, [onReady, o.target, o.maxEdge, o.maxFiles])                      // eslint-disable-line react-hooks/exhaustive-deps
  const bind = {
    onPaste: (e: ClipboardEvent) => { const f = [...e.clipboardData.files].filter((x) => x.type.startsWith('image/')); if (f.length) { e.preventDefault(); void run(f) } },
    onDrop: (e: DragEvent) => { const f = [...e.dataTransfer.files]; if (f.length) { e.preventDefault(); void run(f) } },
    onDragOver: (e: DragEvent) => { if (e.dataTransfer.types.includes('Files')) e.preventDefault() },
  }
  const pick = useCallback(() => {
    const i = Object.assign(document.createElement('input'), { type: 'file', multiple: true, accept: 'image/png,image/jpeg,image/webp,image/gif' })
    i.onchange = () => void run([...(i.files ?? [])]); i.click()
  }, [run])
  return { busy, failed, pick, bind }
}

Upload the prepared blobs with your uploadWithProgress. Add WebP to the upload sniffer in v5_upload.py: head[:4] == b"RIFF" and head[8:12] == b"WEBP". Your current MAGIC table lacks it.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

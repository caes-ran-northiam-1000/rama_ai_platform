# Per-user document undo/redo

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Operation-log reversibility including accepted AI edits.

## Rama integration review
Undo only the current user's eligible operations; preserve others' later edits. Reserve internal idempotency namespaces server-side. Test interleaved edits, retries and forged keys.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
4. Per-user undo and redo from the op log

Undo is content-checked. It refuses if the block no longer holds the text the original op produced, so it can never overwrite someone else's later edit.

python
# rama_server/v5/docs/undo.py
from __future__ import annotations
import uuid
from fastapi import Depends
from ...auth import User, current_user
from ...db import tx
from ...errors import AppError
from .history import blocks_at
from .model import Block, Delete, Insert, Replace
from .router import router
from .service import BLOCKS, OPS, commit, load

def _stacks(rows) -> tuple[list[int], list[int]]:
    undo: list[int] = []; redo: list[int] = []
    for r in rows:                                          # this user's ops, ascending
        k = r["idem_key"] or ""
        if k.startswith("undo:"):
            t = int(k.split(":")[1]); undo.remove(t) if t in undo else None; redo.append(t)
        elif k.startswith("redo:"):
            t = int(k.split(":")[1]); redo.remove(t) if t in redo else None; undo.append(t)
        else:
            undo.append(r["version"]); redo.clear()         # a fresh edit invalidates redo
    return undo, redo

def _effect(ops, before: list[Block], current: list[Block], *, undo: bool) -> list:
    cur, old = {b.id: b for b in current}, {b.id: b for b in before}
    fail = AppError(409, "cannot_undo" if undo else "cannot_redo", "Those blocks changed since")
    out: list = []
    for o in (reversed(ops) if undo else ops):
        if isinstance(o, Replace):
            c, b = cur.get(o.id), old.get(o.id)
            need, to = (o.text, b.text if b else None) if undo else (b.text if b else None, o.text)
            if not c or to is None or c.text != need: raise fail
            out.append(Replace(op="replace", id=o.id, text=to, base_rev=c.rev))
        elif isinstance(o, Insert):
            c = cur.get(o.block.id)
            if undo:
                if not c or c.text != o.block.text: raise fail
                out.append(Delete(op="delete", id=c.id, base_rev=c.rev))
            else:
                if c or (o.after is not None and o.after not in cur): raise fail
                out.append(Insert(op="insert", block=o.block.model_copy(update={"rev": 0}), after=o.after))
        else:                                               # Delete
            b = old.get(o.id)
            if b is None: raise fail
            if undo:
                i = next(n for n, x in enumerate(before) if x.id == o.id)
                after = before[i - 1].id if i else None
                if o.id in cur or (after is not None and after not in cur): raise fail
                out.append(Insert(op="insert", block=b.model_copy(update={"rev": 0}), after=after))
            else:
                c = cur.get(o.id)
                if not c or c.text != b.text: raise fail
                out.append(Delete(op="delete", id=c.id, base_rev=c.rev))
    return out

def _run(doc_id: str, user: User, *, undo: bool) -> dict:
    with tx() as db:
        row = load(db, doc_id, user.id)
        rows = db.execute("SELECT version, idem_key, ops FROM doc_ops WHERE doc_id=? AND actor=? ORDER BY version",
                          (doc_id, user.id)).fetchall()
        u, r = _stacks(rows)
        stack = u if undo else r
        if not stack:
            raise AppError(409, "nothing_to_undo" if undo else "nothing_to_redo", "Nothing to do")
        t = stack[-1]
        top = next(x for x in rows if x["version"] == t)
        before = blocks_at(db, doc_id, t - 1)
        current = BLOCKS.validate_json(row["blocks"])
        ops = _effect(OPS.validate_json(top["ops"]), before, current, undo=undo)
    key = f"{'undo' if undo else 'redo'}:{t}:{uuid.uuid4().hex[:8]}"
    return {"version": commit(doc_id, user.id, ops, author="user", idem_key=key)}

@router.post("/api/v5/docs/{doc_id}/undo")
def undo(doc_id: str, user: User = Depends(current_user)): return _run(doc_id, user, undo=True)

@router.post("/api/v5/docs/{doc_id}/redo")
def redo(doc_id: str, user: User = Depends(current_user)): return _run(doc_id, user, undo=False)

This undoes anything the user's account committed, including accepted AI suggestions and agent appends. That makes "undo that" work for AI edits. On the client, bind Ctrl/Cmd+Z and Ctrl/Cmd+Shift+Z outside text inputs. Inside a contentEditable block, let the browser handle native undo.

5. Block comments with anchored ranges and an @rama trigger

Each comment stores the quoted text with its offsets. After edits, it re-anchors to the nearest matching quote or shows as orphaned. Mentioning @rama turns the comment into a suggestion request.

python
# append to MIGRATIONS
"""
CREATE TABLE doc_comments (
  id TEXT PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  parent_id TEXT, block_id TEXT NOT NULL, start_off INTEGER NOT NULL, end_off INTEGER NOT NULL,
  quote TEXT NOT NULL, author_kind TEXT NOT NULL, author_id TEXT NOT NULL, body TEXT NOT NULL,
  resolved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX ix_doc_comments_doc ON doc_comments(doc_id, created_at)
"""
python
# rama_server/v5/docs/comments.py
from __future__ import annotations
import asyncio, uuid
from fastapi import BackgroundTasks, Depends
from pydantic import BaseModel, Field
from ...auth import User, current_user
from ...db import tx
from ...errors import AppError, not_found
from .coauthor import propose_selection_edit
from .router import router
from .service import BLOCKS, load, notify

def reanchor(text: str, start: int, end: int, quote: str) -> tuple[int, int, bool]:
    if text[start:end] == quote:
        return start, end, False
    best, i = None, text.find(quote)
    while i != -1:
        if best is None or abs(i - start) < abs(best - start):
            best = i
        i = text.find(quote, i + 1)
    return (best, best + len(quote), False) if best is not None else (start, end, True)   # True = orphaned

class CommentIn(BaseModel):
    block_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    body: str = Field(min_length=1, max_length=2000)
    parent_id: str | None = None

def _add(db, doc_id, *, kind, author, c: CommentIn, quote: str) -> str:
    cid = uuid.uuid4().hex
    db.execute("INSERT INTO doc_comments(id,doc_id,parent_id,block_id,start_off,end_off,quote,author_kind,author_id,body) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)", (cid, doc_id, c.parent_id, c.block_id, c.start, c.end, quote, kind, author, c.body))
    return cid

async def _rama_reply(llm_factory, doc_id: str, owner: str, c: CommentIn, quote: str):
    instr = c.body.replace("@rama", "").replace("@Rama", "").strip() or "Improve this passage."
    try:
        await propose_selection_edit(llm_factory(), doc_id, owner, block_id=c.block_id, start=c.start, end=c.end, instruction=instr)
        msg = "I suggested an edit. Review it under Suggestions."
    except AppError as e:
        msg = f"I could not make that edit: {e.message}"
    except Exception:
        msg = "I could not make that edit."
    def write():
        with tx() as db:
            _add(db, doc_id, kind="rama", author="rama", c=CommentIn(block_id=c.block_id, start=c.start, end=c.end,
                 body=msg, parent_id=c.parent_id), quote=quote)
    await asyncio.to_thread(write)
    notify(doc_id, "sug")                                       # tells clients to reload comments and suggestions

@router.post("/api/v5/docs/{doc_id}/comments", status_code=201)
def add_comment(doc_id: str, body: CommentIn, bg: BackgroundTasks, user: User = Depends(current_user)):
    with tx() as db:
        blocks = BLOCKS.validate_json(load(db, doc_id, user.id)["blocks"])
        b = next((x for x in blocks if x.id == body.block_id), None)
        if not b or body.end > len(b.text) or body.start >= body.end or body.end - body.start > 500:
            raise AppError(422, "bad_anchor", "Invalid comment anchor")
        quote = b.text[body.start:body.end]
        cid = _add(db, doc_id, kind="user", author=user.id, c=body, quote=quote)
    notify(doc_id, "sug")
    if "@rama" in body.body.lower():
        bg.add_task(_rama_reply, get_llm, doc_id, user.id, body, quote)      # get_llm: your provider factory
    return {"id": cid}

@router.get("/api/v5/docs/{doc_id}/comments")
def list_comments(doc_id: str, user: User = Depends(current_user)):
    with tx() as db:
        blocks = {b.id: b for b in BLOCKS.validate_json(load(db, doc_id, user.id)["blocks"])}
        rows = db.execute("SELECT * FROM doc_comments WHERE doc_id=? ORDER BY created_at", (doc_id,)).fetchall()
    out = []
    for r in rows:
        b = blocks.get(r["block_id"])
        s, e, orphan = reanchor(b.text, r["start_off"], r["end_off"], r["quote"]) if b else (0, 0, True)
        out.append({"id": r["id"], "parent_id": r["parent_id"], "block_id": r["block_id"], "start": s, "end": e,
                    "orphaned": orphan, "quote": r["quote"], "author_kind": r["author_kind"], "body": r["body"],
                    "resolved": bool(r["resolved"]), "created_at": r["created_at"]})
    return out

Don't expose author_id until you have sharing and a display-name contract. Render body as plain text in the UI, not Markdown.

6. Presence: who is in the doc, human or agent

Presence is ephemeral and in memory. Nothing is persisted. It also lets the UI show "Rama is writing here" while a research run fills the doc.

python
# add to service.py
import time
PRESENCE_TTL = 45.0
_presence: dict[str, dict[str, dict]] = {}

def touch_presence(doc_id: str, client_id: str, *, label: str, kind: str, block_id: str | None) -> None:
    _presence.setdefault(doc_id, {})[client_id] = {"label": label, "kind": kind, "block_id": block_id, "ts": time.monotonic()}
    notify(doc_id, "presence")

def drop_presence(doc_id: str, client_id: str) -> None:
    _presence.get(doc_id, {}).pop(client_id, None)
    notify(doc_id, "presence")

def active_presence(doc_id: str) -> list[dict]:
    now, d = time.monotonic(), _presence.get(doc_id, {})
    for k in [k for k, v in d.items() if now - v["ts"] > PRESENCE_TTL]:
        del d[k]
    return [{"client": k, "label": v["label"], "kind": v["kind"], "block_id": v["block_id"]} for k, v in d.items()]
python
# router.py: endpoint
class PresenceIn(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    block_id: str | None = Field(default=None, max_length=64)

@router.post("/api/v5/docs/{doc_id}/presence")
def presence(doc_id: str, body: PresenceIn, user: User = Depends(current_user)):
    with tx() as db:
        load(db, doc_id, user.id)
    from .service import touch_presence
    touch_presence(doc_id, body.client_id, label="Collaborator", kind="human", block_id=body.block_id)
    return {"ok": True}

# events(): replace the wait/timeout part of the loop with this, so expired entries also get announced
                last_p = ""        # declared before the while loop
                ...
                try:
                    kinds = {await asyncio.wait_for(q.get(), 15)}
                    while not q.empty():
                        kinds.add(q.get_nowait())
                    if "sug" in kinds:
                        yield "event: suggestions\ndata: {}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                p = json.dumps(active_presence(doc_id))
                if p != last_p:
                    last_p = p
                    yield f"event: presence\ndata: {p}\n\n"
python
# coauthor.py, inside DocWriter.append_section's run(): show the agent as present while it writes
from .service import touch_presence, drop_presence
touch_presence(self.doc_id, f"agent:{key}", label="Rama (research)", kind="agent", block_id=self.tail)
try:
    v = commit(self.doc_id, self.owner, ops, author="agent", idem_key=key)
finally:
    drop_presence(self.doc_id, f"agent:{key}")
ts
// src/lib/docs/usePresence.ts
import { useEffect, useRef, type RefObject } from 'react'
import { z } from 'zod'
import { api } from '../api/client'

export const Presence = z.array(z.object({ client: z.string(), label: z.string(),
  kind: z.enum(['human', 'agent']), block_id: z.string().nullable() }))

export function usePresenceReporter(docId: string, root: RefObject<HTMLElement>) {
  const clientId = useRef(crypto.randomUUID()).current        // one id per tab; used to hide your own marker
  useEffect(() => {
    let block: string | null = null
    const send = () => void api(`/api/v5/docs/${docId}/presence`, z.unknown(),
      { method: 'POST', json: { client_id: clientId, block_id: block } }).catch(() => {})
    const onFocus = (e: FocusEvent) => {
      const el = (e.target as HTMLElement).closest<HTMLElement>('[data-block-id]')
      if (el) { block = el.dataset.blockId!; send() }
    }
    const node = root.current
    node?.addEventListener('focusin', onFocus)
    const hb = window.setInterval(send, 20_000)
    send()
    return () => { node?.removeEventListener('focusin', onFocus); window.clearInterval(hb) }
  }, [docId, root, clientId])
  return clientId
}
// In useDocSync: es.addEventListener('presence', m => dispatch({ t: 'presence', list: Presence.parse(JSON.parse((m as MessageEvent).data)) }))
// Reducer: add `presence: []` to state and `case 'presence': return { ...s, presence: a.list }`.
// Render a marker on blocks whose id matches, skipping client === clientId. Announce agent presence in an aria-live="polite" region.

Add rate limiting to this route. A client that spams it would otherwise wake every subscriber. Only one worker's memory is covered, so move presence to a shared store if you scale out.

7. Artifacts tab: full-text search, pinning, pagination
python
# append to MIGRATIONS
"""
ALTER TABLE docs ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;
CREATE VIRTUAL TABLE docs_fts USING fts5(doc_id UNINDEXED, owner UNINDEXED, title, body)
"""
python
# rama_server/v5/docs/library.py
from __future__ import annotations
import re
from fastapi import Depends, Query
from pydantic import BaseModel, Field
from ...auth import User, current_user
from ...db import tx
from ...errors import AppError
from .model import Block
from .router import router
from .service import load

def reindex(db, doc_id: str, owner: str, title: str, blocks: list[Block]) -> None:
    """Call from commit() after the UPDATE, from create(), and from rename, inside the same transaction."""
    db.execute("DELETE FROM docs_fts WHERE doc_id=?", (doc_id,))
    db.execute("INSERT INTO docs_fts(doc_id, owner, title, body) VALUES(?,?,?,?)",
               (doc_id, owner, title, "\n".join(b.text for b in blocks)[:200_000]))

def fts_query(q: str) -> str | None:
    toks = re.findall(r"[\w\u0900-\u097F]+", q)[:8]          # explicit Devanagari range keeps vowel signs in the token
    return " ".join(f'"{t}" *' for t in toks) or None         # quoting stops AND/OR/NOT acting as operators

class PatchIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    pinned: bool | None = None

@router.patch("/api/v5/docs/{doc_id}")
def patch_doc(doc_id: str, body: PatchIn, user: User = Depends(current_user)):
    with tx() as db:
        row = load(db, doc_id, user.id)
        if body.pinned is not None:
            db.execute("UPDATE docs SET pinned=? WHERE id=?", (int(body.pinned), doc_id))
        if body.title is not None:
            db.execute("UPDATE docs SET title=?, updated_at=datetime('now') WHERE id=?", (body.title, doc_id))
            from .service import BLOCKS
            reindex(db, doc_id, user.id, body.title, BLOCKS.validate_json(row["blocks"]))
    return {"ok": True}

@router.get("/api/v5/artifacts")
def artifacts(q: str | None = None, cursor: str | None = None, limit: int = Query(30, ge=1, le=100),
              user: User = Depends(current_user)):
    with tx() as db:
        if q:
            m = fts_query(q)
            if not m:
                return {"items": [], "next": None}
            rows = db.execute(
                "SELECT d.id, d.title, d.updated_at, d.pinned, snippet(docs_fts, 3, char(1), char(2), '…', 12) AS snip "
                "FROM docs_fts JOIN docs d ON d.id = docs_fts.doc_id "
                "WHERE docs_fts MATCH ? AND docs_fts.owner=? ORDER BY rank LIMIT ?", (m, user.id, limit)).fetchall()
            return {"items": [dict(r) for r in rows], "next": None}
        after_t, after_id = (cursor.split("|", 1) if cursor and "|" in cursor else ("9999", ""))
        rows = db.execute(
            "SELECT id, title, updated_at, pinned FROM docs WHERE owner=? AND (updated_at < ? OR (updated_at = ? AND id < ?)) "
            "ORDER BY updated_at DESC, id DESC LIMIT ?", (user.id, after_t, after_t, after_id, limit + 1)).fetchall()
        pinned = [] if cursor else db.execute(
            "SELECT id, title, updated_at, pinned FROM docs WHERE owner=? AND pinned=1 ORDER BY updated_at DESC", (user.id,)).fetchall()
    page, more = rows[:limit], len(rows) > limit
    return {"pinned": [dict(r) for r in pinned], "items": [dict(r) for r in page],
            "next": f"{page[-1]['updated_at']}|{page[-1]['id']}" if more else None}
tsx
// src/components/library/Highlighted.tsx: render FTS snippets with <mark>, never with dangerouslySetInnerHTML
export function Highlighted({ snippet }: { snippet: string }) {
  const parts = snippet.split(/(\u0001[^\u0002]*\u0002)/)
  return <>{parts.map((p, i) => p.startsWith('\u0001')
    ? <mark key={i}>{p.slice(1, -1)}</mark> : <span key={i}>{p}</span>)}</>
}

Search your real Nepali sample text before relying on it. SQLite's default tokenizer may split Devanagari words at combining marks, depending on version. If it does, set the tokenizer's categories option to include Mn and Mc. Check that your SQLite build supports that option.

8. Attachment previews: server-side limited, client-side safe

The server never ships whole files to the browser for previewing. It returns a bounded, typed preview.

python
# rama_server/v5/previews.py
from __future__ import annotations
import csv, io, json
from fastapi import APIRouter, Depends
from ..auth import User, current_user
from ..config import get_settings
from ..db import tx
from ..errors import not_found

router = APIRouter()
HEAD, MAX_ROWS, MAX_COLS, MAX_CELL = 256 * 1024, 50, 30, 200

@router.get("/api/v5/assets/{asset_id}/preview")
def preview(asset_id: str, user: User = Depends(current_user)):
    with tx() as db:
        a = db.execute("SELECT id, sha256, mime, size, name FROM assets WHERE id=? AND owner=?", (asset_id, user.id)).fetchone()
    if not a:
        raise not_found("Asset")
    base = {"id": a["id"], "name": a["name"], "mime": a["mime"], "size": a["size"]}
    if a["mime"].startswith("image/"):
        return {**base, "kind": "image"}
    if a["mime"] == "application/pdf":
        return {**base, "kind": "pdf"}                 # download only until you add a lazy pdf.js viewer
    if a["mime"] != "text/plain":
        return {**base, "kind": "unsupported"}
    with open(get_settings().asset_dir / a["sha256"], "rb") as f:
        text = f.read(HEAD).decode("utf-8", errors="replace")
    truncated, name = a["size"] > HEAD, a["name"].lower()
    if name.endswith(".csv"):
        try:
            rows = [[c[:MAX_CELL] for c in r[:MAX_COLS]] for _, r in zip(range(MAX_ROWS + 1), csv.reader(io.StringIO(text)))]
            return {**base, "kind": "csv", "rows": rows[:MAX_ROWS], "truncated": truncated or len(rows) > MAX_ROWS}
        except csv.Error:
            pass
    if name.endswith(".json") and not truncated:
        try:
            return {**base, "kind": "json", "text": json.dumps(json.loads(text), indent=2, ensure_ascii=False)[:20_000]}
        except ValueError:
            pass
    return {**base, "kind": "text", "text": text[:20_000], "truncated": truncated or len(text) > 20_000}
tsx
// src/components/panel/AttachmentViewer.tsx
import { useEffect, useState } from 'react'
import { z } from 'zod'
import { api } from '../../lib/api/client'
import AssetImage from '../chat/AssetImage'

const Base = { id: z.string(), name: z.string(), mime: z.string(), size: z.number() }
const Preview = z.discriminatedUnion('kind', [
  z.object({ ...Base, kind: z.literal('image') }),
  z.object({ ...Base, kind: z.literal('pdf') }),
  z.object({ ...Base, kind: z.literal('unsupported') }),
  z.object({ ...Base, kind: z.literal('text'), text: z.string(), truncated: z.boolean() }),
  z.object({ ...Base, kind: z.literal('json'), text: z.string() }),
  z.object({ ...Base, kind: z.literal('csv'), rows: z.array(z.array(z.string())), truncated: z.boolean() }),
])

export default function AttachmentViewer({ assetId }: { assetId: string }) {
  const [p, setP] = useState<z.infer<typeof Preview> | null>(null)
  const [err, setErr] = useState(false)
  useEffect(() => {
    setP(null); setErr(false)
    api(`/api/v5/assets/${encodeURIComponent(assetId)}/preview`, Preview).then(setP).catch(() => setErr(true))
  }, [assetId])
  if (err) return <p role="alert">This file could not be previewed.</p>
  if (!p) return <div className="skeleton" role="status" aria-label="Loading preview" />
  return (
    <figure>
      <figcaption>{p.name} · {(p.size / 1024).toFixed(1)} KB · <a href={`/api/v5/assets/${encodeURIComponent(p.id)}`} download>Download</a></figcaption>
      {p.kind === 'image' && <AssetImage assetId={p.id} alt={p.name} />}
      {(p.kind === 'text' || p.kind === 'json') && <pre tabIndex={0} style={{ overflow: 'auto', maxHeight: '60vh' }}>{p.text}</pre>}
      {p.kind === 'csv' && (
        <div className="table-scroll" role="region" aria-label={`Preview of ${p.name}`} tabIndex={0}>
          <table>
            <thead><tr>{p.rows[0]?.map((c, i) => <th scope="col" key={i}>{c}</th>)}</tr></thead>
            <tbody>{p.rows.slice(1).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
      {('truncated' in p && p.truncated) && <p role="note">Showing the beginning of this file.</p>}
      {p.kind === 'pdf' && <p role="note">PDF preview is not available yet. Use Download.</p>}
      {p.kind === 'unsupported' && <p role="note">This file type cannot be previewed.</p>}
    </figure>
  )
}

The extension decides CSV and JSON handling, so a file named .csv with other content falls back to plain text instead of failing. The preview is bounded, so a huge upload costs the same as a small one.

9. Document tools for the agent loop

These give run_agent the ability to read and edit a document safely. Reading and proposing are low-risk. Direct writes require human approval. Everything the tools return goes through run_agent's untrusted fence.

python
# rama_server/agent/doc_tools.py
from __future__ import annotations
import asyncio
from pydantic import BaseModel, Field
from ..db import tx
from ..v5.docs.coauthor import DocWriter
from ..v5.docs.model import Replace
from ..v5.docs.service import BLOCKS, load, store_suggestion
from .loop import Tool

class NoArgs(BaseModel): pass
class BlockArg(BaseModel):
    block_id: str = Field(max_length=64)
class ProposeArgs(BaseModel):
    block_id: str = Field(max_length=64)
    new_text: str = Field(max_length=20_000)
    rationale: str = Field(default="", max_length=300)
class AppendArgs(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    heading: str = Field(max_length=200)
    paragraphs: list[str] = Field(min_length=1, max_length=20)

def make_doc_tools(doc_id: str, owner: str) -> dict[str, Tool]:
    def blocks():
        with tx() as db:
            return BLOCKS.validate_json(load(db, doc_id, owner)["blocks"])

    async def outline(_: NoArgs) -> str:
        bs = await asyncio.to_thread(blocks)
        return "\n".join(f"{b.id} [{b.type}] {b.text[:80]!r}" for b in bs) or "(empty document)"

    async def read_block(a: BlockArg) -> str:
        b = next((b for b in await asyncio.to_thread(blocks) if b.id == a.block_id), None)
        return b.text[:6000] if b else "No such block."

    async def propose(a: ProposeArgs) -> str:
        b = next((b for b in await asyncio.to_thread(blocks) if b.id == a.block_id), None)
        if not b:
            return "No such block."
        op = Replace(op="replace", id=b.id, text=a.new_text, base_rev=b.rev)      # rev read now, so it goes stale if the user edits
        sid = await asyncio.to_thread(store_suggestion, doc_id, owner, [op], author="rama", rationale=a.rationale)
        return f"Suggestion {sid} created. The user will review it."

    writer = DocWriter(doc_id, owner)
    async def append(a: AppendArgs) -> str:
        v = await writer.append_section(f"agent-{a.key}", a.heading, a.paragraphs)
        return f"Appended as version {v}."

    tools = [
        Tool("outline", "List block ids with a short preview.", NoArgs, outline),
        Tool("read_block", "Read the text of one block by id.", BlockArg, read_block),
        Tool("propose_replace", "Suggest new text for one block. The user must accept it.", ProposeArgs, propose),
        Tool("append_section", "Append a heading and paragraphs to the end of the document.", AppendArgs, append, needs_approval=True),
    ]
    return {t.name: t for t in tools}

Wire it like this: run_agent(llm, make_doc_tools(doc_id, user.id), goal, emit=job.emit, approve=ask_user). The approve callback becomes an SSE event and a confirm dialog in the panel, as before. If an append_section key collides with existing block ids, the tool fails and the agent sees "Tool error: AppError". Tell the agent in the goal prompt to use a fresh key.

10. Three-way merge for edit conflicts

When a save returns 409, the user's draft is kept but not merged. This word-level 3-way merge combines non-overlapping edits automatically and shows only the real conflicts.

ts
// src/lib/docs/merge3.ts
interface Hunk { start: number; end: number; text: string[] }        // replaces base[start:end] with text
export type Seg = { kind: 'ok'; text: string } | { kind: 'conflict'; mine: string; theirs: string }

const tok = (s: string) => s.match(/\s+|\S+/g) ?? []

function hunks(a: string[], b: string[]): Hunk[] {
  const n = a.length, m = b.length, w = m + 1
  const dp = new Uint32Array((n + 1) * w)
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    dp[i * w + j] = a[i] === b[j] ? dp[(i + 1) * w + j + 1] + 1 : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1])
  const out: Hunk[] = []
  let i = 0, j = 0, cur: Hunk | null = null
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { if (cur) { out.push(cur); cur = null } i++; j++; continue }
    cur ??= { start: i, end: i, text: [] }
    if (j < m && (i >= n || dp[i * w + j + 1] >= dp[(i + 1) * w + j])) cur.text.push(b[j++])
    else { cur.end = i + 1; i++ }
  }
  if (cur) out.push(cur)
  return out
}

const render = (B: string[], s: number, e: number, hs: Hunk[]) => {
  let out = '', p = s
  for (const h of hs) { out += B.slice(p, h.start).join('') + h.text.join(''); p = h.end }
  return out + B.slice(p, e).join('')
}

/** base = block text when the user started editing, mine = their draft, theirs = current server text. */
export function merge3(base: string, mine: string, theirs: string): Seg[] {
  const B = tok(base), M = tok(mine), T = tok(theirs)
  if (B.length * Math.max(M.length, T.length) > 4_000_000) return [{ kind: 'conflict', mine, theirs }]   // too big: let the user choose
  const hm = hunks(B, M), ht = hunks(B, T)
  const segs: Seg[] = []
  const ok = (t: string) => {
    if (!t) return
    const last = segs[segs.length - 1]
    if (last?.kind === 'ok') last.text += t; else segs.push({ kind: 'ok', text: t })
  }
  let pos = 0, a = 0, b = 0
  while (a < hm.length || b < ht.length) {
    const x = hm[a], y = ht[b]
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

# Artifact library search and pinning

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Owner-scoped FTS, pinning and bounded pagination.

## Rama integration review
Keep index updates transactional; owner filter mandatory. Reuse existing artifact store. Test reindex, deletion, isolation, Unicode and pagination.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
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
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

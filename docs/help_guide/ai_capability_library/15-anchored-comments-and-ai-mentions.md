# Anchored comments and @Rama

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Quote-based reanchoring and suggestion requests.

## Rama integration review
A mention is not permission to write. Route through normal review; revalidate selected range. Test reanchor/orphan, injection, cross-user visibility and rejection.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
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
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

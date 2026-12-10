# Document history, diff and restore

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Revision drawer, comparison and restore.

## Rama integration review
Restore should create a new revision. Keep test-only routes out of production. Test owner scope, immutable history and concurrent edits.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
1. Version history, diff and restore

The doc_ops log replays deterministically, because the author and revision come from the op's own version. Restore never rewrites history. It commits a new version that moves the document back to the old state.

python
# rama_server/v5/docs/history.py
from __future__ import annotations
from fastapi import Depends, Query
from pydantic import BaseModel
from ...auth import User, current_user
from ...db import tx
from ...errors import AppError
from .model import Block, Delete, Insert, Replace, apply_ops
from .router import router
from .service import BLOCKS, OPS, commit, load

def blocks_at(db, doc_id: str, version: int) -> list[Block]:
    blocks: list[Block] = []
    rows = db.execute("SELECT version, author, ops FROM doc_ops WHERE doc_id=? AND version<=? ORDER BY version",
                      (doc_id, version)).fetchall()
    for r in rows:
        blocks, _ = apply_ops(blocks, OPS.validate_json(r["ops"]), version=r["version"] - 1, author=r["author"])
    return blocks

def diff_blocks(a: list[Block], b: list[Block]) -> list[dict]:
    ai, bi = {x.id: x for x in a}, {x.id: x for x in b}
    out = []
    for x in a:
        y = bi.get(x.id)
        if y is None:
            out.append({"id": x.id, "kind": "removed", "before": x.text, "after": None})
        elif (y.text, y.type) != (x.text, x.type):
            out.append({"id": x.id, "kind": "changed", "before": x.text, "after": y.text})
    out += [{"id": y.id, "kind": "added", "before": None, "after": y.text} for y in b if y.id not in ai]
    return out

def restore_ops(current: list[Block], target: list[Block]) -> list:
    """Deletes first, then text fixes, then inserts. Limitation: block order and block type are not restored."""
    cur, tgt = {b.id: b for b in current}, {b.id: b for b in target}
    ops: list = []
    for b in current:
        if b.id not in tgt:
            ops.append(Delete(op="delete", id=b.id, base_rev=b.rev))
        elif tgt[b.id].text != b.text:
            ops.append(Replace(op="replace", id=b.id, text=tgt[b.id].text, base_rev=b.rev))
    prev = None
    for t in target:
        if t.id not in cur:
            ops.append(Insert(op="insert", block=t, after=prev))
        prev = t.id
    return ops

@router.get("/api/v5/docs/{doc_id}/versions")
def versions(doc_id: str, limit: int = Query(50, ge=1, le=200), user: User = Depends(current_user)):
    with tx() as db:
        load(db, doc_id, user.id)
        rows = db.execute("SELECT version, author, created_at FROM doc_ops WHERE doc_id=? ORDER BY version DESC LIMIT ?",
                          (doc_id, limit)).fetchall()
    return [dict(r) for r in rows]

@router.get("/api/v5/docs/{doc_id}/diff")
def diff(doc_id: str, frm: int = Query(alias="from", ge=0), to: int = Query(ge=0), user: User = Depends(current_user)):
    with tx() as db:
        load(db, doc_id, user.id)
        return diff_blocks(blocks_at(db, doc_id, frm), blocks_at(db, doc_id, to))

class RestoreIn(BaseModel):
    version: int

@router.post("/api/v5/docs/{doc_id}/restore")
def restore(doc_id: str, body: RestoreIn, user: User = Depends(current_user)):
    with tx() as db:                               # compute inside, commit outside: commit opens its own transaction
        row = load(db, doc_id, user.id)
        target = blocks_at(db, doc_id, body.version)
        current = BLOCKS.validate_json(row["blocks"])
    ops = restore_ops(current, target)
    if not ops:
        raise AppError(422, "nothing_to_restore", "The document already matches that version")
    return {"version": commit(doc_id, user.id, ops, author="user")}

Replay cost grows with history length. Add a snapshot row every 50 versions and start the replay from the nearest snapshot once docs get long.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

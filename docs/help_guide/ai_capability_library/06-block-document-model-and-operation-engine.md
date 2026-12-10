# Block document model and operation engine

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Stable blocks, revisions and pure insert/replace/delete operations.

## Rama integration review
Optional document pattern, not permission to create a second durable store. This is optimistic revisioning, not CRDT/OT. Test IDs, conflicts, limits, idempotency and ownership.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
1. Document model and op engine (pure, testable)
python
# rama_server/v5/docs/model.py
from __future__ import annotations
from typing import Annotated, Literal, Union
from pydantic import BaseModel, Field

Author = Literal["user", "rama", "agent"]
MAX_BLOCKS = 5000

class Block(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_:-]{1,64}$")
    type: Literal["paragraph", "heading", "code", "quote"] = "paragraph"
    text: str = Field(default="", max_length=50_000)
    author: Author = "user"          # always overwritten by the server
    rev: int = 0                     # version at which this block last changed

class Insert(BaseModel):
    op: Literal["insert"]
    block: Block
    after: str | None = None         # None = insert at the start

class Replace(BaseModel):
    op: Literal["replace"]
    id: str
    text: str = Field(max_length=50_000)
    base_rev: int                    # the block revision the editor saw

class Delete(BaseModel):
    op: Literal["delete"]
    id: str
    base_rev: int

Op = Annotated[Union[Insert, Replace, Delete], Field(discriminator="op")]

class Conflict(Exception):
    def __init__(self, ids: list[str], reason: str):
        super().__init__(reason)
        self.ids, self.reason = ids, reason

def apply_ops(blocks: list[Block], ops: list[Op], *, version: int, author: Author) -> tuple[list[Block], int]:
    """All-or-nothing. Returns (new_blocks, new_version). Author comes from the authenticated caller, never from the payload.
    Do not edit a block in the same batch that inserts it: its revision is only known after commit."""
    out = [b.model_copy() for b in blocks]
    new_v, stale = version + 1, []
    for o in ops:
        idx = {b.id: i for i, b in enumerate(out)}
        if isinstance(o, Insert):
            if o.block.id in idx:
                raise Conflict([o.block.id], "duplicate_id")
            if o.after is not None and o.after not in idx:
                raise Conflict([o.after], "missing_anchor")
            pos = 0 if o.after is None else idx[o.after] + 1
            out.insert(pos, o.block.model_copy(update={"author": author, "rev": new_v}))
            continue
        i = idx.get(o.id)
        if i is None or out[i].rev != o.base_rev:
            stale.append(o.id); continue
        if isinstance(o, Replace):
            out[i] = out[i].model_copy(update={"text": o.text, "author": author, "rev": new_v})
        else:
            del out[i]
    if stale:
        raise Conflict(stale, "stale_or_missing")
    if len(out) > MAX_BLOCKS:
        raise Conflict([], "too_large")
    return out, new_v
python
# append to MIGRATIONS in db.py
"""
CREATE TABLE docs (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 0, blocks TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE doc_ops (
  doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  version INTEGER NOT NULL, author TEXT NOT NULL, actor TEXT NOT NULL,
  ops TEXT NOT NULL, idem_key TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (doc_id, version)
);
CREATE UNIQUE INDEX ux_doc_ops_idem ON doc_ops(doc_id, idem_key) WHERE idem_key IS NOT NULL;
CREATE TABLE doc_suggestions (
  id TEXT PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
  author TEXT NOT NULL, ops TEXT NOT NULL, rationale TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

The doc_ops log gives you history, replay for SSE, and the raw material for version diffs. The unique idempotency index makes retries safe.

python
# tests/test_docs_model.py
import pytest
from rama_server.v5.docs.model import Block, Replace, Insert, apply_ops, Conflict

def test_stale_replace_conflicts_and_nothing_applies():
    blocks = [Block(id="a", text="x", rev=3)]
    with pytest.raises(Conflict):
        apply_ops(blocks, [Replace(op="replace", id="a", text="y", base_rev=2)], version=3, author="user")
    assert blocks[0].text == "x"

def test_author_is_set_by_server():
    b = Block(id="n", text="hi", author="user")
    out, v = apply_ops([], [Insert(op="insert", block=b, after=None)], version=0, author="agent")
    assert out[0].author == "agent" and v == 1
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

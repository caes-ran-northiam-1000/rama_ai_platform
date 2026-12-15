"""V5 Studio Resources — durable resource contract (local drafts graduate).

Surface: ``/api/v5/studio/resources*`` — owner-scoped CRUD for reusable
resources (directions, recipes, code blocks, prompts, templates, guides,
examples, checklists, workflows, reports, research notes, knowledge
resources). Documents remain canonical via ``/api/v5/documents`` and are
NOT duplicated here.

Flag-gated: 404 while ``v5.studio_resources`` is off. Auth: session or
API key; reads ``knowledge:read``, mutations ``knowledge:write``.
Owner scoping enforced in SQL — cross-owner ids resolve as 404.
"""
from __future__ import annotations

from ..data_paths import store_path
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_user
from ..v5.flags import v5_flag_enabled

router = APIRouter(tags=["v5-studio-resources"])

FLAG = "v5.studio_resources"
SCHEMA_VERSION = "v5.studio_resources/1"
TYPES = {
    "directions", "suggestions", "code blocks", "code templates",
    "recipes", "prompts", "templates", "guides", "examples",
    "checklists", "workflows", "reports", "research notes",
    "knowledge resources",
}


def _db(request: Request) -> sqlite3.Connection:
    root = Path(request.app.state.settings.data_root)
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        store_path(root, "v5", "v5_studio.sqlite3"),
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_resources(
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, type TEXT NOT NULL,
        title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL DEFAULT '', language TEXT,
        tags TEXT NOT NULL DEFAULT '[]', pinned INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sr_owner ON studio_resources(owner_id)")
    return conn


def _conn(request: Request):
    """Per-request sqlite connection — always closed (no lock leaks)."""
    conn = _db(request)
    try:
        yield conn
    finally:
        conn.close()


def _require(request: Request, scope: str) -> Principal:
    if not v5_flag_enabled(request.app.state.settings, FLAG):
        raise HTTPException(status_code=404, detail="Not found.")
    p = require_user(request)
    if scope == "write" and not p.has_scope("knowledge:write"):
        raise HTTPException(status_code=403, detail="Forbidden.")
    return p


def _row(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"], "type": r["type"], "title": r["title"],
        "description": r["description"], "content": r["content"],
        "language": r["language"], "tags": json.loads(r["tags"]),
        "pinned": bool(r["pinned"]), "durable": True,
        "created_at": r["created_at"], "updated_at": r["updated_at"],
        "schema_version": SCHEMA_VERSION,
    }


class ResourceIn(BaseModel):
    type: str
    title: str = Field(min_length=1, max_length=300)
    description: str = ""
    content: str = ""
    language: str | None = None
    tags: list[str] = Field(default_factory=list)


@router.get("/api/v5/studio/resources")
def list_resources(request: Request, conn: sqlite3.Connection = Depends(_conn), type: str | None = Query(None),
                   pinned: bool | None = Query(None), limit: int = Query(200, le=500)):
    p = _require(request, "read")
    sql = "SELECT * FROM studio_resources WHERE owner_id=?"
    args: list[Any] = [p.user_id]
    if type:
        if type not in TYPES:
            raise HTTPException(422, "invalid resource type")
        sql += " AND type=?"; args.append(type)
    if pinned is not None:
        sql += " AND pinned=?"; args.append(1 if pinned else 0)
    sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ?"; args.append(limit)
    return {"items": [_row(r) for r in conn.execute(sql, args)],
            "schema_version": SCHEMA_VERSION}


@router.post("/api/v5/studio/resources", status_code=201)
def create_resource(request: Request, body: ResourceIn, conn: sqlite3.Connection = Depends(_conn)):
    p = _require(request, "write")
    if body.type not in TYPES:
        raise HTTPException(422, "invalid resource type")
    now = time.time()
    rid = f"sres_{uuid.uuid4().hex[:16]}"
    conn.execute("""INSERT INTO studio_resources
        (id,owner_id,type,title,description,content,language,tags,pinned,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,0,?,?)""",
        (rid, p.user_id, body.type, body.title.strip(), body.description,
         body.content, body.language, json.dumps(body.tags[:20]), now, now))
    conn.commit()
    return _row(conn.execute("SELECT * FROM studio_resources WHERE id=?", (rid,)).fetchone())


@router.get("/api/v5/studio/resources/{rid}")
def get_resource(request: Request, rid: str, conn: sqlite3.Connection = Depends(_conn)):
    p = _require(request, "read")
    r = conn.execute("SELECT * FROM studio_resources WHERE id=? AND owner_id=?",
                     (rid, p.user_id)).fetchone()
    if not r:
        raise HTTPException(404, "Not found.")
    return _row(r)


@router.patch("/api/v5/studio/resources/{rid}")
def update_resource(request: Request, rid: str, body: ResourceIn, conn: sqlite3.Connection = Depends(_conn)):
    p = _require(request, "write")
    cur = conn.execute("""UPDATE studio_resources SET type=?,title=?,description=?,
        content=?,language=?,tags=?,updated_at=? WHERE id=? AND owner_id=?""",
        (body.type, body.title.strip(), body.description, body.content,
         body.language, json.dumps(body.tags[:20]), time.time(), rid, p.user_id))
    if cur.rowcount == 0:
        raise HTTPException(404, "Not found.")
    conn.commit()
    return _row(conn.execute("SELECT * FROM studio_resources WHERE id=?", (rid,)).fetchone())


@router.delete("/api/v5/studio/resources/{rid}", status_code=204)
def delete_resource(request: Request, rid: str, conn: sqlite3.Connection = Depends(_conn)):
    p = _require(request, "write")
    cur = conn.execute("DELETE FROM studio_resources WHERE id=? AND owner_id=?",
                       (rid, p.user_id))
    if cur.rowcount == 0:
        raise HTTPException(404, "Not found.")
    conn.commit()


@router.post("/api/v5/studio/resources/{rid}/pin")
def pin_resource(request: Request, rid: str, conn: sqlite3.Connection = Depends(_conn)):
    p = _require(request, "write")
    cur = conn.execute("UPDATE studio_resources SET pinned=1-pinned,updated_at=? WHERE id=? AND owner_id=?",
                       (time.time(), rid, p.user_id))
    if cur.rowcount == 0:
        raise HTTPException(404, "Not found.")
    conn.commit()
    return _row(conn.execute("SELECT * FROM studio_resources WHERE id=?", (rid,)).fetchone())

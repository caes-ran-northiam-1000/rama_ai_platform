"""V5 Shelf Notes — personal knowledge store (WP-19).

Implements the Phase-4 blueprint's narrow persistence/promotion slice:

- ``ShelfNote`` rows with owner scope (``owner_id IS NULL`` = GLOBAL,
  visible to every authenticated principal; non-NULL = personal to that
  owner), lifecycle ``status`` (``draft``/``published``/``archived``),
  tags, authoring ``origin`` and a JSON ``provenance`` link list.
- ``ShelfNoteRevision`` rows form an append-only revision chain — every
  content edit creates revision N+1; ``restore`` copies an old revision
  forward as a NEW revision (history is never rewritten).
- Promotion is a first-class, auditable record on the note
  (``promotion`` JSON: active/revoked, target revision, actor, timestamp).
  Promotion always points at a SPECIFIC revision; if the note is edited
  afterwards the record goes ``stale`` instead of silently tracking.

Promotion boundary (blueprint §1.2/§3.3 — no hidden epistemic upgrade):

- ``capture()`` is the ONLY automated/inbox path. It always lands
  ``status='draft'``, ``origin='capture'`` and can never write a
  promotion record — there is no parameter that changes that.
- ``promote_evidence()`` is the explicit user action that turns research
  evidence (or any typed resource reference) into a personal knowledge
  note: ``status='published'``, ``origin='promotion'``, provenance
  entries preserving the source ref + revision, and an active promotion
  record. Nothing calls it implicitly.
- Model/agent output can never promote itself: every public method takes
  an ``actor`` mapping and enforces owner/admin authorization.

Storage: dedicated sqlite ``v5_shelf_notes.sqlite3`` under
``settings.data_root`` (service-owned DB per ADR-05 — NOT platform_db).
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator, Mapping

from .. import dbutil

log = logging.getLogger("rama.v5.shelf_notes")

SCHEMA_VERSION = 1
STORE_NAME = "v5_shelf_notes"

STATUSES = frozenset({"draft", "published", "archived"})

#: Legal lifecycle edges. ``archived`` is hidden from default list views
#: but fully recoverable; there is no delete-status — deletion is a
#: separate owner-only hard delete (``delete()``).
_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"published", "archived"}),
    "published": frozenset({"draft", "archived"}),
    "archived": frozenset({"published", "draft"}),
}

MAX_TITLE = 500
MAX_TAGS = 50
MAX_TAG_LEN = 100
MAX_LIST = 1000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS shelf_folders (
    folder_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    name TEXT NOT NULL,
    parent_id TEXT,                -- NULL for root folders
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    FOREIGN KEY (parent_id) REFERENCES shelf_folders(folder_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_shelf_folders_owner ON shelf_folders(owner_id, parent_id);

CREATE TABLE IF NOT EXISTS shelf_notes (
    note_id TEXT PRIMARY KEY,
    owner_id TEXT,                -- NULL = GLOBAL note (admin-curated)
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]',
    origin TEXT NOT NULL,         -- manual|capture|promotion
    provenance TEXT NOT NULL DEFAULT '[]',
    promotion TEXT,               -- JSON promotion record or NULL
    folder_id TEXT,               -- Folder organization
    sort_order INTEGER DEFAULT 0, -- Custom sort order within folder
    icon TEXT,                    -- short emoji/icon glyph for the note
    shared_with TEXT NOT NULL DEFAULT '[]',  -- JSON [user_id] read+comment share list
    current_revision INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    FOREIGN KEY (folder_id) REFERENCES shelf_folders(folder_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_shelf_notes_owner ON shelf_notes(owner_id, status);
CREATE INDEX IF NOT EXISTS idx_shelf_notes_folder ON shelf_notes(folder_id, sort_order);

CREATE TABLE IF NOT EXISTS shelf_note_collections (
    collection_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shelf_collections_owner
    ON shelf_note_collections(owner_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS shelf_note_collection_members (
    collection_id TEXT NOT NULL REFERENCES shelf_note_collections(collection_id) ON DELETE CASCADE,
    note_id TEXT NOT NULL REFERENCES shelf_notes(note_id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (collection_id, note_id)
);
CREATE INDEX IF NOT EXISTS idx_shelf_collection_members_note
    ON shelf_note_collection_members(note_id);

CREATE TABLE IF NOT EXISTS shelf_note_revisions (
    note_id TEXT NOT NULL REFERENCES shelf_notes(note_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    parent_revision INTEGER,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    author_id TEXT NOT NULL,
    origin TEXT NOT NULL,
    change_summary TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    PRIMARY KEY (note_id, revision)
);

CREATE TABLE IF NOT EXISTS shelf_note_references (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_note_id TEXT NOT NULL REFERENCES shelf_notes(note_id) ON DELETE CASCADE,
    to_note_id TEXT NOT NULL REFERENCES shelf_notes(note_id) ON DELETE CASCADE,
    link_type TEXT NOT NULL DEFAULT 'wiki',  -- wiki, manual, etc.
    created_at REAL NOT NULL,
    UNIQUE(from_note_id, to_note_id)
);
CREATE INDEX IF NOT EXISTS idx_shelf_note_refs_from ON shelf_note_references(from_note_id);
CREATE INDEX IF NOT EXISTS idx_shelf_note_refs_to ON shelf_note_references(to_note_id);

CREATE TABLE IF NOT EXISTS shelf_note_comments (
    comment_id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES shelf_notes(note_id) ON DELETE CASCADE,
    author_id TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at REAL NOT NULL,
    edited_at REAL
);
CREATE INDEX IF NOT EXISTS idx_shelf_comments_note ON shelf_note_comments(note_id, created_at);

CREATE TABLE IF NOT EXISTS shelf_note_attachments (
    att_id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES shelf_notes(note_id) ON DELETE CASCADE,
    owner_id TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,             -- file | link | image
    path TEXT,                      -- storage path for file/image
    url TEXT,                       -- external URL for link kind
    content_type TEXT,
    size INTEGER DEFAULT 0,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shelf_att_note ON shelf_note_attachments(note_id);
"""


# ---------------------------------------------------------------------------
# errors (router maps these onto HTTP statuses; messages never leak scope)
# ---------------------------------------------------------------------------

class ShelfNoteError(Exception):
    """Base error; ``status_code`` is the HTTP mapping hint."""
    status_code = 400


class NoteNotFoundError(ShelfNoteError):
    status_code = 404


class NoteAccessError(ShelfNoteError):
    status_code = 403


class RevisionConflictError(ShelfNoteError):
    """Optimistic-concurrency miss: ``expected_revision`` did not match the
    note's ``current_revision``. Maps to HTTP 409."""
    status_code = 409


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def _loads(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------

class ShelfNoteService:
    """Owner-scoped shelf-note store + promotion workflow.

    Actor mapping (same convention as the v4 memory services)::

        {"user_id": str, "is_admin": bool, "role": str|None}

    ``user_id`` is required for every call. Global notes (``owner_id
    IS NULL``) are readable by all authenticated actors but writable only
    by admins — mirrors the knowledge-collection NULL-owner convention.
    """

    def __init__(self, db_path: str | Path):
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            # migrate pre-folders DBs BEFORE _SCHEMA: its index on
            # (folder_id, sort_order) fails on tables lacking the columns,
            # and CREATE TABLE IF NOT EXISTS never alters existing tables
            for table, col, decl in (
                    ("shelf_notes", "folder_id", "TEXT"),
                    ("shelf_notes", "sort_order", "INTEGER DEFAULT 0"),
                    ("shelf_notes", "icon", "TEXT"),
                    ("shelf_notes", "shared_with", "TEXT NOT NULL DEFAULT '[]'")):
                cols = {r[1] for r in conn.execute(
                    f"PRAGMA table_info({table})")}
                if cols and col not in cols:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            conn.executescript(_SCHEMA)
            dbutil.stamp_schema_version(conn, STORE_NAME, SCHEMA_VERSION)
            conn.commit()

    # -- plumbing ---------------------------------------------------------

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self._path, row_factory=sqlite3.Row,
                              wal=True, foreign_keys=True)
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _actor(actor: Mapping[str, Any]) -> tuple[str, bool]:
        uid = str(actor.get("user_id") or "").strip()
        if not uid:
            raise NoteAccessError("An authenticated actor is required.")
        return uid, bool(actor.get("is_admin") or actor.get("role") == "admin")

    @staticmethod
    def _now() -> float:
        return time.time()

    @staticmethod
    def _clean_tags(tags: Any) -> list[str]:
        if tags is None:
            return []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        out: list[str] = []
        for t in tags:
            t = str(t).strip()
            if not t:
                continue
            if len(t) > MAX_TAG_LEN:
                raise ValueError(f"tag exceeds {MAX_TAG_LEN} chars")
            if t not in out:
                out.append(t)
            if len(out) >= MAX_TAGS:
                break
        return out

    @staticmethod
    def _check_body(body: Any) -> str:
        return "" if body is None else str(body)

    @staticmethod
    def _check_icon(icon: Any) -> str | None:
        if icon is None:
            return None
        icon = str(icon).strip()
        if not icon:
            return None
        if len(icon) > 32:
            raise ValueError("icon exceeds 32 chars")
        return icon

    @staticmethod
    def _check_title(title: Any) -> str:
        title = str(title or "").strip()
        if not title:
            raise ValueError("title is required")
        if len(title) > MAX_TITLE:
            raise ValueError(f"title exceeds {MAX_TITLE} chars")
        return title

    # -- row → dict ---------------------------------------------------------

    @staticmethod
    def _note_dict(row: sqlite3.Row, body: str | None = None) -> dict[str, Any]:
        note = {
            "note_id": row["note_id"],
            "owner_id": row["owner_id"],           # None = GLOBAL
            "scope": "global" if row["owner_id"] is None else "personal",
            "title": row["title"],
            "status": row["status"],
            "tags": _loads(row["tags"], []),
            "origin": row["origin"],
            "provenance": _loads(row["provenance"], []),
            "promotion": _loads(row["promotion"], None),
            "folder_id": row["folder_id"] if "folder_id" in row.keys() else None,
            "sort_order": int(row["sort_order"]) if "sort_order" in row.keys() else 0,
            "icon": row["icon"] if "icon" in row.keys() else None,
            "shared_with": _loads(row["shared_with"], [])
                if "shared_with" in row.keys() else [],
            "current_revision": int(row["current_revision"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        promo = note["promotion"]
        if isinstance(promo, dict):
            # Truthful staleness: promotion pins a revision; a later edit
            # makes the promoted snapshot differ from the current note.
            promo["stale"] = int(promo.get("revision") or 0) != note["current_revision"]
        if body is not None:
            note["body"] = body
        return note

    def _fetch(self, conn: sqlite3.Connection, note_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM shelf_notes WHERE note_id=?", (note_id,)).fetchone()

    @staticmethod
    def _shared(row: sqlite3.Row, uid: str) -> bool:
        """True when ``uid`` appears in the note's shared_with list."""
        try:
            return uid in _loads(row["shared_with"], [])
        except (KeyError, IndexError):
            return False

    def _visible(self, row: sqlite3.Row, uid: str, is_admin: bool) -> bool:
        """Read scope: owner, admin, GLOBAL note, or explicitly shared."""
        if row["owner_id"] is None or is_admin:
            return True
        return row["owner_id"] == uid or self._shared(row, uid)

    def _writable(self, row: sqlite3.Row, uid: str, is_admin: bool) -> bool:
        """Write scope: personal → owner only; global → admin only."""
        if row["owner_id"] is None:
            return is_admin
        return row["owner_id"] == uid

    def _require_note(self, conn: sqlite3.Connection, actor: Mapping[str, Any],
                      note_id: str, *, write: bool = False) -> sqlite3.Row:
        uid, is_admin = self._actor(actor)
        row = self._fetch(conn, note_id)
        if row is None:
            raise NoteNotFoundError("Note not found.")
        ok = self._writable(row, uid, is_admin) if write else self._visible(row, uid, is_admin)
        if not ok:
            # 404 for reads (existence never leaks); 403 for writes on a
            # note the actor can already see but does not own.
            if write and self._visible(row, uid, is_admin):
                raise NoteAccessError("Only the note owner can modify it.")
            raise NoteNotFoundError("Note not found.")
        return row

    def _current_body(self, conn: sqlite3.Connection, note_id: str,
                      revision: int | None = None) -> str:
        rev = revision if revision is not None else self._fetch(
            conn, note_id)["current_revision"]
        r = conn.execute(
            "SELECT body FROM shelf_note_revisions WHERE note_id=? AND revision=?",
            (note_id, rev)).fetchone()
        return str(r["body"]) if r else ""

    def _insert_revision(self, conn: sqlite3.Connection, *, note_id: str,
                         revision: int, parent: int | None, title: str,
                         body: str, author_id: str, origin: str,
                         change_summary: str) -> None:
        conn.execute(
            "INSERT INTO shelf_note_revisions (note_id, revision,"
            " parent_revision, title, body, author_id, origin,"
            " change_summary, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (note_id, revision, parent, title, body, author_id, origin,
             change_summary, self._now()))

    # -- core create --------------------------------------------------------

    def _create(self, actor: Mapping[str, Any], *, title: str, body: str,
                tags: Any, scope: str, origin: str, status: str,
                provenance: list[dict[str, Any]],
                promotion: dict[str, Any] | None,
                folder_id: str | None = None,
                icon: str | None = None) -> dict[str, Any]:
        uid, is_admin = self._actor(actor)
        title = self._check_title(title)
        body = self._check_body(body)
        tags = self._clean_tags(tags)
        icon = self._check_icon(icon)
        if status not in STATUSES:
            raise ValueError(f"invalid status {status!r}")
        if scope == "global":
            if not is_admin:
                raise NoteAccessError("Only admins can create global notes.")
            owner_id = None
        elif scope == "personal":
            owner_id = uid
        else:
            raise ValueError("scope must be 'personal' or 'global'")

        # Validate folder ownership if provided
        if folder_id:
            with self._connect() as conn:
                folder = conn.execute(
                    "SELECT owner_id FROM shelf_folders WHERE folder_id=?",
                    (folder_id,)).fetchone()
                if not folder:
                    raise ValueError("Folder not found")
                if folder["owner_id"] != uid and not is_admin:
                    raise NoteAccessError("Cannot add note to another user's folder")

        note_id = f"sn_{uuid.uuid4().hex[:20]}"
        now = self._now()
        prov = list(provenance)
        # Every note records its own origin link — authorship is never
        # implied by content alone.
        prov.insert(0, {"kind": "origin", "origin": origin,
                        "actor": uid, "at": now})
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO shelf_notes (note_id, owner_id, title, status,"
                " tags, origin, provenance, promotion, folder_id, sort_order,"
                " icon, current_revision, created_by, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (note_id, owner_id, title, status, _dumps(tags), origin,
                 _dumps(prov), _dumps(promotion) if promotion else None,
                 folder_id, 0, icon, 1, uid, now, now))
            self._insert_revision(
                conn, note_id=note_id, revision=1, parent=None, title=title,
                body=body, author_id=uid, origin=origin,
                change_summary="created")
            self._update_references(conn, note_id, body)
            conn.commit()
            row = self._fetch(conn, note_id)
            return self._note_dict(row, body=body)

    # -- public API ---------------------------------------------------------

    def create(self, actor: Mapping[str, Any], *, title: str, body: str = "",
               tags: Any = (), scope: str = "personal",
               change_summary: str = "", folder_id: str | None = None,
               icon: str | None = None) -> dict[str, Any]:
        """Manual note creation. Lands as ``draft`` — saving never promotes."""
        return self._create(actor, title=title, body=body, tags=tags,
                            scope=scope, origin="manual", status="draft",
                            provenance=[], promotion=None, folder_id=folder_id,
                            icon=icon)

    def capture(self, actor: Mapping[str, Any], *, title: str, body: str = "",
                tags: Any = (), source: Mapping[str, Any] | None = None,
                captured_by: str = "user") -> dict[str, Any]:
        """Inbox/automated capture. HARD BOUNDARY: always ``draft``,
        ``origin='capture'``, no promotion record — automated capture can
        never promote content into personal knowledge."""
        uid, _ = self._actor(actor)
        prov: list[dict[str, Any]] = [{
            "kind": "capture",
            "captured_by": str(captured_by or "unknown"),
            "actor": uid,
            "at": self._now(),
        }]
        if source:
            prov.append({"kind": "capture_source",
                         "ref": _source_ref(source),
                         "revision": _source_revision(source),
                         "at": self._now()})
        return self._create(actor, title=title, body=body, tags=tags,
                            scope="personal", origin="capture",
                            status="draft", provenance=prov, promotion=None)

    def promote_evidence(self, actor: Mapping[str, Any], *, evidence: Any,
                         title: str, body: str = "", tags: Any = (),
                         collection_id: str | None = None,
                         rationale: str = "") -> dict[str, Any]:
        """EXPLICIT promotion: research evidence → personal knowledge note.

        This is the only path that converts external evidence into a
        curated personal note. It requires a real user actor (no system
        principal), preserves the evidence ref + revision in provenance,
        lands ``published`` and records an active promotion pinned to
        revision 1. Automated callers must use :meth:`capture` instead —
        which can never reach this state.
        """
        uid, _ = self._actor(actor)
        if actor.get("via") == "system" or actor.get("user_id") in (None, "", "system"):
            raise NoteAccessError("Promotion requires an explicit user action.")
        ref = _source_ref(evidence)
        rev = _source_revision(evidence)
        now = self._now()
        prov = [
            {"kind": "promotion_source", "ref": ref, "revision": rev,
             "promoted_by": uid, "at": now},
        ]
        promotion = {"status": "active", "collection_id": collection_id,
                     "revision": 1, "promoted_by": uid, "at": now,
                     "rationale": str(rationale or "")[:2000]}
        return self._create(actor, title=title, body=body, tags=tags,
                            scope="personal", origin="promotion",
                            status="published", provenance=prov,
                            promotion=promotion)

    def get(self, actor: Mapping[str, Any], note_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id)
            return self._note_dict(row, body=self._current_body(conn, note_id))

    _SORT_ORDERS = {
        "updated": "updated_at DESC",
        "created": "created_at DESC",
        "title": "title COLLATE NOCASE ASC, updated_at DESC",
        "manual": "sort_order ASC, updated_at DESC",
    }

    def list(self, actor: Mapping[str, Any], *, status: str | None = None,
             tag: str | None = None, tags: list[str] | None = None,
             tags_mode: str = "or", include_archived: bool = False,
             search: str | None = None, created_after: float | None = None,
             created_before: float | None = None, sort: str = "updated",
             limit: int = 200, offset: int = 0) -> list[dict[str, Any]]:
        """Owner's personal notes + GLOBAL notes. Archived notes are hidden
        unless ``status='archived'`` or ``include_archived=True``.

        Args:
            search: Full-text search across title and current body
            tags: List of tags to filter by
            tags_mode: 'and' (all tags must match) or 'or' (any tag matches)
            created_after: Unix timestamp for lower bound
            created_before: Unix timestamp for upper bound
            sort: 'updated' (default), 'created', 'title' or 'manual'
                  (folder sort_order, then updated)
        """
        uid, is_admin = self._actor(actor)
        limit = max(1, min(int(limit), MAX_LIST))
        offset = max(0, int(offset))
        order = self._SORT_ORDERS.get(sort, self._SORT_ORDERS["updated"])
        clauses = ["(owner_id = ? OR owner_id IS NULL"
                   " OR shared_with LIKE ?)"]
        params: list[Any] = [uid, f'%"{uid}"%']
        if is_admin:
            clauses = ["1=1"]
            params = []
        if status in STATUSES:
            clauses.append("status = ?")
            params.append(status)
        elif not include_archived:
            clauses.append("status != 'archived'")
        if search:
            # Match title OR the current revision's body. LIKE wildcards
            # in the user term are escaped (ESCAPE '\').
            term = (str(search).replace("\\", "\\\\")
                    .replace("%", "\\%").replace("_", "\\_"))
            like = f"%{term}%"
            clauses.append(
                "(title LIKE ? ESCAPE '\\' OR EXISTS ("
                "SELECT 1 FROM shelf_note_revisions r"
                " WHERE r.note_id = shelf_notes.note_id"
                " AND r.revision = shelf_notes.current_revision"
                " AND r.body LIKE ? ESCAPE '\\'))")
            params.extend([like, like])
        if created_after is not None:
            clauses.append("created_at >= ?")
            params.append(created_after)
        if created_before is not None:
            clauses.append("created_at <= ?")
            params.append(created_before)
        where = " AND ".join(clauses)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM shelf_notes WHERE {where}"
                f" ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset)).fetchall()
            out = []
            for r in rows:
                d = self._note_dict(r)
                # Legacy single tag filter
                if tag and tag not in d["tags"]:
                    continue
                # Multi-tag filtering
                if tags:
                    note_tags = set(d["tags"])
                    if tags_mode == "and":
                        if not set(tags).issubset(note_tags):
                            continue
                    else:  # or mode
                        if not any(t in note_tags for t in tags):
                            continue
                out.append(d)
            return out

    @staticmethod
    def _check_expected(row: sqlite3.Row, expected_revision: int | None) -> None:
        """Optimistic concurrency: when the caller pins ``expected_revision``
        the write is rejected if the note has moved on (HTTP 409 upstream)."""
        if expected_revision is None:
            return
        current = int(row["current_revision"])
        if int(expected_revision) != current:
            raise RevisionConflictError(
                f"note is at revision {current}; expected {expected_revision}")

    def update(self, actor: Mapping[str, Any], note_id: str, *,
               title: str | None = None, body: str | None = None,
               tags: Any = None, icon: str | None = None,
               change_summary: str = "",
               expected_revision: int | None = None) -> dict[str, Any]:
        """Edit title/body/tags. ALWAYS appends a new revision — the prior
        revision chain is preserved verbatim (non-destructive editing).
        ``expected_revision`` opts into optimistic concurrency (409-style
        ``RevisionConflictError`` on mismatch)."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)
            self._check_expected(row, expected_revision)
            if row["status"] == "archived":
                raise ValueError("archived notes are read-only; restore first")
            new_title = self._check_title(title) if title is not None else row["title"]
            new_body = self._check_body(body) if body is not None else self._current_body(conn, note_id)
            new_tags = self._clean_tags(tags) if tags is not None else _loads(row["tags"], [])
            new_icon = self._check_icon(icon) if icon is not None else (
                row["icon"] if "icon" in row.keys() else None)
            new_rev = int(row["current_revision"]) + 1
            now = self._now()
            self._insert_revision(
                conn, note_id=note_id, revision=new_rev,
                parent=int(row["current_revision"]), title=new_title,
                body=new_body, author_id=uid, origin="edit",
                change_summary=str(change_summary or "")[:500])
            conn.execute(
                "UPDATE shelf_notes SET title=?, tags=?, icon=?, current_revision=?,"
                " updated_at=? WHERE note_id=?",
                (new_title, _dumps(new_tags), new_icon, new_rev, now, note_id))
            # Update wiki-link references
            self._update_references(conn, note_id, new_body)
            conn.commit()
            r = self._fetch(conn, note_id)
            return self._note_dict(r, body=new_body)

    def transition(self, actor: Mapping[str, Any], note_id: str,
                   status: str) -> dict[str, Any]:
        """Lifecycle move: draft ⇄ published, any → archived, archived →
        published/draft. Status changes never touch content or promotion."""
        if status not in STATUSES:
            raise ValueError(f"invalid status {status!r}")
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)
            current = row["status"]
            if status == current:
                return self._note_dict(row, body=self._current_body(conn, note_id))
            if status not in _TRANSITIONS[current]:
                raise ValueError(f"cannot transition {current} → {status}")
            conn.execute(
                "UPDATE shelf_notes SET status=?, updated_at=? WHERE note_id=?",
                (status, self._now(), note_id))
            conn.commit()
            r = self._fetch(conn, note_id)
            return self._note_dict(r, body=self._current_body(conn, note_id))

    def revisions(self, actor: Mapping[str, Any], note_id: str,
                  *, with_body: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            self._require_note(conn, actor, note_id)
            rows = conn.execute(
                "SELECT * FROM shelf_note_revisions WHERE note_id=?"
                " ORDER BY revision", (note_id,)).fetchall()
            out = []
            for r in rows:
                d = {"revision": r["revision"], "parent_revision": r["parent_revision"],
                     "title": r["title"], "author_id": r["author_id"],
                     "origin": r["origin"], "change_summary": r["change_summary"],
                     "created_at": r["created_at"]}
                if with_body:
                    d["body"] = r["body"]
                out.append(d)
            return out

    def revision(self, actor: Mapping[str, Any], note_id: str,
                 revision: int) -> dict[str, Any]:
        with self._connect() as conn:
            self._require_note(conn, actor, note_id)
            r = conn.execute(
                "SELECT * FROM shelf_note_revisions WHERE note_id=? AND revision=?",
                (note_id, int(revision))).fetchone()
            if r is None:
                raise NoteNotFoundError("Revision not found.")
            return {"revision": r["revision"], "parent_revision": r["parent_revision"],
                    "title": r["title"], "body": r["body"],
                    "author_id": r["author_id"], "origin": r["origin"],
                    "change_summary": r["change_summary"],
                    "created_at": r["created_at"]}

    def restore(self, actor: Mapping[str, Any], note_id: str,
                revision: int, *, change_summary: str = "",
                expected_revision: int | None = None) -> dict[str, Any]:
        """Restore an old revision NON-DESTRUCTIVELY: the restored content
        becomes a brand-new current revision; intervening history stays.
        ``expected_revision`` opts into optimistic concurrency."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)
            self._check_expected(row, expected_revision)
            if row["status"] == "archived":
                raise ValueError("archived notes are read-only; restore the note first")
            old = conn.execute(
                "SELECT * FROM shelf_note_revisions WHERE note_id=? AND revision=?",
                (note_id, int(revision))).fetchone()
            if old is None:
                raise NoteNotFoundError("Revision not found.")
            new_rev = int(row["current_revision"]) + 1
            now = self._now()
            self._insert_revision(
                conn, note_id=note_id, revision=new_rev,
                parent=int(row["current_revision"]), title=old["title"],
                body=old["body"], author_id=uid, origin="restore",
                change_summary=str(change_summary or f"restored rev {revision}")[:500])
            conn.execute(
                "UPDATE shelf_notes SET title=?, tags=?, current_revision=?,"
                " updated_at=? WHERE note_id=?",
                (old["title"], row["tags"], new_rev, now, note_id))
            self._update_references(conn, note_id, old["body"])
            conn.commit()
            r = self._fetch(conn, note_id)
            return self._note_dict(r, body=old["body"])

    # -- promotion (explicit, auditable, reversible) ------------------------

    def promote(self, actor: Mapping[str, Any], note_id: str, *,
                collection_id: str | None = None,
                rationale: str = "") -> dict[str, Any]:
        """Designate an existing note as promoted into the curated layer.
        Pins the CURRENT revision; later edits mark the record ``stale``.
        Revoked promotions may be re-activated; active ones must be
        revoked first."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)
            if row["status"] == "archived":
                raise ValueError("archived notes cannot be promoted")
            promo = _loads(row["promotion"], None)
            if isinstance(promo, dict) and promo.get("status") == "active":
                raise ValueError("note is already promoted; revoke first")
            record = {"status": "active", "collection_id": collection_id,
                      "revision": int(row["current_revision"]),
                      "promoted_by": uid, "at": self._now(),
                      "rationale": str(rationale or "")[:2000]}
            conn.execute(
                "UPDATE shelf_notes SET promotion=?, updated_at=? WHERE note_id=?",
                (_dumps(record), self._now(), note_id))
            conn.commit()
            r = self._fetch(conn, note_id)
            return self._note_dict(r, body=self._current_body(conn, note_id))

    def revoke_promotion(self, actor: Mapping[str, Any],
                         note_id: str) -> dict[str, Any]:
        """Revoke promotion WITHOUT deleting the note or its history."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)
            promo = _loads(row["promotion"], None)
            if not isinstance(promo, dict) or promo.get("status") != "active":
                raise ValueError("note has no active promotion")
            promo = dict(promo)
            promo.update({"status": "revoked", "revoked_by": uid,
                          "revoked_at": self._now()})
            conn.execute(
                "UPDATE shelf_notes SET promotion=?, updated_at=? WHERE note_id=?",
                (_dumps(promo), self._now(), note_id))
            conn.commit()
            r = self._fetch(conn, note_id)
            return self._note_dict(r, body=self._current_body(conn, note_id))

    # -- deletion ------------------------------------------------------------

    def delete(self, actor: Mapping[str, Any], note_id: str) -> bool:
        """Owner/admin hard delete (removes revisions too). Archive is the
        recoverable path; delete is explicit and final for this store."""
        with self._connect() as conn:
            self._require_note(conn, actor, note_id, write=True)
            conn.execute("DELETE FROM shelf_note_revisions WHERE note_id=?",
                         (note_id,))
            conn.execute("DELETE FROM shelf_notes WHERE note_id=?", (note_id,))
            conn.commit()
            return True

    # -- folder management ----------------------------------------------------

    def create_folder(self, actor: Mapping[str, Any], *, name: str,
                     parent_id: str | None = None) -> dict[str, Any]:
        """Create a folder for organizing notes."""
        uid, is_admin = self._actor(actor)
        name = str(name or "").strip()
        if not name:
            raise ValueError("folder name is required")
        if len(name) > 200:
            raise ValueError("folder name exceeds 200 chars")

        # Validate parent folder if provided
        if parent_id:
            with self._connect() as conn:
                parent = conn.execute(
                    "SELECT owner_id FROM shelf_folders WHERE folder_id=?",
                    (parent_id,)).fetchone()
                if not parent:
                    raise ValueError("Parent folder not found")
                if parent["owner_id"] != uid and not is_admin:
                    raise NoteAccessError("Cannot create folder in another user's folder")

        folder_id = f"sf_{uuid.uuid4().hex[:20]}"
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO shelf_folders (folder_id, owner_id, name, parent_id,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (folder_id, uid, name, parent_id, now, now))
            conn.commit()
            return {
                "folder_id": folder_id,
                "owner_id": uid,
                "name": name,
                "parent_id": parent_id,
                "created_at": now,
                "updated_at": now,
            }

    def list_folders(self, actor: Mapping[str, Any], *,
                     parent_id: str | None = None,
                     flat: bool = False) -> list[dict[str, Any]]:
        """List folders for the current user. ``flat=True`` returns the
        whole tree (every folder the user owns) for client-side nesting;
        otherwise only root folders (``parent_id`` given → that level)."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            if flat:
                rows = conn.execute(
                    "SELECT * FROM shelf_folders WHERE owner_id=?"
                    " ORDER BY name",
                    (uid,)).fetchall()
            elif parent_id:
                rows = conn.execute(
                    "SELECT * FROM shelf_folders WHERE owner_id=? AND parent_id=?"
                    " ORDER BY name",
                    (uid, parent_id)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM shelf_folders WHERE owner_id=? AND parent_id IS NULL"
                    " ORDER BY name",
                    (uid,)).fetchall()
            return [
                {
                    "folder_id": r["folder_id"],
                    "owner_id": r["owner_id"],
                    "name": r["name"],
                    "parent_id": r["parent_id"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    def list_collections(self, actor: Mapping[str, Any]) -> list[dict[str, Any]]:
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM shelf_note_collections WHERE owner_id=? ORDER BY updated_at DESC, name",
                (uid,)).fetchall()
            result = []
            for row in rows:
                members = conn.execute(
                    "SELECT n.note_id,n.title,n.status,n.folder_id,n.icon,n.current_revision,r.body "
                    "FROM shelf_note_collection_members m "
                    "JOIN shelf_notes n ON n.note_id=m.note_id "
                    "LEFT JOIN shelf_note_revisions r ON r.note_id=n.note_id AND r.revision=n.current_revision "
                    "WHERE m.collection_id=? AND (n.owner_id=? OR n.owner_id IS NULL OR n.note_id IN "
                    "(SELECT note_id FROM shelf_notes WHERE shared_with LIKE ?)) "
                    "ORDER BY m.sort_order,n.title", (row["collection_id"], uid, f'%"{uid}"%')).fetchall()
                result.append({"collection_id": row["collection_id"], "name": row["name"],
                    "created_at": row["created_at"], "updated_at": row["updated_at"],
                    "notes": [dict(item) for item in members]})
            return result

    def create_collection(self, actor: Mapping[str, Any], *, name: str,
                          note_ids: list[str]) -> dict[str, Any]:
        uid, _ = self._actor(actor)
        name = str(name or "").strip()
        if not name or len(name) > 200:
            raise ValueError("collection name is required and must be at most 200 characters")
        ids = list(dict.fromkeys(str(value) for value in note_ids if value))
        if not ids:
            raise ValueError("Choose at least one note for the collection")
        if len(ids) > MAX_LIST:
            raise ValueError("Too many notes in collection")
        collection_id = f"sc_{uuid.uuid4().hex[:20]}"
        now = self._now()
        with self._connect() as conn:
            for note_id in ids:
                note = self._fetch(conn, note_id)
                if not note:
                    raise ValueError("A selected note no longer exists")
                if note["owner_id"] not in (uid, None) and not self._shared(note, uid):
                    raise NoteAccessError("Cannot add another user's note to a collection")
            conn.execute("INSERT INTO shelf_note_collections VALUES (?,?,?,?,?)",
                         (collection_id, uid, name, now, now))
            conn.executemany("INSERT INTO shelf_note_collection_members(collection_id,note_id,sort_order) VALUES (?,?,?)",
                             [(collection_id, note_id, index) for index, note_id in enumerate(ids)])
            conn.commit()
        return {"collection_id": collection_id, "name": name, "created_at": now,
                "updated_at": now, "notes": ids}

    def update_collection(self, actor: Mapping[str, Any], collection_id: str, *,
                          name: str | None = None,
                          note_ids: list[str] | None = None) -> dict[str, Any]:
        """Rename a collection and/or replace its ordered note membership."""
        uid, _ = self._actor(actor)
        clean_name = str(name or "").strip() if name is not None else None
        if name is not None and (not clean_name or len(clean_name) > 200):
            raise ValueError("collection name is required and must be at most 200 characters")
        ids = list(dict.fromkeys(str(value) for value in (note_ids or []) if value)) if note_ids is not None else None
        if ids is not None and len(ids) > MAX_LIST:
            raise ValueError("Too many notes in collection")
        now = self._now()
        with self._connect() as conn:
            collection = conn.execute(
                "SELECT collection_id,name FROM shelf_note_collections WHERE collection_id=? AND owner_id=?",
                (collection_id, uid),
            ).fetchone()
            if not collection:
                raise NoteNotFoundError("Collection not found")
            if ids is not None:
                for note_id in ids:
                    note = self._fetch(conn, note_id)
                    if not note:
                        raise ValueError("A selected note no longer exists")
                    if note["owner_id"] not in (uid, None) and not self._shared(note, uid):
                        raise NoteAccessError("Cannot add another user's note to a collection")
            if clean_name is not None:
                conn.execute("UPDATE shelf_note_collections SET name=?,updated_at=? WHERE collection_id=?",
                             (clean_name, now, collection_id))
            else:
                conn.execute("UPDATE shelf_note_collections SET updated_at=? WHERE collection_id=?",
                             (now, collection_id))
            if ids is not None:
                conn.execute("DELETE FROM shelf_note_collection_members WHERE collection_id=?", (collection_id,))
                conn.executemany(
                    "INSERT INTO shelf_note_collection_members(collection_id,note_id,sort_order) VALUES (?,?,?)",
                    [(collection_id, note_id, index) for index, note_id in enumerate(ids)],
                )
            conn.commit()
        return {"collection_id": collection_id, "name": clean_name or collection["name"], "updated_at": now,
                "notes": ids}

    def update_folder(self, actor: Mapping[str, Any], folder_id: str,
                      *, name: str | None = None,
                      parent_id: str | None = None) -> dict[str, Any]:
        """Update folder name or parent."""
        uid, _ = self._actor(actor)
        name = str(name or "").strip() if name is not None else None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM shelf_folders WHERE folder_id=?",
                (folder_id,)).fetchone()
            if not row:
                raise NoteNotFoundError("Folder not found")
            if row["owner_id"] != uid:
                raise NoteAccessError("Only the folder owner can modify it")

            updates = []
            params = []
            if name:
                if not name:
                    raise ValueError("folder name cannot be empty")
                if len(name) > 200:
                    raise ValueError("folder name exceeds 200 chars")
                updates.append("name = ?")
                params.append(name)
            if parent_id is not None:
                # Validate parent folder
                if parent_id == folder_id:
                    raise ValueError("Cannot set folder as its own parent")
                parent = conn.execute(
                    "SELECT owner_id FROM shelf_folders WHERE folder_id=?",
                    (parent_id,)).fetchone()
                if not parent:
                    raise ValueError("Parent folder not found")
                if parent["owner_id"] != uid:
                    raise NoteAccessError("Cannot move to another user's folder")
                updates.append("parent_id = ?")
                params.append(parent_id)
            updates.append("updated_at = ?")
            params.append(self._now())
            params.append(folder_id)

            if updates:
                conn.execute(
                    f"UPDATE shelf_folders SET {', '.join(updates)} WHERE folder_id=?",
                    params)
                conn.commit()
            return self._folder_dict(conn.execute(
                "SELECT * FROM shelf_folders WHERE folder_id=?",
                (folder_id,)).fetchone())

    def delete_folder(self, actor: Mapping[str, Any], folder_id: str) -> bool:
        """Delete a folder and move its notes to root (or delete them)."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM shelf_folders WHERE folder_id=?",
                (folder_id,)).fetchone()
            if not row:
                raise NoteNotFoundError("Folder not found")
            if row["owner_id"] != uid:
                raise NoteAccessError("Only the folder owner can delete it")

            # Move notes in this folder to root (set folder_id to NULL)
            conn.execute(
                "UPDATE shelf_notes SET folder_id = NULL WHERE folder_id=?",
                (folder_id,))
            # Delete the folder (cascades to subfolders)
            conn.execute("DELETE FROM shelf_folders WHERE folder_id=?", (folder_id,))
            conn.commit()
            return True

    def move_note_to_folder(self, actor: Mapping[str, Any], note_id: str,
                            folder_id: str | None, sort_order: int = 0) -> dict[str, Any]:
        """Move a note to a folder (or to root with folder_id=None)."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)

            # Validate folder if provided
            if folder_id:
                folder = conn.execute(
                    "SELECT owner_id FROM shelf_folders WHERE folder_id=?",
                    (folder_id,)).fetchone()
                if not folder:
                    raise ValueError("Folder not found")
                if folder["owner_id"] != uid:
                    raise NoteAccessError("Cannot move note to another user's folder")

            conn.execute(
                "UPDATE shelf_notes SET folder_id=?, sort_order=?, updated_at=?"
                " WHERE note_id=?",
                (folder_id, sort_order, self._now(), note_id))
            conn.commit()
            return self._note_dict(conn.execute(
                "SELECT * FROM shelf_notes WHERE note_id=?",
                (note_id,)).fetchone(), body=self._current_body(conn, note_id))

    @staticmethod
    def _folder_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "folder_id": row["folder_id"],
            "owner_id": row["owner_id"],
            "name": row["name"],
            "parent_id": row["parent_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # -- reference management (wiki-links, backlinks) -------------------------

    @staticmethod
    def _extract_wiki_links(content: str) -> list[str]:
        """Extract [[note-title]] style wiki-links from content."""
        if not content:
            return []
        # Match [[title]] or [[title|alias]]
        pattern = r'\[\[([^\]|]+)(?:\|[^\]]+)?\]\]'
        matches = re.findall(pattern, content)
        return [m.strip() for m in matches if m.strip()]

    def _update_references(self, conn: sqlite3.Connection, note_id: str,
                          body: str) -> None:
        """Update references based on wiki-links in content."""
        # Extract wiki-links from body
        links = self._extract_wiki_links(body)

        # Get all notes to find matches by title
        notes = conn.execute(
            "SELECT note_id, title FROM shelf_notes WHERE owner_id IS NOT NULL"
        ).fetchall()

        # Create title -> note_id mapping
        title_to_id = {r["title"]: r["note_id"] for r in notes}

        # Find referenced note IDs
        referenced_ids = set()
        for link in links:
            if link in title_to_id and title_to_id[link] != note_id:
                referenced_ids.add(title_to_id[link])

        # Delete old references
        conn.execute(
            "DELETE FROM shelf_note_references WHERE from_note_id=?",
            (note_id,))

        # Insert new references
        now = self._now()
        for to_id in referenced_ids:
            conn.execute(
                "INSERT OR IGNORE INTO shelf_note_references"
                " (from_note_id, to_note_id, link_type, created_at)"
                " VALUES (?, ?, 'wiki', ?)",
                (note_id, to_id, now))

    def get_references(self, actor: Mapping[str, Any], note_id: str) -> dict[str, Any]:
        """Get outgoing references from a note."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            self._require_note(conn, actor, note_id)
            rows = conn.execute(
                """SELECT r.to_note_id, n.title, n.status
                   FROM shelf_note_references r
                   JOIN shelf_notes n ON r.to_note_id = n.note_id
                   WHERE r.from_note_id = ? AND (n.owner_id = ? OR n.owner_id IS NULL)
                   ORDER BY n.title""",
                (note_id, uid)).fetchall()
            return {
                "note_id": note_id,
                "references": [
                    {"note_id": r["to_note_id"], "title": r["title"], "status": r["status"]}
                    for r in rows
                ],
            }

    def get_backlinks(self, actor: Mapping[str, Any], note_id: str) -> dict[str, Any]:
        """Get incoming references (backlinks) to a note."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            self._require_note(conn, actor, note_id)
            rows = conn.execute(
                """SELECT r.from_note_id, n.title, n.status
                   FROM shelf_note_references r
                   JOIN shelf_notes n ON r.from_note_id = n.note_id
                   WHERE r.to_note_id = ? AND (n.owner_id = ? OR n.owner_id IS NULL)
                   ORDER BY n.title""",
                (note_id, uid)).fetchall()
            return {
                "note_id": note_id,
                "backlinks": [
                    {"note_id": r["from_note_id"], "title": r["title"], "status": r["status"]}
                    for r in rows
                ],
            }

    def get_graph(self, actor: Mapping[str, Any]) -> dict[str, Any]:
        """Get note graph for visualization (nodes and edges)."""
        uid, _ = self._actor(actor)
        with self._connect() as conn:
            # Get all visible notes as nodes
            notes = conn.execute(
                """SELECT note_id, title, status, folder_id
                   FROM shelf_notes
                   WHERE owner_id = ? OR owner_id IS NULL
                   ORDER BY title""",
                (uid,)).fetchall()

            nodes = [
                {"id": r["note_id"], "title": r["title"], "status": r["status"],
                 "folder_id": r["folder_id"]}
                for r in notes
            ]

            # Get all references as edges
            edges = conn.execute(
                """SELECT r.from_note_id, r.to_note_id, r.link_type
                   FROM shelf_note_references r
                   JOIN shelf_notes n1 ON r.from_note_id = n1.note_id
                   JOIN shelf_notes n2 ON r.to_note_id = n2.note_id
                   WHERE (n1.owner_id = ? OR n1.owner_id IS NULL)
                   AND (n2.owner_id = ? OR n2.owner_id IS NULL)""",
                (uid, uid)).fetchall()

            edges_data = [
                {"from": r["from_note_id"], "to": r["to_note_id"], "type": r["link_type"]}
                for r in edges
            ]

            return {"nodes": nodes, "edges": edges_data}

    # -- collaboration: comments, activity, sharing --------------------------

    MAX_COMMENT = 10_000

    def _can_comment(self, row: sqlite3.Row, uid: str, is_admin: bool) -> bool:
        """Comments allowed for owner/admin and users the note is shared with."""
        return (self._writable(row, uid, is_admin)
                or self._shared(row, uid))

    def add_comment(self, actor: Mapping[str, Any], note_id: str, *,
                    body: str) -> dict[str, Any]:
        uid, is_admin = self._actor(actor)
        body = str(body or "").strip()
        if not body:
            raise ValueError("comment body is required")
        if len(body) > self.MAX_COMMENT:
            raise ValueError("comment exceeds 10000 chars")
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id)
            if not self._can_comment(row, uid, is_admin):
                raise NoteAccessError("You cannot comment on this note.")
            cid = f"sc_{uuid.uuid4().hex[:20]}"
            now = self._now()
            conn.execute(
                "INSERT INTO shelf_note_comments (comment_id, note_id,"
                " author_id, body, created_at) VALUES (?,?,?,?,?)",
                (cid, note_id, uid, body, now))
            conn.commit()
            return {"comment_id": cid, "note_id": note_id,
                    "author_id": uid, "body": body,
                    "created_at": now, "edited_at": None}

    def list_comments(self, actor: Mapping[str, Any],
                      note_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            self._require_note(conn, actor, note_id)
            rows = conn.execute(
                "SELECT * FROM shelf_note_comments WHERE note_id=?"
                " ORDER BY created_at", (note_id,)).fetchall()
            return [{"comment_id": r["comment_id"], "note_id": r["note_id"],
                     "author_id": r["author_id"], "body": r["body"],
                     "created_at": r["created_at"],
                     "edited_at": r["edited_at"]} for r in rows]

    def delete_comment(self, actor: Mapping[str, Any], note_id: str,
                       comment_id: str) -> bool:
        uid, is_admin = self._actor(actor)
        with self._connect() as conn:
            self._require_note(conn, actor, note_id, write=True)
            row = conn.execute(
                "SELECT * FROM shelf_note_comments WHERE comment_id=?"
                " AND note_id=?", (comment_id, note_id)).fetchone()
            if not row:
                raise NoteNotFoundError("Comment not found.")
            if row["author_id"] != uid and not is_admin:
                raise NoteAccessError("Only the comment author can delete it.")
            conn.execute("DELETE FROM shelf_note_comments WHERE comment_id=?",
                         (comment_id,))
            conn.commit()
            return True

    def activity(self, actor: Mapping[str, Any],
                 note_id: str) -> list[dict[str, Any]]:
        """Per-note activity feed: revisions + comments, newest first."""
        with self._connect() as conn:
            self._require_note(conn, actor, note_id)
            revs = conn.execute(
                "SELECT revision, author_id, origin, change_summary,"
                " created_at FROM shelf_note_revisions WHERE note_id=?",
                (note_id,)).fetchall()
            comments = conn.execute(
                "SELECT comment_id, author_id, created_at FROM"
                " shelf_note_comments WHERE note_id=?", (note_id,)).fetchall()
        events = [
            {"kind": "revision", "at": r["created_at"],
             "actor": r["author_id"], "revision": r["revision"],
             "origin": r["origin"],
             "summary": r["change_summary"] or f"rev {r['revision']}"}
            for r in revs]
        events += [
            {"kind": "comment", "at": c["created_at"],
             "actor": c["author_id"], "comment_id": c["comment_id"],
             "summary": "commented"}
            for c in comments]
        events.sort(key=lambda e: e["at"], reverse=True)
        return events

    # -- sharing --------------------------------------------------------------

    def share(self, actor: Mapping[str, Any], note_id: str, *,
              user_id: str) -> dict[str, Any]:
        """Share a personal note with another user (read + comment). Only
        the owner may share; shared users never gain write access."""
        uid, _ = self._actor(actor)
        target = str(user_id or "").strip()
        if not target:
            raise ValueError("user_id is required")
        if target == uid:
            raise ValueError("cannot share a note with yourself")
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)
            shared = _loads(row["shared_with"], [])
            if target not in shared:
                shared.append(target)
            conn.execute(
                "UPDATE shelf_notes SET shared_with=?, updated_at=?"
                " WHERE note_id=?",
                (_dumps(shared), self._now(), note_id))
            conn.commit()
            r = self._fetch(conn, note_id)
            return self._note_dict(r, body=self._current_body(conn, note_id))

    def unshare(self, actor: Mapping[str, Any], note_id: str, *,
                user_id: str) -> dict[str, Any]:
        uid, _ = self._actor(actor)
        target = str(user_id or "").strip()
        with self._connect() as conn:
            row = self._require_note(conn, actor, note_id, write=True)
            shared = [u for u in _loads(row["shared_with"], [])
                      if u != target]
            conn.execute(
                "UPDATE shelf_notes SET shared_with=?, updated_at=?"
                " WHERE note_id=?",
                (_dumps(shared), self._now(), note_id))
            conn.commit()
            r = self._fetch(conn, note_id)
            return self._note_dict(r, body=self._current_body(conn, note_id))

    # -- attachments ------------------------------------------------------------

    MAX_ATTACHMENT = 10 * 1024 * 1024  # 10 MB

    def add_attachment(self, actor: Mapping[str, Any], note_id: str, *,
                       name: str, kind: str, path: str | None = None,
                       url: str | None = None, content_type: str | None = None,
                       size: int = 0) -> dict[str, Any]:
        uid, _ = self._actor(actor)
        name = str(name or "").strip()[:300]
        if not name:
            raise ValueError("attachment name is required")
        if kind not in ("file", "link", "image"):
            raise ValueError("kind must be file|link|image")
        if kind == "link" and not (url or "").strip():
            raise ValueError("link attachments require a url")
        with self._connect() as conn:
            self._require_note(conn, actor, note_id, write=True)
            att_id = f"sa_{uuid.uuid4().hex[:20]}"
            now = self._now()
            conn.execute(
                "INSERT INTO shelf_note_attachments (att_id, note_id,"
                " owner_id, name, kind, path, url, content_type, size,"
                " created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (att_id, note_id, uid, name, kind, path, url,
                 content_type, int(size), uid, now))
            conn.commit()
            return self._att_dict(conn.execute(
                "SELECT * FROM shelf_note_attachments WHERE att_id=?",
                (att_id,)).fetchone())

    @staticmethod
    def _att_dict(r: sqlite3.Row) -> dict[str, Any]:
        return {"att_id": r["att_id"], "note_id": r["note_id"],
                "name": r["name"], "kind": r["kind"], "path": r["path"],
                "url": r["url"], "content_type": r["content_type"],
                "size": int(r["size"]), "created_by": r["created_by"],
                "created_at": r["created_at"]}

    def list_attachments(self, actor: Mapping[str, Any],
                         note_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            self._require_note(conn, actor, note_id)
            rows = conn.execute(
                "SELECT * FROM shelf_note_attachments WHERE note_id=?"
                " ORDER BY created_at", (note_id,)).fetchall()
            return [self._att_dict(r) for r in rows]

    def get_attachment(self, actor: Mapping[str, Any], att_id: str,
                       ) -> tuple[dict[str, Any], Path]:
        """Resolve an attachment row + absolute file path (file/image kinds).
        Read scope follows the parent note's visibility."""
        with self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM shelf_note_attachments WHERE att_id=?",
                (att_id,)).fetchone()
            if not r:
                raise NoteNotFoundError("Attachment not found.")
            self._require_note(conn, actor, r["note_id"])
            d = self._att_dict(r)
        if d["kind"] == "link":
            return d, Path("")
        # path stored relative to service data dir
        base = self._path.parent / "shelf_attachments"
        fpath = base / Path(d["path"] or "").name
        return d, fpath

    def delete_attachment(self, actor: Mapping[str, Any], att_id: str) -> bool:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM shelf_note_attachments WHERE att_id=?",
                (att_id,)).fetchone()
            if not r:
                raise NoteNotFoundError("Attachment not found.")
            self._require_note(conn, actor, r["note_id"], write=True)
            conn.execute("DELETE FROM shelf_note_attachments WHERE att_id=?",
                         (att_id,))
            conn.commit()
        # best-effort file cleanup
        try:
            f = self._path.parent / "shelf_attachments" / Path(r["path"] or "").name
            if r["path"] and f.exists():
                f.unlink()
        except OSError:
            pass
        return True

    # -- statistics ---------------------------------------------------------

    def stats(self, actor: Mapping[str, Any]) -> dict[str, Any]:
        """Dashboard aggregates over the caller's visible notes: counts by
        status, top tags, notes created per day (last 30d) and promotion
        totals. Read-only; same visibility scope as ``list()``."""
        uid, is_admin = self._actor(actor)
        where = "1=1" if is_admin else "(owner_id = ? OR owner_id IS NULL)"
        params: list[Any] = [] if is_admin else [uid]
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT status, tags, promotion, created_at FROM shelf_notes"
                f" WHERE {where}", params).fetchall()
            rev_count = conn.execute(
                "SELECT COUNT(*) AS c FROM shelf_note_revisions r"
                " JOIN shelf_notes n ON r.note_id = n.note_id"
                f" WHERE {where.replace('owner_id', 'n.owner_id')}",
                params).fetchone()["c"]

        by_status: dict[str, int] = {}
        tag_counts: dict[str, int] = {}
        by_day: dict[str, int] = {}
        promoted = 0
        now = self._now()
        day_start = now - 30 * 86400
        for r in rows:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            promo = _loads(r["promotion"], None)
            if isinstance(promo, dict) and promo.get("status") == "active":
                promoted += 1
            if r["created_at"] >= day_start:
                day = time.strftime("%Y-%m-%d", time.localtime(r["created_at"]))
                by_day[day] = by_day.get(day, 0) + 1
            for t in _loads(r["tags"], []):
                tag_counts[t] = tag_counts.get(t, 0) + 1
        top_tags = sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
        # fill missing days so the chart has a continuous axis
        days: list[dict[str, Any]] = []
        for i in range(30):
            ts = day_start + i * 86400
            day = time.strftime("%Y-%m-%d", time.localtime(ts))
            days.append({"day": day, "count": by_day.get(day, 0)})
        return {
            "total": len(rows),
            "by_status": by_status,
            "top_tags": [{"tag": t, "count": c} for t, c in top_tags],
            "created_last_30d": days,
            "revisions_total": int(rev_count),
            "promoted_active": promoted,
        }


# ---------------------------------------------------------------------------
# provenance helpers — accept "rama://type/id" URNs, "type/id" strings, or
# {type, id, version} mappings (evidence/claim refs from Phase 3).
# ---------------------------------------------------------------------------

def _source_ref(source: Any) -> str:
    if isinstance(source, Mapping):
        t = source.get("type") or source.get("resource_type") or "resource"
        i = source.get("id") or source.get("resource_id") or ""
        return f"{t}/{i}"
    s = str(source or "").strip()
    if s.startswith("rama://"):
        return s[len("rama://"):]
    return s or "unknown"


def _source_revision(source: Any) -> Any:
    if isinstance(source, Mapping):
        return source.get("version") or source.get("revision")
    return None

"""V5 personal-context service — Phase 8 (WP-20).

SQLite-backed scoped context store implementing the Phase-8 blueprint's
personal-context model on top of the same conventions as
``v4/memory/service.py`` (actor mapping, scope authz, revisions, audit).

Why a dedicated store instead of reusing ``ScopedMemoryService``: the v4
store has no ``kind``/``confidence``/``supersedes``/epistemic-status model
and its scope set ({personal, project, org, session}) lacks ``conversation``
and ``user``. Extending the v4-owned ``v4_memory.sqlite3`` schema would
couple a Phase-8 contract to a shipped v4 surface; per the v5 pattern each
service owns a dedicated file — this one is ``v5_context.sqlite3``.

Integrity rules enforced here (blueprint §2–§4):

- ``explicit_preference``/``fact``/``commitment`` written by the user land
  ``status='active'`` immediately; anything captured from
  system/observation/import sources lands ``status='proposed'`` and is
  invisible to ``retrieve`` until the user confirms it.
- ``inferred_pattern`` additionally REQUIRES a confidence score and a
  non-empty evidence basis, and gets a default 30-day TTL unless the caller
  supplies ``expires_at``.
- ``retrieve`` ranks by kind-authority then scope-specificity then
  freshness — explicit items can never be outranked by inferred ones, and
  narrower scopes win over broader ones.
- Corrections either bump the row version (``update`` → epistemic
  ``user_corrected``) or create a superseding item (``supersede`` → old row
  kept as ``superseded`` for audit). ``delete`` hard-removes the row but
  retains the audit entry.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, UTC
from pathlib import Path
from typing import Any
from collections.abc import Callable, Iterator, Mapping

from ... import dbutil
from .. import events as v5_events
from .model import (DIRECT_ACTIVE_SOURCES, DEFAULT_INFERRED_TTL_SECONDS,
                    PROPOSAL_SOURCES, SCHEMA_VERSION, SOURCE_TO_EPISTEMIC,
                    ContextKind, ContextScope, ContextSource, EpistemicStatus,
                    ItemStatus, is_retrievable, rank_key)

SCOPES = frozenset(s.value for s in ContextScope)
KINDS = frozenset(k.value for k in ContextKind)
SOURCES = frozenset(s.value for s in ContextSource)
EPISTEMICS = frozenset(e.value for e in EpistemicStatus)
STATUSES = frozenset(s.value for s in ItemStatus)
WRITER_ROLES = frozenset({"owner", "admin", "manager", "editor"})
MAX_CONTENT = 100_000
MAX_EVIDENCE = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS context_items (
    context_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    confidence REAL,
    source TEXT NOT NULL,
    source_ref TEXT,
    evidence TEXT NOT NULL DEFAULT '[]',
    epistemic TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    session_id TEXT,
    conversation_id TEXT,
    project_id TEXT,
    supersedes_id TEXT,
    superseded_by TEXT,
    expires_at TEXT,
    last_confirmed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ctx_owner_scope ON context_items(owner_id, scope);
CREATE INDEX IF NOT EXISTS idx_ctx_status ON context_items(status);
CREATE INDEX IF NOT EXISTS idx_ctx_session ON context_items(session_id);
CREATE INDEX IF NOT EXISTS idx_ctx_conversation ON context_items(conversation_id);
CREATE INDEX IF NOT EXISTS idx_ctx_project ON context_items(project_id);
CREATE INDEX IF NOT EXISTS idx_ctx_expires ON context_items(expires_at);
CREATE INDEX IF NOT EXISTS idx_ctx_supersedes ON context_items(supersedes_id);

CREATE TABLE IF NOT EXISTS context_revisions (
    revision_id TEXT PRIMARY KEY,
    context_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    changed_by TEXT NOT NULL,
    change_reason TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL,
    UNIQUE (context_id, version)
);
CREATE INDEX IF NOT EXISTS idx_ctx_revisions ON context_revisions(context_id);

CREATE TABLE IF NOT EXISTS context_audit (
    audit_id TEXT PRIMARY KEY,
    context_id TEXT,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ctx_audit_item ON context_audit(context_id);
"""


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_now_iso() -> str:
    return _utc_now().isoformat(timespec="seconds")


def _new_id() -> str:
    return uuid.uuid4().hex


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


class ContextAccessError(PermissionError):
    """Actor may not perform the requested context operation."""


class ContextNotFoundError(LookupError):
    """Item missing or invisible to the actor (never leaks existence)."""


class ContextService:
    """SQLite-backed personal-context store (``v5_context.sqlite3``)."""

    def __init__(
        self, db_path: str | Path, *,
        semantic_ranker: Callable[[str, list[dict[str, Any]]], Mapping[str, float]] | None = None,
    ):
        self.path = Path(db_path)
        self._semantic_ranker = semantic_ranker
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self.connect() as conn:
            conn.executescript(_SCHEMA)
            dbutil.stamp_schema_version(conn, "v5.context", 1)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self.path, timeout=10, wal=True,
                              row_factory=sqlite3.Row)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ rows
    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["evidence"] = json.loads(item.get("evidence") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["evidence"] = []
        if item.get("confidence") is not None:
            item["confidence"] = float(item["confidence"])
        item["version"] = int(item.get("version") or 1)
        return item

    @staticmethod
    def _actor_id(actor: Mapping[str, Any]) -> str:
        uid = (actor or {}).get("user_id")
        if not isinstance(uid, str) or not uid.strip():
            raise ValueError("actor.user_id is required.")
        return uid.strip()

    # ------------------------------------------------------------ authorization
    def _can_read(self, item: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        uid = self._actor_id(actor)
        scope = item["scope"]
        if scope in (ContextScope.USER.value,):
            return item["owner_id"] == uid
        if scope == ContextScope.SESSION.value:
            # owner only; retrieval additionally binds the session id
            return item["owner_id"] == uid
        if scope == ContextScope.CONVERSATION.value:
            return item["owner_id"] == uid
        if scope == ContextScope.PROJECT.value:
            pid = item.get("project_id")
            return item["owner_id"] == uid or (
                pid is not None and pid == actor.get("project_id"))
        return False

    def _can_write(self, item: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        uid = self._actor_id(actor)
        if not self._scope_matches_actor(item, actor):
            return False
        if item["owner_id"] == uid:
            return True
        scope = item["scope"]
        if scope != ContextScope.PROJECT.value:
            return False
        role = (actor or {}).get("role") or "viewer"
        if role not in WRITER_ROLES:
            return False
        pid = item.get("project_id")
        return pid is not None and pid == actor.get("project_id")

    def _get_row(self, conn: sqlite3.Connection, context_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM context_items WHERE context_id=?",
            (context_id,),
        ).fetchone()
        if row is None:
            raise ContextNotFoundError(f"Context item {context_id} was not found.")
        return row

    def _audit(self, conn: sqlite3.Connection, context_id: str | None,
               actor: Mapping[str, Any], action: str,
               detail: Mapping[str, Any] | None = None) -> None:
        conn.execute(
            "INSERT INTO context_audit (audit_id, context_id, actor_id, action,"
            " detail, created_at) VALUES (?,?,?,?,?,?)",
            (_new_id(), context_id, self._actor_id(actor), action,
             json.dumps(detail or {}, ensure_ascii=False), _utc_now_iso()),
        )

    def _emit(self, conn: sqlite3.Connection, actor: Mapping[str, Any],
              event_type: str, context_id: str,
              payload: Mapping[str, Any] | None = None) -> None:
        """Best-effort ``v5.*`` domain event on the SAME connection — the
        surrounding ``connect()`` block commits it with the lifecycle
        write. ``v4_domain_events`` is created on first emit; the
        ``v5_context.sqlite3`` file is picked up by ``/api/v5/activity``.
        Never raises — observability must not break context writes."""
        uid = self._actor_id(actor)
        scope = {k: v for k, v in {
            "scope": (payload or {}).get("scope"),
            "project_id": (payload or {}).get("project_id"),
            "session_id": (payload or {}).get("session_id"),
            "conversation_id": (payload or {}).get("conversation_id"),
        }.items() if v}
        v5_events.emit_event(
            conn,
            event_type=event_type,
            object_type="v5_context_item",
            object_id=context_id,
            actor=v5_events.user_actor(
                uid, extra={"role": actor.get("role")}),
            payload=dict(payload or {}),
            scope=scope or None,
            correlation_id=context_id,
        )

    @staticmethod
    def _scope_matches_actor(item: Mapping[str, Any],
                             actor: Mapping[str, Any]) -> bool:
        """Enforce the binding of non-user scopes on every read surface.

        Ownership alone is insufficient for session/conversation items: those
        are visible only when the caller supplies the exact active scope.
        Project items likewise require the caller to be bound to that project.
        """
        scope = item.get("scope")
        if scope == ContextScope.USER.value:
            return item.get("owner_id") == ContextService._actor_id(actor)
        if scope == ContextScope.SESSION.value:
            sid = actor.get("session_id")
            return bool(sid) and item.get("session_id") == sid
        if scope == ContextScope.CONVERSATION.value:
            cid = actor.get("conversation_id")
            return bool(cid) and item.get("conversation_id") == cid
        if scope == ContextScope.PROJECT.value:
            pid = actor.get("project_id")
            return bool(pid) and item.get("project_id") == pid
        return False

    @staticmethod
    def _visible(item: Mapping[str, Any], actor: Mapping[str, Any],
                 include_proposed: bool, include_all_status: bool) -> bool:
        if (not ContextService._can_read_static(item, actor)
                or not ContextService._scope_matches_actor(item, actor)):
            return False
        if include_all_status:
            return True
        status = item.get("status")
        if status == ItemStatus.PROPOSED.value and not include_proposed:
            return False
        if status in (ItemStatus.SUPERSEDED.value, ItemStatus.REJECTED.value,
                      ItemStatus.EXPIRED.value, ItemStatus.DELETED.value):
            return False
        return True

    @staticmethod
    def _can_read_static(item: Mapping[str, Any],
                         actor: Mapping[str, Any]) -> bool:
        # same rules as _can_read but usable without an instance in filters
        uid = ContextService._actor_id(actor)
        scope = item.get("scope")
        if scope == ContextScope.USER.value:
            return item.get("owner_id") == uid
        if scope in (ContextScope.SESSION.value, ContextScope.CONVERSATION.value):
            return item.get("owner_id") == uid
        if scope == ContextScope.PROJECT.value:
            pid = item.get("project_id")
            return item.get("owner_id") == uid or (
                pid is not None and pid == actor.get("project_id"))
        return False

    # ------------------------------------------------------------------ writes
    def create(self, actor: Mapping[str, Any], content: str, *,
               kind: str, scope: str = ContextScope.USER.value,
               confidence: float | None = None,
               source: str = ContextSource.USER_STATEMENT.value,
               source_ref: str | None = None,
               evidence: list[Any] | None = None,
               epistemic: str | None = None,
               session_id: str | None = None,
               conversation_id: str | None = None,
               project_id: str | None = None,
               expires_at: str | None = None,
               ttl_seconds: int | None = None,
               context_id: str | None = None) -> dict[str, Any]:
        """Create a context item.

        Integrity rules:
        - ``kind='inferred_pattern'`` requires ``0 <= confidence <= 1`` and a
          non-empty ``evidence`` list (blueprint §3.2/§6.3).
        - Non-user sources are forced ``status='proposed'`` (never silently
          durable) and ``kind='inferred_pattern'`` additionally gets the
          default inferred TTL when no expiry is given.
        - ``scope`` bindings: session→session_id, conversation→
          conversation_id, project→project_id (falls back to
          ``actor['project_id']``), user→owner only.
        """
        uid = self._actor_id(actor)
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {sorted(SCOPES)}")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {sorted(KINDS)}")
        if source not in SOURCES:
            raise ValueError(f"source must be one of {sorted(SOURCES)}")
        if not isinstance(content, str) or not content.strip() \
                or len(content) > MAX_CONTENT:
            raise ValueError(
                f"Context content must be non-empty text (<={MAX_CONTENT} chars).")

        src = ContextSource(source)
        evidence_list = list(evidence or [])
        if len(evidence_list) > MAX_EVIDENCE:
            raise ValueError(f"evidence is limited to {MAX_EVIDENCE} entries.")

        if kind == ContextKind.INFERRED_PATTERN.value:
            if confidence is None or not (0.0 <= float(confidence) <= 1.0):
                raise ValueError(
                    "inferred_pattern requires confidence in [0.0, 1.0].")
            if not evidence_list:
                raise ValueError(
                    "inferred_pattern requires a non-empty evidence basis.")

        # Epistemic standing is provenance, not a caller-controlled label.
        # Derive it from the capture source so imported/inferred material
        # cannot be re-labelled as user-stated at creation time. Corrections
        # and disputes have dedicated lifecycle operations.
        expected_epistemic = SOURCE_TO_EPISTEMIC[src].value
        if epistemic is not None and epistemic != expected_epistemic:
            raise ValueError(
                "epistemic is derived from source; use update/dispute for "
                "subsequent user correction or dispute.")
        epistemic = expected_epistemic

        # lifecycle: only direct user captures activate immediately
        if src in DIRECT_ACTIVE_SOURCES:
            status = ItemStatus.ACTIVE.value
        else:
            status = ItemStatus.PROPOSED.value

        # scope binding
        scope = ContextScope(scope).value
        if scope == ContextScope.SESSION.value:
            session_id = session_id or actor.get("session_id")
            if not session_id:
                raise ValueError("session-scope context requires a session_id.")
        elif scope == ContextScope.CONVERSATION.value:
            conversation_id = conversation_id or actor.get("conversation_id")
            if not conversation_id:
                raise ValueError(
                    "conversation-scope context requires a conversation_id.")
        elif scope == ContextScope.PROJECT.value:
            project_id = project_id or actor.get("project_id")
            if not project_id:
                raise ValueError("project-scope context requires a project_id.")
        if scope == ContextScope.PROJECT.value \
                and (actor or {}).get("role", "viewer") not in WRITER_ROLES:
            raise ContextAccessError(
                "Actor may not create context in this project.")
        # user scope: owner-only by definition; no extra binding needed

        # expiry: explicit expires_at wins; ttl_seconds next; inferred
        # patterns get the decay default so stale observations fade (§3.5)
        now = _utc_now()
        expires: str | None = None
        if expires_at:
            exp = _parse_iso(expires_at)
            if exp is None:
                raise ValueError("expires_at must be an ISO-8601 timestamp.")
            expires = exp.isoformat(timespec="seconds")
        elif ttl_seconds is not None:
            if ttl_seconds <= 0:
                raise ValueError("ttl_seconds must be positive.")
            expires = (now + timedelta(seconds=int(ttl_seconds))
                       ).isoformat(timespec="seconds")
        elif kind == ContextKind.INFERRED_PATTERN.value \
                and src in PROPOSAL_SOURCES:
            expires = (now + timedelta(seconds=DEFAULT_INFERRED_TTL_SECONDS)
                       ).isoformat(timespec="seconds")

        cid = context_id or _new_id()
        item = {
            "context_id": cid,
            "owner_id": uid,
            "scope": scope,
            "kind": kind,
            "content": content.strip(),
            "confidence": (float(confidence)
                           if confidence is not None else None),
            "source": src.value,
            "source_ref": (source_ref or "")[:500] or None,
            "evidence": evidence_list,
            "epistemic": epistemic,
            "status": status,
            "session_id": session_id,
            "conversation_id": conversation_id,
            "project_id": project_id,
            "supersedes_id": None,
            "superseded_by": None,
            "expires_at": expires,
            "last_confirmed_at": None,
            "version": 1,
            "created_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
        }
        with self._lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO context_items (context_id, owner_id, scope, kind,"
                " content, confidence, source, source_ref, evidence, epistemic,"
                " status, session_id, conversation_id, project_id,"
                " supersedes_id, superseded_by, expires_at, last_confirmed_at,"
                " version, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, uid, scope, kind, item["content"], item["confidence"],
                 src.value, item["source_ref"],
                 json.dumps(evidence_list, ensure_ascii=False), epistemic,
                 status, session_id, conversation_id, project_id,
                 None, None, expires, None, 1,
                 item["created_at"], item["updated_at"]),
            )
            self._audit(conn, cid, actor, "create",
                        {"scope": scope, "kind": kind, "source": src.value,
                         "status": status, "epistemic": epistemic})
            self._emit(conn, actor, "v5.context_item.created", cid, {
                "scope": scope, "kind": kind, "source": src.value,
                "status": status, "epistemic": epistemic,
                "project_id": project_id, "session_id": session_id,
                "conversation_id": conversation_id})
        return item

    # ------------------------------------------------------------- lifecycle
    def confirm(self, actor: Mapping[str, Any], context_id: str) -> dict[str, Any]:
        """User confirms a PROPOSED item → ACTIVE.

        ``epistemic`` is intentionally preserved: a confirmed inference is
        still labelled an inference (§3.3) — confirmation grants authority,
        it does not rewrite provenance.
        """
        return self._set_status(actor, context_id, ItemStatus.ACTIVE.value,
                                "confirm", set_confirmed=True)

    def reject(self, actor: Mapping[str, Any], context_id: str) -> dict[str, Any]:
        return self._set_status(actor, context_id, ItemStatus.REJECTED.value,
                                "reject")

    def dispute(self, actor: Mapping[str, Any], context_id: str) -> dict[str, Any]:
        """Mark an item disputed — excluded from retrieval by default and
        labelled ``[DISPUTED by user]`` if explicitly included."""
        uid = self._actor_id(actor)
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, context_id)
            item = self._row_to_item(row)
            if not self._can_write(item, actor):
                raise ContextAccessError(
                    "Actor may not modify this context item.")
            now = _utc_now_iso()
            conn.execute(
                "UPDATE context_items SET epistemic=?, updated_at=?"
                " WHERE context_id=?",
                (EpistemicStatus.DISPUTED.value, now, context_id),
            )
            self._audit(conn, context_id, actor, "dispute",
                        {"uid": uid})
            self._emit(conn, actor, "v5.context_item.disputed",
                       context_id, {
                           "scope": item.get("scope"),
                           "kind": item.get("kind"),
                           "epistemic": EpistemicStatus.DISPUTED.value,
                           "project_id": item.get("project_id"),
                           "session_id": item.get("session_id"),
                           "conversation_id": item.get("conversation_id")})
        item["epistemic"] = EpistemicStatus.DISPUTED.value
        item["updated_at"] = now
        return item

    def _set_status(self, actor: Mapping[str, Any], context_id: str,
                    status: str, action: str,
                    *, set_confirmed: bool = False) -> dict[str, Any]:
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, context_id)
            item = self._row_to_item(row)
            if not self._can_write(item, actor):
                raise ContextAccessError(
                    "Actor may not modify this context item.")
            cur = item.get("status")
            allowed = {
                ItemStatus.PROPOSED.value: {ItemStatus.ACTIVE.value,
                                           ItemStatus.REJECTED.value},
                ItemStatus.ACTIVE.value: {ItemStatus.REJECTED.value},
            }
            if status not in allowed.get(cur, set()):
                raise ValueError(
                    f"Cannot {action} item in status '{cur}'.")
            now = _utc_now_iso()
            confirmed = now if set_confirmed else item.get("last_confirmed_at")
            conn.execute(
                "UPDATE context_items SET status=?, last_confirmed_at=?,"
                " updated_at=? WHERE context_id=?",
                (status, confirmed, now, context_id),
            )
            self._audit(conn, context_id, actor, action,
                        {"from": cur, "to": status})
            self._emit(conn, actor,
                       "v5.context_item.confirmed" if action == "confirm"
                       else "v5.context_item.rejected",
                       context_id, {
                           "scope": item.get("scope"),
                           "kind": item.get("kind"),
                           "from": cur, "to": status,
                           "project_id": item.get("project_id"),
                           "session_id": item.get("session_id"),
                           "conversation_id": item.get("conversation_id")})
        item["status"] = status
        item["last_confirmed_at"] = confirmed
        item["updated_at"] = now
        return item

    def update(self, actor: Mapping[str, Any], context_id: str, *,
               content: str | None = None,
               confidence: float | None = None,
               evidence: list[Any] | None = None,
               expires_at: str | None = None,
               reason: str = "") -> dict[str, Any]:
        """In-place correction — bumps ``version``, records a revision, and
        marks the item ``user_corrected`` (the user's edit IS the authority;
        full supersession chains are available via ``supersede``)."""
        uid = self._actor_id(actor)
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, context_id)
            item = self._row_to_item(row)
            if not self._can_write(item, actor):
                raise ContextAccessError(
                    "Actor may not modify this context item.")
            if item.get("status") in (ItemStatus.SUPERSEDED.value,
                                      ItemStatus.REJECTED.value,
                                      ItemStatus.DELETED.value):
                raise ValueError(
                    f"Cannot update item in status '{item.get('status')}'.")
            new_content = content.strip() if isinstance(content, str) \
                else item["content"]
            if not new_content or len(new_content) > MAX_CONTENT:
                raise ValueError(
                    f"Context content must be non-empty text "
                    f"(<={MAX_CONTENT} chars).")
            new_conf = item.get("confidence") if confidence is None \
                else float(confidence)
            if new_conf is not None and not (0.0 <= new_conf <= 1.0):
                raise ValueError("confidence must be in [0.0, 1.0].")
            new_evidence = (item.get("evidence") if evidence is None
                            else list(evidence))
            if item.get("kind") == ContextKind.INFERRED_PATTERN.value \
                    and not new_evidence:
                raise ValueError(
                    "inferred_pattern requires a non-empty evidence basis.")
            new_expires = (item.get("expires_at") if expires_at is None
                           else expires_at)
            if new_expires:
                exp = _parse_iso(new_expires)
                if exp is None:
                    raise ValueError(
                        "expires_at must be an ISO-8601 timestamp.")
                new_expires = exp.isoformat(timespec="seconds")
            new_version = int(item["version"]) + 1
            now = _utc_now_iso()
            conn.execute(
                "UPDATE context_items SET content=?, confidence=?, evidence=?,"
                " expires_at=?, epistemic=?, status=?, version=?, updated_at=?"
                " WHERE context_id=?",
                (new_content, new_conf,
                 json.dumps(new_evidence, ensure_ascii=False), new_expires,
                 EpistemicStatus.USER_CORRECTED.value,
                 ItemStatus.ACTIVE.value, new_version, now, context_id),
            )
            conn.execute(
                "INSERT INTO context_revisions (revision_id, context_id,"
                " version, content, changed_by, change_reason, changed_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (_new_id(), context_id, new_version, new_content, uid,
                 (reason or "")[:500], now),
            )
            self._audit(conn, context_id, actor, "update",
                        {"version": new_version, "reason": reason})
        item.update({
            "content": new_content, "confidence": new_conf,
            "evidence": new_evidence, "expires_at": new_expires,
            "epistemic": EpistemicStatus.USER_CORRECTED.value,
            "status": ItemStatus.ACTIVE.value,
            "version": new_version, "updated_at": now,
        })
        return item

    def supersede(self, actor: Mapping[str, Any], context_id: str, *,
                  content: str, kind: str | None = None,
                  confidence: float | None = None,
                  source: str = ContextSource.USER_STATEMENT.value,
                  evidence: list[Any] | None = None,
                  expires_at: str | None = None,
                  reason: str = "") -> dict[str, Any]:
        """Create a replacement item and mark ``context_id`` superseded.

        Preserves history (§4.4): the old row stays with
        ``status='superseded'`` + ``superseded_by`` link; dependent summaries
        can follow the chain. The replacement is a normal ``create`` so all
        integrity rules (inference gate, TTL, scope binding) still apply.
        """
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, context_id)
            old = self._row_to_item(row)
            if not self._can_write(old, actor):
                raise ContextAccessError(
                    "Actor may not modify this context item.")
            if old.get("status") in (ItemStatus.SUPERSEDED.value,
                                     ItemStatus.DELETED.value):
                raise ValueError(
                    f"Cannot supersede item in status '{old.get('status')}'.")
        new = self.create(
            actor, content,
            kind=kind or old["kind"],
            scope=old["scope"],
            confidence=(old.get("confidence") if confidence is None
                        else confidence),
            source=source,
            source_ref=old.get("source_ref"),
            evidence=(old.get("evidence") if evidence is None else evidence),
            session_id=old.get("session_id"),
            conversation_id=old.get("conversation_id"),
            project_id=old.get("project_id"),
            expires_at=expires_at,
        )
        with self._lock, self.connect() as conn:
            conn.execute(
                "UPDATE context_items SET supersedes_id=?, status=?,"
                " superseded_by=?, updated_at=? WHERE context_id=?",
                (context_id, ItemStatus.SUPERSEDED.value, new["context_id"],
                 _utc_now_iso(), context_id),
            )
            # link the replacement to its predecessor (created above
            # without supersedes_id since the row must exist first)
            conn.execute(
                "UPDATE context_items SET supersedes_id=?, updated_at=?"
                " WHERE context_id=?",
                (context_id, _utc_now_iso(), new["context_id"]),
            )
            self._audit(conn, context_id, actor, "supersede",
                        {"by": new["context_id"], "reason": reason})
            self._audit(conn, new["context_id"], actor, "superseded_create",
                        {"of": context_id})
        new["supersedes_id"] = context_id
        return new

    def delete(self, actor: Mapping[str, Any], context_id: str,
               *, reason: str = "") -> None:
        """Hard-delete the item and its revisions; audit row retained."""
        with self._lock, self.connect() as conn:
            row = self._get_row(conn, context_id)
            item = self._row_to_item(row)
            if not self._can_write(item, actor):
                raise ContextAccessError(
                    "Actor may not delete this context item.")
            conn.execute(
                "DELETE FROM context_revisions WHERE context_id=?",
                (context_id,))
            conn.execute(
                "DELETE FROM context_items WHERE context_id=?", (context_id,))
            self._audit(conn, context_id, actor, "delete",
                        {"reason": reason, "scope": item["scope"],
                         "kind": item["kind"]})

    # ------------------------------------------------------------------ reads
    def get(self, actor: Mapping[str, Any], context_id: str, *,
            include_proposed: bool = False,
            include_all_status: bool = False) -> dict[str, Any]:
        """Inspect one item (scope-checked)."""
        self._actor_id(actor)
        with self.connect() as conn:
            row = self._get_row(conn, context_id)
            item = self._row_to_item(row)
        if (not self._can_read_static(item, actor)
                or not self._scope_matches_actor(item, actor)):
            raise ContextNotFoundError(
                f"Context item {context_id} was not found.")
        if not include_all_status:
            status = item.get("status")
            if status == ItemStatus.PROPOSED.value and not include_proposed:
                raise ContextNotFoundError(
                    f"Context item {context_id} was not found.")
            if status in (ItemStatus.SUPERSEDED.value, ItemStatus.REJECTED.value,
                          ItemStatus.EXPIRED.value, ItemStatus.DELETED.value):
                raise ContextNotFoundError(
                    f"Context item {context_id} was not found.")
        return item

    def list(self, actor: Mapping[str, Any], *, scope: str | None = None,
             kind: str | None = None, status: str | None = None,
             include_proposed: bool = False,
             include_all_status: bool = False,
             query: str | None = None, limit: int = 200,
             offset: int = 0) -> list[dict[str, Any]]:
        """List context items visible to ``actor`` with optional filters."""
        uid = self._actor_id(actor)
        if scope is not None and scope not in SCOPES:
            raise ValueError(f"scope must be one of {sorted(SCOPES)}")
        if kind is not None and kind not in KINDS:
            raise ValueError(f"kind must be one of {sorted(KINDS)}")
        if status is not None and status not in STATUSES:
            raise ValueError(f"status must be one of {sorted(STATUSES)}")
        clauses = [
            "(owner_id=? OR (scope='project' AND project_id=?))",
        ]
        params: list[Any] = [uid, actor.get("project_id")]
        if scope:
            clauses.append("scope=?")
            params.append(scope)
        if kind:
            clauses.append("kind=?")
            params.append(kind)
        if status:
            clauses.append("status=?")
            params.append(status)
        sql = ("SELECT * FROM context_items WHERE " + " AND ".join(clauses)
               + " ORDER BY updated_at DESC LIMIT ? OFFSET ?")
        params += [max(1, min(limit, 1000)), max(0, offset)]
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            items = [self._row_to_item(r) for r in rows]
        out = []
        for it in items:
            if not self._visible(it, actor, include_proposed,
                                 include_all_status):
                continue
            if query:
                q = query.strip().lower()
                if q and q not in (it.get("content") or "").lower():
                    continue
            out.append(it)
        return out

    def revisions(self, actor: Mapping[str, Any],
                  context_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            row = self._get_row(conn, context_id)
            item = self._row_to_item(row)
            if (not self._can_read_static(item, actor)
                    or not self._scope_matches_actor(item, actor)):
                raise ContextAccessError(
                    "Actor may not inspect this context item.")
            cur = conn.execute(
                "SELECT * FROM context_revisions WHERE context_id=?"
                " ORDER BY version", (context_id,))
            return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------- retrieval
    def retrieve(self, actor: Mapping[str, Any], *,
                 session_id: str | None = None,
                 conversation_id: str | None = None,
                 project_id: str | None = None,
                 include_proposed: bool = False,
                 include_disputed: bool = False,
                 query: str | None = None,
                 limit: int = 50,
                 semantic_ranker: Callable[[str, list[dict[str, Any]]], Mapping[str, float]] | None = None,
                 ) -> dict[str, Any]:
        """Scoped context retrieval for a request (blueprint §5.2).

        Scope matching — an item is a candidate only when its scope binding
        matches the request context (narrowest-scope rule §2.4):

        - ``user`` items: always candidates for the owner.
        - ``project`` items: when ``project_id`` matches (or actor is bound
          to that project).
        - ``conversation`` items: only for the SAME ``conversation_id``.
        - ``session`` items: only for the SAME ``session_id``.

        Filters out expired/superseded/rejected/deleted; proposed items are
        excluded unless ``include_proposed`` (they surface labelled
        UNCONFIRMED via ``prompt_lines``); disputed excluded unless
        ``include_disputed``. Ranking: kind-authority → scope-specificity →
        freshness → confidence (§2.3/§2.4). Returns ``{"items", "labels",
        "dropped"}`` where ``labels`` is ready-to-inject prompt text.
        """
        uid = self._actor_id(actor)
        eff_project = project_id or actor.get("project_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit must be a non-negative integer")
        limit = min(limit, 200)
        now = _utc_now_iso()
        with self.connect() as conn:
            # This predicate already includes both the actor's own records
            # and every project-shared record for the bound project. A second
            # project query here duplicates every shared row in the candidate
            # set and wastes retrieval budget on repeated context.
            rows = conn.execute(
                "SELECT * FROM context_items WHERE owner_id=?"
                " OR (scope='project' AND project_id=?)",
                (uid, eff_project),
            ).fetchall()
        candidates: list[dict[str, Any]] = []
        dropped = {"expired": 0, "inactive": 0, "out_of_scope": 0,
                   "disputed": 0}
        q = (query or "").strip().lower()
        ranker = semantic_ranker if semantic_ranker is not None else self._semantic_ranker
        query_terms = set(re.findall(r"[a-z0-9_]{2,}", q))
        stop_words = {"the", "and", "for", "with", "that", "this", "from", "about"}
        query_terms -= stop_words
        relevance: dict[str, float] = {}
        lexical_matches: set[str] = set()
        semantic_scores: dict[str, float] = {}
        for row in rows:
            it = self._row_to_item(row)
            # scope binding
            scope = it.get("scope")
            if scope == ContextScope.PROJECT.value:
                if it.get("project_id") != eff_project:
                    dropped["out_of_scope"] += 1
                    continue
            elif scope == ContextScope.CONVERSATION.value:
                if not conversation_id or \
                        it.get("conversation_id") != conversation_id:
                    dropped["out_of_scope"] += 1
                    continue
            elif scope == ContextScope.SESSION.value:
                if not session_id or it.get("session_id") != session_id:
                    dropped["out_of_scope"] += 1
                    continue
            elif scope == ContextScope.USER.value:
                pass  # owner-only by _can_read_static
            else:
                dropped["out_of_scope"] += 1
                continue
            if not self._can_read_static(it, actor):
                dropped["out_of_scope"] += 1
                continue
            # expiry (lazy check — sweep handles the status flip)
            exp = it.get("expires_at")
            if exp and exp <= now:
                dropped["expired"] += 1
                continue
            if it.get("epistemic") == EpistemicStatus.DISPUTED.value \
                    and not include_disputed:
                dropped["disputed"] += 1
                continue
            if not is_retrievable(it, include_proposed=include_proposed,
                                  include_disputed=include_disputed,
                                  now_iso=now):
                dropped["inactive"] += 1
                continue
            content = (it.get("content") or "").lower()
            if q:
                item_id = str(it.get("context_id") or it.get("id") or "")
                if not query_terms:
                    if q not in content:
                        if ranker is None:
                            dropped["inactive"] += 1
                            continue
                        score = 0.0
                    else:
                        lexical_matches.add(item_id)
                        score = 1.0
                else:
                    content_terms = re.findall(r"[a-z0-9_]{2,}", content)
                    frequencies: dict[str, int] = {}
                    for term in content_terms:
                        frequencies[term] = frequencies.get(term, 0) + 1
                    matched = query_terms.intersection(frequencies)
                    if not matched:
                        # The effective ranker may be supplied per request
                        # (for example by the async embedding orchestrator).
                        # Do not require a service-global ranker here.
                        if ranker is None:
                            dropped["inactive"] += 1
                            continue
                        score = 0.0
                    else:
                        lexical_matches.add(item_id)
                    # Lightweight BM25-style relevance: reward query-term
                    # coverage and saturate repeated matches to avoid a long
                    # memory dominating solely because it repeats one word.
                    coverage = len(matched) / len(query_terms)
                    if matched:
                        term_score = sum(
                            1.0 + (frequency / (frequency + 2.0))
                            for term, frequency in frequencies.items()
                            if term in matched
                        )
                        phrase_bonus = 1.0 if q in content else 0.0
                        score = coverage * 2.0 + term_score / max(1, len(query_terms)) + phrase_bonus
                relevance[str(it.get("context_id") or it.get("id") or "")] = score
            candidates.append(it)
        semantic_used = False
        semantic_error = None
        if q and candidates and ranker is not None:
            try:
                raw_scores = ranker(q, candidates)
                if isinstance(raw_scores, Mapping):
                    for key, value in raw_scores.items():
                        if (isinstance(value, (int, float))
                                and not isinstance(value, bool)
                                and math.isfinite(value)):
                            semantic_scores[str(key)] = float(value)
                    semantic_used = bool(semantic_scores)
            except Exception as exc:  # lexical retrieval remains available
                semantic_error = type(exc).__name__
        if q and not semantic_used and ranker is not None:
            candidates = [
                item for item in candidates
                if str(item.get("context_id") or item.get("id") or "") in lexical_matches
            ]
        if q:
            candidates.sort(
                key=lambda item: (
                    rank_key(item)[0], rank_key(item)[1],
                    semantic_scores.get(str(item.get("context_id") or item.get("id") or ""), -1.0),
                    relevance.get(str(item.get("context_id") or item.get("id") or ""), 0.0),
                    *rank_key(item)[2:],
                ),
                reverse=True,
            )
        else:
            candidates.sort(key=rank_key, reverse=True)
        selected = candidates[:limit]
        from .model import prompt_lines
        return {
            "schema_version": SCHEMA_VERSION,
            "items": selected,
            "count": len(selected),
            "dropped": dropped,
            "labels": prompt_lines(selected),
            "scope": {"session_id": session_id,
                      "conversation_id": conversation_id,
                      "project_id": eff_project},
            "retrieval": {"semantic": semantic_used,
                          "semantic_error": semantic_error,
                          "lexical": bool(q)},
        }

    def consolidate_duplicates(
        self, actor: Mapping[str, Any], *, limit: int = 200,
    ) -> dict[str, Any]:
        """Supersede exact active duplicates without deleting provenance.

        Consolidation is deliberately conservative: it only groups identical
        normalized content with the same owner, scope, kind and scope binding.
        The highest-authority/freshest row survives; duplicates remain in the
        audit history and point to the surviving context item.
        """
        uid = self._actor_id(actor)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        limit = min(limit, 1000)
        with self._lock, self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM context_items WHERE owner_id=? AND status=? "
                # Stable tie-breaking matters when multiple writes happen in
                # the same timestamp resolution (seconds). Preserve insertion
                # order so equal-ranked duplicates never change survivor
                # nondeterministically between SQLite query plans.
                "ORDER BY updated_at DESC, rowid ASC LIMIT ?",
                (uid, ItemStatus.ACTIVE.value, limit),
            ).fetchall()
            groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
            for row in rows:
                item = self._row_to_item(row)
                normalized = " ".join(str(item.get("content") or "").casefold().split())
                if not normalized:
                    continue
                key = (
                    normalized, str(item.get("scope") or ""),
                    str(item.get("kind") or ""), str(item.get("project_id") or ""),
                    str(item.get("session_id") or ""),
                    str(item.get("conversation_id") or ""),
                )
                groups.setdefault(key, []).append(item)
            consolidated = []
            now = _utc_now_iso()
            for items in groups.values():
                if len(items) < 2:
                    continue
                # The query above orders equal timestamps by insertion order.
                # Keep that deterministic order when authority, scope,
                # freshness, and confidence are otherwise tied; random IDs
                # must not decide which duplicate survives.
                items.sort(key=lambda item: rank_key(item)[:-1], reverse=True)
                survivor = items[0]
                survivor_id = str(survivor["context_id"])
                for duplicate in items[1:]:
                    duplicate_id = str(duplicate["context_id"])
                    if not self._can_write(duplicate, actor):
                        continue
                    conn.execute(
                        "UPDATE context_items SET status=?, superseded_by=?, "
                        "updated_at=? WHERE context_id=? AND status=?",
                        (ItemStatus.SUPERSEDED.value, survivor_id, now,
                         duplicate_id, ItemStatus.ACTIVE.value),
                    )
                    self._audit(conn, duplicate_id, actor, "consolidate_duplicate",
                                {"survivor": survivor_id})
                    consolidated.append(duplicate_id)
            if consolidated:
                self._audit(conn, None, actor, "consolidate",
                            {"count": len(consolidated)})
        return {"consolidated": len(consolidated),
                "survivors": len({item["context_id"] for items in groups.values()
                                  if len(items) > 1 for item in items[:1]}),
                "superseded_ids": consolidated}

    # -------------------------------------------------------------- lifecycle
    def sweep_expired(self, actor: Mapping[str, Any] | None = None) -> int:
        """Mark items past ``expires_at`` as expired. System sweep; when
        ``actor`` is given only rows visible to that actor are touched."""
        now = _utc_now_iso()
        count = 0
        with self._lock, self.connect() as conn:
            if actor is None:
                cur = conn.execute(
                    "UPDATE context_items SET status=?, updated_at=?"
                    " WHERE expires_at IS NOT NULL AND expires_at < ?"
                    " AND status IN ('active','proposed')",
                    (ItemStatus.EXPIRED.value, now, now))
                count = cur.rowcount
            else:
                uid = self._actor_id(actor)
                rows = conn.execute(
                    "SELECT * FROM context_items WHERE expires_at IS NOT NULL"
                    " AND expires_at < ? AND status IN ('active','proposed')",
                    (now,)).fetchall()
                for row in rows:
                    it = self._row_to_item(row)
                    if self._can_read_static(it, actor):
                        conn.execute(
                            "UPDATE context_items SET status=?, updated_at=?"
                            " WHERE context_id=?",
                            (ItemStatus.EXPIRED.value, now, row["context_id"]))
                        self._audit(conn, row["context_id"], actor,
                                    "expire_sweep", {})
                        count += 1
        return count

"""TemporalStore — bitemporal fact persistence for Rama v4.

Owns ``data/v4_temporal.sqlite3`` (override via ``db_path``). Corrections
**supersede, never delete**: each new version of a fact is a new row; the
prior row's ``system_to`` is closed and ``status`` flips to
``superseded``. Retracted facts keep ``status='retracted'`` with a closed
system window — the full belief history stays queryable.

Belief revision tracking lives in ``v4t_revision_log``: every insert,
supersede, retract and world-time correction appends an audit row with
actor, reason and the affected fact/version.

Query surface (API-ready):

- ``add_fact`` / ``correct_fact`` / ``retract_fact``
- ``facts(subject=, predicate=, workspace_id=)`` — current system-time view
- ``history(fact_id)`` — every version of one fact, oldest first
- ``as_of(world_time, system_time, ...)`` — point-in-time consistent view:
  the set of facts true in the world at ``world_time`` *and* believed by
  the system at ``system_time``
- ``belief_at(system_time)`` — "what did we know then" (system-time only)
- ``dependent_facts(source_ref)`` — impact traversal seed when a source
  changes (per TEMPORAL_KNOWLEDGE_AND_DEPENDENCIES.md)
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from collections.abc import Iterator, Mapping, Sequence

from ... import dbutil
from ...data_paths import store_path
from .model import TemporalRecord, _iso, parse_ts, utcnow

DEFAULT_DB = store_path(Path("data"), "v4", "v4_temporal.sqlite3")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4t_facts (
    id            TEXT PRIMARY KEY,
    fact_id       TEXT NOT NULL,          -- stable across versions
    version       INTEGER NOT NULL,
    subject       TEXT NOT NULL,
    predicate     TEXT NOT NULL,
    object        TEXT,                   -- JSON-encoded when non-scalar
    valid_from    TEXT,                   -- ISO-8601 UTC, NULL = -inf
    valid_to      TEXT,                   -- ISO-8601 UTC, NULL = +inf
    system_from   TEXT NOT NULL,          -- ISO-8601 UTC
    system_to     TEXT,                   -- NULL while believed current
    recorded_at   TEXT NOT NULL,
    source_ref    TEXT,
    confidence    REAL,
    data_class    TEXT,
    workspace_id  TEXT,
    supersedes_id TEXT,
    superseded_by TEXT,
    status        TEXT NOT NULL DEFAULT 'active',
    extra_json    TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4t_facts_fact   ON v4t_facts(fact_id);
CREATE INDEX IF NOT EXISTS idx_v4t_facts_subj   ON v4t_facts(subject, predicate);
CREATE INDEX IF NOT EXISTS idx_v4t_facts_valid  ON v4t_facts(valid_from, valid_to);
CREATE INDEX IF NOT EXISTS idx_v4t_facts_system ON v4t_facts(system_from, system_to);
CREATE INDEX IF NOT EXISTS idx_v4t_facts_src    ON v4t_facts(source_ref);
CREATE INDEX IF NOT EXISTS idx_v4t_facts_ws     ON v4t_facts(workspace_id);

CREATE TABLE IF NOT EXISTS v4t_revision_log (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id     TEXT,
    row_id      TEXT,
    version     INTEGER,
    action      TEXT NOT NULL,            -- insert|supersede|retract|correct
    actor       TEXT,
    reason      TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4t_revlog_fact ON v4t_revision_log(fact_id);
"""


def _encode_object(obj: Any) -> str | None:
    if obj is None:
        return None
    if isinstance(obj, (str, int, float, bool)):
        return str(obj) if isinstance(obj, str) else json.dumps(obj)
    return json.dumps(obj, ensure_ascii=False, default=str)


def _decode_object(raw: str | None) -> Any:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return raw


class TemporalStore:
    """SQLite-backed bitemporal fact store (supersede-only corrections)."""

    def __init__(self, db_path: str | Path | None = None):
        if db_path is None:
            root = os.environ.get("RAMA_DATA_ROOT")
            db_path = store_path(Path(root), "v4", "v4_temporal.sqlite3") if root \
                else DEFAULT_DB
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self.connect() as conn:
            conn.executescript(_SCHEMA)
            dbutil.stamp_schema_version(conn, "v4.temporal", 1)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self.path, timeout=10, wal=True,
                              row_factory=sqlite3.Row)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------- helpers --

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> TemporalRecord:
        rec = TemporalRecord.from_row(row)
        rec.object = _decode_object(row["object"])
        return rec

    @staticmethod
    def _audit(conn: sqlite3.Connection, fact_id: str | None, row_id: str | None,
              version: int | None, action: str, actor: str | None,
              reason: str | None, detail: Mapping[str, Any] | None = None) -> None:
        conn.execute(
            "INSERT INTO v4t_revision_log"
            " (fact_id, row_id, version, action, actor, reason, detail_json, at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (fact_id, row_id, version, action, actor, reason,
             json.dumps(dict(detail or {}), ensure_ascii=False, default=str),
             _iso(utcnow())))

    def _get_version_row(self, conn: sqlite3.Connection, row_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM v4t_facts WHERE id=?", (row_id,)).fetchone()
        if row is None:
            raise KeyError(f"temporal fact row not found: {row_id}")
        return row

    # ------------------------------------------------------------- writes ---

    def add_fact(self, *, subject: str, predicate: str, object: Any = None,
                 valid_from: datetime | str | None = None,
                 valid_to: datetime | str | None = None,
                 system_from: datetime | str | None = None,
                 source_ref: str | None = None,
                 confidence: float | None = None,
                 data_class: str | None = None,
                 workspace_id: str | None = None,
                 extra: Mapping[str, Any] | None = None,
                 actor: str | None = None, reason: str | None = None,
                 fact_id: str | None = None,
                 system_time: datetime | str | None = None) -> TemporalRecord:
        """Insert a new fact version.

        ``valid_from``/``valid_to`` are *world* time (when the fact is true);
        ``system_from`` is *record* time and defaults to now. Pass
        ``system_time`` to backdate belief (rare; used by imports).
        """
        if not subject or not predicate:
            raise ValueError("subject and predicate are required")
        now = _iso(system_time or utcnow())
        vf, vt = _iso(valid_from), _iso(valid_to)
        if vf and vt and parse_ts(vf) >= parse_ts(vt):
            raise ValueError("valid_from must be < valid_to")
        fid = fact_id or uuid.uuid4().hex
        row_id = uuid.uuid4().hex
        with self._lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO v4t_facts"
                " (id, fact_id, version, subject, predicate, object,"
                "  valid_from, valid_to, system_from, system_to, recorded_at,"
                "  source_ref, confidence, data_class, workspace_id,"
                "  supersedes_id, superseded_by, status, extra_json, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row_id, fid, 1, subject, predicate, _encode_object(object),
                 vf, vt, now, None, now, source_ref, confidence, data_class,
                 workspace_id, None, None, "active",
                 json.dumps(dict(extra or {}), ensure_ascii=False, default=str),
                 _iso(utcnow())))
            self._audit(conn, fid, row_id, 1, "insert", actor, reason)
        return self.get(row_id)

    def correct_fact(self, row_id: str, *, object: Any = None,
                     valid_from: datetime | str | None = None,
                     valid_to: datetime | str | None = None,
                     system_to: datetime | str | None = None,
                     close_world: bool = True,
                     close_system: bool = True,
                     source_ref: str | None = None,
                     confidence: float | None = None,
                     actor: str | None = None,
                     reason: str | None = None) -> TemporalRecord:
        """Supersede an existing fact row with corrected fields.

        Default (``close_system=True``): the old row is closed in system
        time at ``system_to`` (default now) and marked ``superseded`` —
        the belief "the old value held" is withdrawn, history preserved.
        Use this when the recorded fact was *wrong*.

        ``close_system=False`` (validity correction): the old row keeps
        its open system window — the system still believes the old value
        was true for its remaining world-time slice — while ``valid_to``
        is truncated at the new row's ``valid_from``. Use this when a new
        value simply takes over at a future/past world time (e.g. "CEO is
        now Bob as of 2024" does not erase the belief that Alice was CEO
        before then). Both rows stay ``status='active'`` and
        ``superseded_by`` links the chain.

        ``close_world=True`` ends the old row's validity at the new row's
        ``valid_from`` (or now) so world-time queries don't see both.
        """
        with self._lock, self.connect() as conn:
            old = self._get_version_row(conn, row_id)
            if old["status"] == "retracted":
                raise ValueError("cannot correct a retracted fact")
            new_vf = _iso(valid_from) if valid_from is not None \
                else old["valid_from"]
            new_vt = _iso(valid_to) if valid_to is not None \
                else old["valid_to"]
            if new_vf and new_vt and parse_ts(new_vf) >= parse_ts(new_vt):
                raise ValueError("valid_from must be < valid_to")
            now = _iso(utcnow())
            sys_close = _iso(system_to) if system_to is not None else now

            # close old row in system time (and optionally world time)
            old_world_to = old["valid_to"]
            if close_world and new_vf and (old_world_to is None
                                           or parse_ts(new_vf)
                                           < parse_ts(old_world_to)):
                old_world_to = new_vf
            old_status = "active" if not close_system else "superseded"
            old_sys_to = None if not close_system else sys_close
            conn.execute(
                "UPDATE v4t_facts SET system_to=?, valid_to=?, status=?"
                " WHERE id=?",
                (old_sys_to, old_world_to, old_status, row_id))
            new_row_id = uuid.uuid4().hex
            new_obj = object if object is not None else _decode_object(
                old["object"])
            new_conf = confidence if confidence is not None \
                else old["confidence"]
            new_src = source_ref if source_ref is not None \
                else old["source_ref"]
            extra = json.loads(old["extra_json"] or "{}")
            conn.execute(
                "INSERT INTO v4t_facts"
                " (id, fact_id, version, subject, predicate, object,"
                "  valid_from, valid_to, system_from, system_to, recorded_at,"
                "  source_ref, confidence, data_class, workspace_id,"
                "  supersedes_id, superseded_by, status, extra_json, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_row_id, old["fact_id"], int(old["version"]) + 1,
                 old["subject"], old["predicate"], _encode_object(new_obj),
                 new_vf, new_vt, now, None, now, new_src, new_conf,
                 old["data_class"], old["workspace_id"], row_id, None,
                 "active", old["extra_json"], now))
            conn.execute("UPDATE v4t_facts SET superseded_by=? WHERE id=?",
                         (new_row_id, row_id))
            self._audit(conn, old["fact_id"], new_row_id,
                        int(old["version"]) + 1, "correct", actor, reason,
                        {"supersedes": row_id, "close_system": close_system})
        return self.get(new_row_id)

    def retract_fact(self, row_id: str, *, system_to: datetime | str | None = None,
                     actor: str | None = None,
                     reason: str | None = None) -> TemporalRecord:
        """Retract a fact: belief withdrawn, world history preserved."""
        with self._lock, self.connect() as conn:
            row = self._get_version_row(conn, row_id)
            if row["status"] == "retracted":
                return self._row_to_record(row)
            close = _iso(system_to) if system_to is not None else _iso(utcnow())
            conn.execute(
                "UPDATE v4t_facts SET system_to=?, status='retracted' WHERE id=?",
                (close, row_id))
            self._audit(conn, row["fact_id"], row_id, row["version"],
                        "retract", actor, reason)
        return self.get(row_id)

    # -------------------------------------------------------------- reads ---

    def get(self, row_id: str) -> TemporalRecord:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM v4t_facts WHERE id=?", (row_id,)).fetchone()
        if row is None:
            raise KeyError(f"temporal fact row not found: {row_id}")
        return self._row_to_record(row)

    def history(self, fact_id: str) -> list[TemporalRecord]:
        """Every recorded version of a fact, oldest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM v4t_facts WHERE fact_id=?"
                " ORDER BY version, system_from", (fact_id,)).fetchall()
        return [self._row_to_record(r) for r in rows]

    # -- query core -----------------------------------------------------------

    @staticmethod
    def _filters(subject: str | None = None,
                 predicate: str | str | Sequence[str] | None = None,
                 object_: Any = None,
                 workspace_id: str | None = None,
                 source_ref: str | None = None,
                 data_class: str | None = None,
                 fact_id: str | None = None,
                 status: str | None = None) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if subject is not None:
            clauses.append("subject=?"); params.append(subject)
        if predicate is not None:
            if isinstance(predicate, str):
                clauses.append("predicate=?"); params.append(predicate)
            else:
                preds = list(predicate)
                if preds:
                    clauses.append(
                        "predicate IN (%s)" % ",".join("?" * len(preds)))
                    params.extend(preds)
        if object_ is not None:
            clauses.append("object=?"); params.append(_encode_object(object_))
        if workspace_id is not None:
            clauses.append("workspace_id=?"); params.append(workspace_id)
        if source_ref is not None:
            clauses.append("source_ref=?"); params.append(source_ref)
        if data_class is not None:
            clauses.append("data_class=?"); params.append(data_class)
        if fact_id is not None:
            clauses.append("fact_id=?"); params.append(fact_id)
        if status is not None:
            clauses.append("status=?"); params.append(status)
        return clauses, params

    @staticmethod
    def _time_clause(world_time: datetime | str | None,
                     system_time: datetime | str | None) -> tuple[list[str], list[Any]]:
        """Half-open interval predicates for the requested point in time."""
        clauses: list[str] = []
        params: list[Any] = []
        if world_time is not None:
            wt = _iso(world_time)
            clauses.append("(valid_from IS NULL OR valid_from<=?)")
            params.append(wt)
            clauses.append("(valid_to IS NULL OR valid_to>?)")
            params.append(wt)
        if system_time is not None:
            st = _iso(system_time)
            clauses.append("(system_from<=?)")
            params.append(st)
            clauses.append("(system_to IS NULL OR system_to>?)")
            params.append(st)
        else:
            # "now" — exclude rows already superseded/retracted
            clauses.append("system_to IS NULL")
            clauses.append("status='active'")
        return clauses, params

    @staticmethod
    def _where(*parts: tuple[list[str], list[Any]]) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        for cl, pa in parts:
            clauses.extend(cl)
            params.extend(pa)
        if not clauses:
            return "", []
        return " WHERE " + " AND ".join(clauses), params

    def _query(self, where: str, params: Sequence[Any],
               order: str = "subject, predicate, system_from") -> list[TemporalRecord]:
        sql = "SELECT * FROM v4t_facts" + where + " ORDER BY " + order
        with self.connect() as conn:
            rows = conn.execute(sql, list(params)).fetchall()
        return [self._row_to_record(r) for r in rows]

    # -- public reads ---------------------------------------------------------

    def facts(self, *, subject: str | None = None,
              predicate: str | str | Sequence[str] | None = None,
              object: Any = None,
              workspace_id: str | None = None,
              source_ref: str | None = None,
              data_class: str | None = None,
              fact_id: str | None = None,
              include_inactive: bool = False) -> list[TemporalRecord]:
        """Current system-time view: facts the system believes *now*.

        World validity is not filtered — use ``as_of`` for point-in-time
        world+system consistency, or ``valid_at`` for a world-time slice of
        current belief.
        """
        fw, fp = self._filters(subject, predicate, object, workspace_id,
                               source_ref, data_class, fact_id,
                               None if include_inactive else "active")
        tw, tp = self._time_clause(None, None)
        where, params = self._where((fw, fp), (tw, tp))
        return self._query(where, params)

    def belief_at(self, system_time: datetime | str,
                  *, subject: str | None = None,
                  predicate: str | str | Sequence[str] | None = None,
                  workspace_id: str | None = None,
                  source_ref: str | None = None,
                  data_class: str | None = None) -> list[TemporalRecord]:
        """"What did we know at system time T?" — belief reconstruction.

        Returns every fact version whose system window covers T, including
        facts later superseded or retracted — that *is* the historical
        belief state. ``status`` is intentionally not filtered: a fact
        retracted at R was still believed for all T < R.
        """
        fw, fp = self._filters(subject, predicate, None, workspace_id,
                               source_ref, data_class)
        tw, tp = self._time_clause(None, system_time)
        where, params = self._where((fw, fp), (tw, tp))
        return self._query(where, params,
                           order="subject, predicate, version")

    def as_of(self, world_time: datetime | str,
              system_time: datetime | str | None = None,
              *, subject: str | None = None,
              predicate: str | str | Sequence[str] | None = None,
              workspace_id: str | None = None,
              source_ref: str | None = None,
              data_class: str | None = None) -> list[TemporalRecord]:
        """Point-in-time consistent view.

        Returns facts that were (a) true in the world at ``world_time`` and
        (b) believed by the system at ``system_time`` (default: now).
        """
        fw, fp = self._filters(subject, predicate, None, workspace_id,
                               source_ref, data_class)
        tw, tp = self._time_clause(world_time, system_time)
        where, params = self._where((fw, fp), (tw, tp))
        return self._query(where, params,
                           order="subject, predicate, valid_from")

    def valid_at(self, world_time: datetime | str,
                 *, subject: str | None = None,
                 predicate: str | str | Sequence[str] | None = None,
                 workspace_id: str | None = None) -> list[TemporalRecord]:
        """World-time slice of currently-believed facts."""
        fw, fp = self._filters(subject, predicate, None, workspace_id)
        wt = _iso(world_time)
        tw = ["(valid_from IS NULL OR valid_from<=?)",
              "(valid_to IS NULL OR valid_to>?)",
              "system_to IS NULL", "status='active'"]
        where, params = self._where((fw, fp), (tw, [wt, wt]))
        return self._query(where, params,
                           order="subject, predicate, valid_from")

    def dependent_facts(self, source_ref: str) -> list[TemporalRecord]:
        """All fact versions citing ``source_ref`` — impact-traversal seed
        when a source is updated/retracted/corrected."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM v4t_facts WHERE source_ref=?"
                " ORDER BY fact_id, version", (source_ref,)).fetchall()
        return [self._row_to_record(r) for r in rows]

    def revision_log(self, fact_id: str | None = None,
                     limit: int = 200) -> list[dict[str, Any]]:
        """Belief revision audit trail, newest first."""
        with self.connect() as conn:
            if fact_id:
                rows = conn.execute(
                    "SELECT * FROM v4t_revision_log WHERE fact_id=?"
                    " ORDER BY seq DESC LIMIT ?", (fact_id, limit)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM v4t_revision_log"
                    " ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["detail"] = json.loads(d.pop("detail_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                d["detail"] = {}
            out.append(d)
        return out

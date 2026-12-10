"""PluginRegistry — persistence + lifecycle for v4 plugin manifests.

Backed by SQLite ``v4_plugins`` inside ``data/v4_plugins.sqlite3``
(additive ``CREATE TABLE IF NOT EXISTS``; schema owned here so the
package is self-contained). Follows the same conn/path/duck-typed
connection pattern as ``v4.owis.registry.WebSourceRegistry``.

Lifecycle (manifest.LIFECYCLE_STATES):

    draft -> reviewed -> enabled -> disabled -> deprecated

``reviewed`` is gated on :meth:`PluginManifest.review_checklist` —
every required PLUGIN_REVIEW_CHECKLIST.md field must be evidenced in
the manifest before the transition is accepted.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ... import dbutil
from .grants import CapabilityGrants, GrantPolicy, grants_for
from .manifest import (
    LIFECYCLE_STATES,
    RUNNABLE_STATES,
    ManifestError,
    PluginManifest,
    can_transition,
)

DEFAULT_DB_NAME = "v4_plugins.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_plugins (
    plugin_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    kind TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'draft',
    manifest_json TEXT NOT NULL,
    review_notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    enabled_at TEXT,
    disabled_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_plugins_state ON v4_plugins(state);
CREATE INDEX IF NOT EXISTS idx_v4_plugins_kind ON v4_plugins(kind);
"""


class PluginStateError(ValueError):
    """Raised on invalid lifecycle transitions or unreviewed enable."""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PluginRegistry:
    """CRUD + lifecycle service over ``v4_plugins``.

    Parameters
    ----------
    conn:
        An open ``sqlite3.Connection``, a ``Path``/``str`` database path
        (e.g. ``data_root / "v4_plugins.sqlite3"``), or a duck-typed object
        with a ``connect()`` context manager.
    """

    def __init__(self, conn: sqlite3.Connection | str | Path | Any) -> None:
        self._conn = conn
        with self._connect() as c:
            c.executescript(_SCHEMA)
            dbutil.stamp_schema_version(c, "v4.plugins", 1)
            c.commit()

    # -- connection handling (same pattern as v4.owis.registry) --------------
    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = self._conn
        if isinstance(conn, sqlite3.Connection):
            conn.row_factory = sqlite3.Row
            yield conn
            conn.commit()
            return
        if isinstance(conn, (str, Path)):
            path = Path(conn)
            path.parent.mkdir(parents=True, exist_ok=True)
            c = dbutil.connect(path, timeout=10, wal=True)
            c.row_factory = sqlite3.Row
            try:
                yield c
                c.commit()
            finally:
                c.close()
            return
        with conn.connect() as c:
            yield c

    def close(self) -> None:
        """No-op for borrowed connections; path connections are per-call."""

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _row_to_manifest(row: sqlite3.Row | dict) -> PluginManifest:
        data = json.loads(row["manifest_json"])
        # review_status lives on the row (authoritative) — keep manifest copy
        # in sync so grants/lifecycle see the current state.
        data["review_status"] = row["state"]
        return PluginManifest.from_dict(data)

    @staticmethod
    def _manifest_state(manifest: PluginManifest) -> str:
        return manifest.review_status

    # -- registration ----------------------------------------------------------

    def register(self, raw: dict[str, Any]) -> PluginManifest:
        """Validate and store a manifest as ``draft`` (or its declared state
        if already past draft, e.g. bridged built-ins registered as
        ``reviewed``/``enabled``).

        Re-registering an existing id replaces the row only while the
        existing row is ``draft`` or ``disabled``; reviewed/enabled rows
        are immutable until deprecated (register a new version under a new
        id or disable first — v1 keeps one row per id).
        """
        manifest = PluginManifest.from_dict(raw)
        state = self._manifest_state(manifest)
        if state not in LIFECYCLE_STATES:
            raise ManifestError([f"unknown review_status {state!r}"])
        if state in ("reviewed", "enabled"):
            # Same gate as transition(): a manifest cannot enter the
            # reviewed/enabled band without satisfying the checklist —
            # including self-declared states at registration time.
            missing = manifest.review_checklist()
            if missing:
                raise ManifestError(
                    [f"cannot register as {state!r}; missing checklist "
                     f"items: {missing}"])
        now = _utcnow_iso()
        with self._connect() as c:
            existing = c.execute(
                "SELECT state FROM v4_plugins WHERE plugin_id = ?",
                (manifest.id,)).fetchone()
            if existing is not None:
                cur = existing["state"] if not isinstance(existing, dict) \
                    else existing["state"]
                if cur not in ("draft", "disabled", "deprecated"):
                    raise PluginStateError(
                        f"plugin {manifest.id!r} is {cur}; cannot "
                        "re-register over a reviewed/enabled row")
                c.execute(
                    "UPDATE v4_plugins SET version=?, kind=?, state=?, "
                    "manifest_json=?, review_notes=?, updated_at=?, "
                    "enabled_at=NULL, disabled_at=? WHERE plugin_id=?",
                    (manifest.version, manifest.kind, state,
                     json.dumps(manifest.to_dict(), sort_keys=True),
                     manifest.review_notes, now,
                     now if state == "disabled" else None,
                     manifest.id))
            else:
                c.execute(
                    "INSERT INTO v4_plugins (plugin_id, version, kind, "
                    "state, manifest_json, review_notes, created_at, "
                    "updated_at, enabled_at, disabled_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (manifest.id, manifest.version, manifest.kind, state,
                     json.dumps(manifest.to_dict(), sort_keys=True),
                     manifest.review_notes, now, now,
                     now if state == "enabled" else None,
                     now if state == "disabled" else None))
        return manifest

    def validate(self, raw: dict[str, Any]) -> PluginManifest:
        """Validate without persisting. Returns the manifest or raises."""
        return PluginManifest.from_dict(raw)

    # -- lifecycle -------------------------------------------------------------

    def transition(self, plugin_id: str, target: str,
                   review_notes: str | None = None) -> PluginManifest:
        """Move ``plugin_id`` to ``target`` enforcing transitions + review gate.

        ``target='reviewed'`` requires :meth:`PluginManifest.review_checklist`
        to return no missing items. ``target='enabled'`` additionally
        requires the current state to be ``reviewed`` (or ``disabled`` for
        re-enable) — i.e. the normal path; direct draft->enabled is not a
        declared transition and is rejected.
        """
        if target not in LIFECYCLE_STATES:
            raise PluginStateError(f"unknown state {target!r}")
        with self._connect() as c:
            row = c.execute(
                "SELECT * FROM v4_plugins WHERE plugin_id = ?",
                (plugin_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown plugin {plugin_id!r}")
            current = row["state"]
            if not can_transition(current, target):
                raise PluginStateError(
                    f"invalid transition {current} -> {target} for "
                    f"{plugin_id!r}")
            manifest = self._row_to_manifest(row)
            if target == "reviewed":
                missing = manifest.review_checklist()
                if missing:
                    raise PluginStateError(
                        f"cannot mark {plugin_id!r} reviewed; missing "
                        f"checklist items: {missing}")
            now = _utcnow_iso()
            enabled_at = row["enabled_at"]
            disabled_at = row["disabled_at"]
            notes = review_notes if review_notes is not None \
                else row["review_notes"]
            if target == "enabled":
                enabled_at = now
                disabled_at = None
            elif target == "disabled":
                disabled_at = now
            # keep manifest_json's review_status in sync
            data = manifest.to_dict()
            data["review_status"] = target
            if review_notes is not None:
                data["review_notes"] = review_notes
            c.execute(
                "UPDATE v4_plugins SET state=?, manifest_json=?, "
                "review_notes=?, updated_at=?, enabled_at=?, "
                "disabled_at=? WHERE plugin_id=?",
                (target, json.dumps(data, sort_keys=True), notes, now,
                 enabled_at, disabled_at, plugin_id))
        return self.get(plugin_id)  # type: ignore[return-value]

    def mark_reviewed(self, plugin_id: str,
                      review_notes: str | None = None) -> PluginManifest:
        return self.transition(plugin_id, "reviewed", review_notes)

    def enable(self, plugin_id: str) -> PluginManifest:
        return self.transition(plugin_id, "enabled")

    def disable(self, plugin_id: str) -> PluginManifest:
        return self.transition(plugin_id, "disabled")

    def deprecate(self, plugin_id: str,
                  review_notes: str | None = None) -> PluginManifest:
        return self.transition(plugin_id, "deprecated", review_notes)

    # -- queries ----------------------------------------------------------------

    def get(self, plugin_id: str) -> PluginManifest | None:
        with self._connect() as c:
            row = c.execute(
                "SELECT * FROM v4_plugins WHERE plugin_id = ?",
                (plugin_id,)).fetchone()
        return self._row_to_manifest(row) if row is not None else None

    def get_state(self, plugin_id: str) -> str | None:
        with self._connect() as c:
            row = c.execute(
                "SELECT state FROM v4_plugins WHERE plugin_id = ?",
                (plugin_id,)).fetchone()
        return row["state"] if row is not None else None

    def list(self, state: str | None = None,
             kind: str | None = None) -> list[PluginManifest]:
        clauses: list[str] = []
        params: list[Any] = []
        if state is not None:
            clauses.append("state = ?")
            params.append(state)
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as c:
            rows = c.execute(
                f"SELECT * FROM v4_plugins {where} "
                "ORDER BY plugin_id", params).fetchall()
        return [self._row_to_manifest(r) for r in rows]

    def runnable(self) -> list[PluginManifest]:
        """Manifests in a runnable state (``enabled``)."""
        return self.list(state="enabled")

    def grants_for(self, plugin_id: str,
                   policy: GrantPolicy | dict[str, Any] | None = None
                   ) -> CapabilityGrants | None:
        """Effective capability grants for a plugin, or None if unknown.

        Grants are computed regardless of lifecycle state — callers must
        check ``get_state``/``runnable`` before executing; the runtime
        contract (sandbox_contract.py) enforces that only enabled plugins
        may run.
        """
        manifest = self.get(plugin_id)
        if manifest is None:
            return None
        return grants_for(manifest, policy)

    def pending_review(self) -> list[PluginManifest]:
        """Drafts whose checklist is fully satisfied (ready to review)."""
        out = []
        for m in self.list(state="draft"):
            if not m.review_checklist():
                out.append(m)
        return out

"""Checkpoint envelopes for resumable V5 task execution — pydantic, frozen.

A :class:`CheckpointEnvelope` is the portable, tamper-evident record of "task
X of run Y in mission Z reached state S given input fingerprint F". The
``checksum`` field covers every other field via :func:`canonical_json`, so
any post-hoc mutation is detectable. :meth:`CheckpointEnvelope.validate_context`
binds the envelope to its expected execution context — a checkpoint minted
for a different task/run/mission/input is rejected even if its checksum is
internally consistent.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .idempotency import canonical_json

SCHEMA_VERSION = "v5.checkpoint/1"
CHECKSUM_PREFIX = "sha256:"

#: Default cap on the canonical-JSON size of ``state`` + ``metadata`` —
#: checkpoints are resume hints, not payload stores.
DEFAULT_MAX_STATE_BYTES = 64 * 1024

#: Key names that must never be persisted into a checkpoint — the store
#: rejects them outright rather than relying on callers to self-censor.
_SECRET_KEY_RE = re.compile(
    r"secret|password|passwd|token|api[_-]?key|private[_-]?key|"
    r"credential|authorization",
    re.IGNORECASE,
)


class V5CheckpointError(Exception):
    """Base class for durable-checkpoint failures."""


class CheckpointIntegrityError(V5CheckpointError):
    """A stored checkpoint failed checksum/schema/context validation.

    Raised on READ — a tampered or foreign-schema row is never silently
    returned; callers must treat the task as needing review.
    """


class CheckpointStoreError(V5CheckpointError):
    """The store refused or failed a write (size cap, secret keys, IO)."""


def _assert_no_secret_keys(obj: Any, path: str = "state") -> None:
    """Reject checkpoint payloads carrying secret-looking keys."""
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            k = str(key)
            if _SECRET_KEY_RE.search(k):
                raise CheckpointStoreError(
                    f"checkpoint {path} contains secret-like key {k!r}")
            _assert_no_secret_keys(value, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, value in enumerate(obj):
            _assert_no_secret_keys(value, f"{path}[{i}]")


def _assert_within_size(state: Mapping[str, Any],
                        metadata: Mapping[str, Any],
                        max_state_bytes: int) -> None:
    size = len(canonical_json({"state": dict(state),
                               "metadata": dict(metadata)}).encode("utf-8"))
    if size > max_state_bytes:
        raise CheckpointStoreError(
            f"checkpoint state+metadata is {size} bytes "
            f"(cap {max_state_bytes})")


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def _checksum_for(fields: dict[str, Any]) -> str:
    digest = hashlib.sha256(
        canonical_json(fields).encode("utf-8")).hexdigest()
    return f"{CHECKSUM_PREFIX}{digest}"


class CheckpointEnvelope(BaseModel):
    """Immutable checkpoint record (schema ``v5.checkpoint/1``).

    ``state`` is an opaque executor-defined snapshot (must be JSON-
    canonicalizable). ``input_fingerprint`` binds the checkpoint to the exact
    input it was produced from — resume logic compares it against the current
    request fingerprint and refuses to continue on mismatch.
    """
    model_config = ConfigDict(frozen=True)

    schema_version: str = SCHEMA_VERSION
    checkpoint_seq: int = Field(ge=0)
    mission_id: str
    task_id: str
    run_id: str
    input_fingerprint: str
    state: dict[str, Any] = Field(default_factory=dict)
    checksum: str
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_schema_and_checksum(self) -> CheckpointEnvelope:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"unsupported checkpoint schema_version "
                f"'{self.schema_version}' (expected '{SCHEMA_VERSION}')")
        if not self.checksum.startswith(CHECKSUM_PREFIX):
            raise ValueError("checksum must be a 'sha256:' digest")
        expected = self.compute_checksum()
        if self.checksum != expected:
            raise ValueError("checkpoint checksum mismatch (tampered envelope)")
        return self

    def _checksum_fields(self) -> dict[str, Any]:
        """All fields except ``checksum`` — the signed payload."""
        return self.model_dump(mode="json", exclude={"checksum"})

    def compute_checksum(self) -> str:
        return _checksum_for(self._checksum_fields())

    def verify_checksum(self) -> bool:
        return self.checksum == self.compute_checksum()

    def validate_context(self, *, mission_id: str, task_id: str,
                         run_id: str, input_fingerprint: str) -> None:
        """Raise :class:`ValueError` unless this envelope belongs to the
        given execution context and input fingerprint."""
        mismatches = {
            "mission_id": (self.mission_id, mission_id),
            "task_id": (self.task_id, task_id),
            "run_id": (self.run_id, run_id),
            "input_fingerprint": (self.input_fingerprint, input_fingerprint),
        }
        bad = [name for name, (have, want) in mismatches.items() if have != want]
        if bad:
            raise ValueError(
                f"checkpoint context mismatch on: {', '.join(bad)}")

    @classmethod
    def create(cls, *, mission_id: str, task_id: str, run_id: str,
               input_fingerprint: str, checkpoint_seq: int = 0,
               state: dict[str, Any] | None = None,
               metadata: dict[str, Any] | None = None,
               schema_version: str = SCHEMA_VERSION) -> CheckpointEnvelope:
        """Build an envelope with a freshly computed checksum.

        ``input_fingerprint`` is typically :func:`request_fingerprint` output
        for the task's input payload under the mission scope.
        """
        fields: dict[str, Any] = {
            "schema_version": schema_version,
            "checkpoint_seq": checkpoint_seq,
            "mission_id": mission_id,
            "task_id": task_id,
            "run_id": run_id,
            "input_fingerprint": input_fingerprint,
            "state": dict(state or {}),
            "metadata": dict(metadata or {}),
        }
        return cls(checksum=_checksum_for(fields), **fields)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


# ------------------------------------------------------- durable stores
#
# ``CheckpointEnvelope`` is the portable record; the stores below are the
# production wiring. Rows are keyed by ``(scope, mission_id, run_id,
# task_id, checkpoint_seq)`` — ``scope`` is the idempotency/ownership
# boundary (e.g. ``"user:u1"``) and is ALSO stamped into the envelope's
# ``metadata`` at write time so the checksum covers it: tampering with
# the scope column alone breaks the metadata/scope cross-check on read.
# ``owner`` is an optional finer-grained principal binding stored as a
# column; ``latest(owner=...)`` only returns rows owned by that owner or
# legacy owner-less rows.


class _CheckpointStoreBase:
    """Shared write path: seq allocation, size/secret guards, envelope
    construction. Subclasses implement row persistence."""

    def __init__(self, *, max_state_bytes: int = DEFAULT_MAX_STATE_BYTES
                 ) -> None:
        self._max_state_bytes = int(max_state_bytes)
        if self._max_state_bytes <= 0:
            raise ValueError("max_state_bytes must be positive")
        # Sequence allocation and persistence are one logical operation.
        # Serialize append calls on a store instance so worker threads cannot
        # allocate the same checkpoint sequence before either write commits.
        self._append_lock = threading.RLock()

    # -- subclass hooks -------------------------------------------------
    def _next_seq(self, scope: str, mission_id: str, run_id: str,
                  task_id: str) -> int: ...
    def _insert(self, envelope: CheckpointEnvelope, *, scope: str,
                owner: str | None) -> None: ...
    def _fetch_latest(self, scope: str, mission_id: str, run_id: str,
                      task_id: str, owner: str | None
                      ) -> CheckpointEnvelope | None: ...
    def _fetch_all(self, scope: str, mission_id: str
                   ) -> list[CheckpointEnvelope]: ...

    # -- public API -----------------------------------------------------
    def append(self, *, scope: str, mission_id: str, task_id: str,
               run_id: str, input_fingerprint: str,
               state: Mapping[str, Any] | None = None,
               metadata: Mapping[str, Any] | None = None,
               owner: str | None = None) -> CheckpointEnvelope:
        """Persist the next checkpoint for ``(scope, mission, run, task)``.

        ``checkpoint_seq`` is allocated monotonically per key. ``scope``
        and ``owner`` are stamped into ``metadata`` (caller values cannot
        override them) so the envelope checksum binds them.
        """
        for name, value in (("scope", scope), ("mission_id", mission_id),
                            ("task_id", task_id), ("run_id", run_id),
                            ("input_fingerprint", input_fingerprint)):
            if not isinstance(value, str) or not value.strip():
                raise CheckpointStoreError(
                    f"checkpoint {name} must be a non-empty string")
        state_d = dict(state or {})
        meta_d = dict(metadata or {})
        meta_d["scope"] = scope
        if owner:
            meta_d["owner"] = str(owner)
        _assert_no_secret_keys(state_d, "state")
        _assert_no_secret_keys(meta_d, "metadata")
        _assert_within_size(state_d, meta_d, self._max_state_bytes)
        with self._append_lock:
            seq = self._next_seq(scope, mission_id, run_id, task_id)
            envelope = CheckpointEnvelope.create(
                mission_id=mission_id, task_id=task_id, run_id=run_id,
                input_fingerprint=input_fingerprint, checkpoint_seq=seq,
                state=state_d, metadata=meta_d)
            self._insert(envelope, scope=scope, owner=owner)
            return envelope

    def put(self, envelope: CheckpointEnvelope, *, scope: str,
            owner: str | None = None) -> None:
        """Persist a pre-built envelope verbatim (advanced use)."""
        if not envelope.verify_checksum():
            raise CheckpointIntegrityError(
                "refusing to store envelope with invalid checksum")
        _assert_no_secret_keys(envelope.state, "state")
        _assert_no_secret_keys(envelope.metadata, "metadata")
        _assert_within_size(envelope.state, envelope.metadata,
                            self._max_state_bytes)
        self._insert(envelope, scope=scope, owner=owner)

    def latest(self, *, scope: str, mission_id: str, task_id: str,
               run_id: str, owner: str | None = None
               ) -> CheckpointEnvelope | None:
        """Newest checkpoint for the key, or ``None``.

        Raises :class:`CheckpointIntegrityError` on any decode, checksum,
        schema-version or scope-binding failure — a bad row is never
        returned as if it were valid.
        """
        return self._fetch_latest(scope, mission_id, run_id, task_id,
                                  owner)

    def all_for_mission(self, *, scope: str, mission_id: str
                        ) -> list[CheckpointEnvelope]:
        """All stored checkpoints for a mission, seq-ordered per task."""
        return self._fetch_all(scope, mission_id)

    def close(self) -> None:  # pragma: no cover - trivial
        pass

    # -- shared decode --------------------------------------------------
    @staticmethod
    def _decode(payload: str, *, scope: str) -> CheckpointEnvelope:
        try:
            data = json.loads(payload)
            envelope = CheckpointEnvelope(**data)
        except Exception as exc:  # noqa: BLE001 - any decode failure is
            # untrusted input: checksum, schema_version, required fields.
            raise CheckpointIntegrityError(
                f"checkpoint payload failed validation: "
                f"{type(exc).__name__}: {exc}") from exc
        # Scope binding: rows written via append() carry metadata.scope;
        # if present it MUST equal the queried scope column — a row whose
        # scope column was rewritten is rejected, not re-homed.
        meta_scope = envelope.metadata.get("scope")
        if meta_scope is not None and str(meta_scope) != str(scope):
            raise CheckpointIntegrityError(
                "checkpoint scope binding mismatch "
                f"(row scope={scope!r}, envelope scope={meta_scope!r})")
        return envelope


class InMemoryCheckpointStore(_CheckpointStoreBase):
    """Process-local store — tests and ``data_root=None`` runtimes."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._lock = threading.RLock()
        self._rows: dict[tuple[str, str, str, str],
                         list[tuple[int, CheckpointEnvelope]]] = {}

    def _key(self, scope: str, mission_id: str, run_id: str,
             task_id: str) -> tuple[str, str, str, str]:
        return (scope, mission_id, run_id, task_id)

    def _next_seq(self, scope: str, mission_id: str, run_id: str,
                  task_id: str) -> int:
        with self._lock:
            rows = self._rows.get(
                self._key(scope, mission_id, run_id, task_id), [])
            return (rows[-1][0] + 1) if rows else 0

    def _insert(self, envelope: CheckpointEnvelope, *, scope: str,
                owner: str | None) -> None:
        del owner  # in-memory rows are already scope-keyed
        with self._lock:
            self._rows.setdefault(
                self._key(scope, envelope.mission_id, envelope.run_id,
                          envelope.task_id),
                []).append((envelope.checkpoint_seq, envelope))

    def _fetch_latest(self, scope: str, mission_id: str, run_id: str,
                      task_id: str, owner: str | None
                      ) -> CheckpointEnvelope | None:
        del owner
        with self._lock:
            rows = self._rows.get(
                self._key(scope, mission_id, run_id, task_id), [])
            return rows[-1][1] if rows else None

    def _fetch_all(self, scope: str, mission_id: str
                   ) -> list[CheckpointEnvelope]:
        with self._lock:
            out: list[CheckpointEnvelope] = []
            for (sc, mid, _rid, _tid), rows in self._rows.items():
                if sc == scope and mid == mission_id:
                    out.extend(env for _seq, env in rows)
            out.sort(key=lambda e: (e.task_id, e.checkpoint_seq))
            return out


class SQLiteCheckpointStore(_CheckpointStoreBase):
    """Durable checkpoint store — one ``v5.checkpoints`` row per seq.

    Same conventions as ``SQLiteHandoffStore``: dedicated file under the
    data root, RLock-serialized connection safe across worker threads,
    ``synchronous=FULL``, caller owns :meth:`close`.
    """

    def __init__(self, path: str | Path, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(
            str(path), timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=DELETE")
        self._conn.execute("PRAGMA synchronous=FULL")
        if str(path) != ":memory:":
            import os
            os.chmod(self.path, 0o600)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS v5_checkpoints (
                scope TEXT NOT NULL,
                mission_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                checkpoint_seq INTEGER NOT NULL,
                owner TEXT,
                schema_version TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (scope, mission_id, run_id, task_id,
                             checkpoint_seq)
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_v5_checkpoints_mission "
            "ON v5_checkpoints(scope, mission_id)")
        self._conn.commit()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("SQLiteCheckpointStore is closed")

    def _next_seq(self, scope: str, mission_id: str, run_id: str,
                  task_id: str) -> int:
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT MAX(checkpoint_seq) AS s FROM v5_checkpoints "
                "WHERE scope=? AND mission_id=? AND run_id=? AND task_id=?",
                (scope, mission_id, run_id, task_id)).fetchone()
            return (int(row["s"]) + 1) if row["s"] is not None else 0

    def _insert(self, envelope: CheckpointEnvelope, *, scope: str,
                owner: str | None) -> None:
        payload = canonical_json(envelope.to_dict())
        with self._lock:
            self._ensure_open()
            with self._conn:
                self._conn.execute(
                    "INSERT INTO v5_checkpoints (scope, mission_id, "
                    "run_id, task_id, checkpoint_seq, owner, "
                    "schema_version, payload, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (scope, envelope.mission_id, envelope.run_id,
                     envelope.task_id, envelope.checkpoint_seq, owner,
                     envelope.schema_version, payload, _utcnow_iso()))

    @staticmethod
    def _owner_clause(owner: str | None) -> tuple[str, list[Any]]:
        """Owner filter: a scoped read sees its own rows plus legacy
        owner-less rows; it never sees another owner's rows."""
        if owner is None:
            return "", []
        return " AND (owner = ? OR owner IS NULL)", [str(owner)]

    def _row_to_envelope(self, row: sqlite3.Row, *, scope: str
                         ) -> CheckpointEnvelope:
        envelope = self._decode(row["payload"], scope=scope)
        # The schema_version column is a secondary integrity signal: a
        # row whose column disagrees with its (checksum-valid) payload
        # was written by something other than this store.
        if str(row["schema_version"]) != envelope.schema_version:
            raise CheckpointIntegrityError(
                "checkpoint schema_version column mismatch "
                f"(column={row['schema_version']!r}, "
                f"payload={envelope.schema_version!r})")
        return envelope

    def _fetch_latest(self, scope: str, mission_id: str, run_id: str,
                      task_id: str, owner: str | None
                      ) -> CheckpointEnvelope | None:
        clause, args = self._owner_clause(owner)
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT schema_version, payload FROM v5_checkpoints "
                "WHERE scope=? AND mission_id=? AND run_id=? AND task_id=?"
                + clause +
                " ORDER BY checkpoint_seq DESC LIMIT 1",
                [scope, mission_id, run_id, task_id, *args]).fetchone()
        if row is None:
            return None
        return self._row_to_envelope(row, scope=scope)

    def _fetch_all(self, scope: str, mission_id: str
                   ) -> list[CheckpointEnvelope]:
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT scope, schema_version, payload FROM v5_checkpoints "
                "WHERE scope=? AND mission_id=? "
                "ORDER BY task_id, run_id, checkpoint_seq",
                (scope, mission_id)).fetchall()
        return [self._row_to_envelope(r, scope=scope) for r in rows]

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

"""ReproRecord — durable reproducibility records for v4 runs.

Captures the full run context required by
``docs/v4/packages/master_v4/07_INTELLIGENCE_AND_AGENTS/REPRODUCIBILITY.md``:

- original question and scope;
- plan and revisions;
- source IDs and captured versions (per-source content hashes);
- search queries, filters and retrieval settings;
- embedding / reranker versions;
- model/provider/runtime and parameters (incl. quantization);
- agent definitions and versions, prompt/template versions;
- tools and parameters;
- outputs and hashes;
- timestamps, duration, cost and failures;
- human interventions, edits and approvals;
- evaluation and reviewer outcomes;
- policy decisions.

Storage: ``v4_repro_records`` sqlite table. Default path is
``<backend>/data/v4_repro.sqlite3`` (see :func:`default_db_path`);
override with ``RAMA_V4_REPRO_DB``.

``inputs_hash`` is a sha256 over the canonical replay-relevant inputs
(question, scope, plan, retrieval config+versions, model+params, prompt
version/hash, agent manifest version, tool params). Two records with equal
``inputs_hash`` are candidates for *exact replay*; differences are reported
section-by-section by :mod:`rama_server.v4.repro.replay`.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ... import dbutil
from ._common import (
    CONTEXT_SECTIONS,
    canonical,
    default_db_path,
    dumps,
    hash_obj,
    loads,
    new_id,
    utcnow,
)

RECORD_KINDS = frozenset({
    "answer_pipeline",   # rag/pipeline.py AnswerPipeline.run
    "agent_run",         # v4/agents/runtime.py AgentRun
    "sydney_job",        # sydney platform_hardening JobStore job
    "mission",           # v4/missions run artifact
    "generic",           # caller-defined
})

RECORD_STATUSES = frozenset({
    "running", "completed", "failed", "cancelled", "denied",
})

# Context keys persisted inside ``context_json`` (everything except the
# indexed columns). Ordered for readability; order is irrelevant to hashes.
CONTEXT_KEYS = (
    "question",
    "scope",
    "plan",
    "plan_revisions",
    "sources",
    "retrieval",
    "model",
    "prompt",
    "agent",
    "tools",
    "outputs",
    "interventions",
    "policy_decisions",
    "evaluations",
    "timings",
    "cost",
    "notes",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_repro_records (
    record_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    tenant_id TEXT NOT NULL,
    owner_id TEXT,
    workspace_id TEXT,
    project_id TEXT,
    correlation_id TEXT NOT NULL,
    run_ref TEXT,
    status TEXT NOT NULL DEFAULT 'completed',
    error TEXT,
    inputs_hash TEXT NOT NULL,
    output_hash TEXT,
    started_at TEXT,
    finished_at TEXT,
    duration_ms REAL,
    context_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_repro_kind
    ON v4_repro_records(kind, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_repro_tenant
    ON v4_repro_records(tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_repro_correlation
    ON v4_repro_records(correlation_id);
CREATE INDEX IF NOT EXISTS idx_v4_repro_run_ref
    ON v4_repro_records(run_ref);
CREATE INDEX IF NOT EXISTS idx_v4_repro_inputs_hash
    ON v4_repro_records(inputs_hash);
"""


# ---------------------------------------------------------------------------
# Record value object
# ---------------------------------------------------------------------------

@dataclass
class ReproRecord:
    """In-memory representation of one reproducibility record.

    All ``*_json``-style fields are plain Python objects; hashing and
    serialization happen in :meth:`to_dict` / :meth:`compute_inputs_hash`.
    """

    kind: str = "generic"
    label: str = ""
    tenant_id: str = "default"
    owner_id: str | None = None
    workspace_id: str | None = None
    project_id: str | None = None
    correlation_id: str | None = None
    run_ref: str | None = None          # external id: agent run_id, job_id, chat turn…
    status: str = "completed"
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    duration_ms: float | None = None
    # --- captured context (see CONTEXT_KEYS) ---
    question: str | None = None
    scope: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None
    plan_revisions: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    retrieval: dict[str, Any] = field(default_factory=dict)
    model: dict[str, Any] = field(default_factory=dict)
    prompt: dict[str, Any] = field(default_factory=dict)
    agent: dict[str, Any] | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    interventions: list[dict[str, Any]] = field(default_factory=list)
    policy_decisions: list[dict[str, Any]] = field(default_factory=list)
    evaluations: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, Any] = field(default_factory=dict)
    cost: dict[str, Any] | None = None
    notes: str | None = None
    # --- derived ---
    record_id: str = field(default_factory=lambda: new_id("rep"))
    inputs_hash: str = ""
    output_hash: str = ""
    created_at: str = field(default_factory=utcnow)
    updated_at: str = field(default_factory=utcnow)

    # -- normalization -----------------------------------------------------

    def _ctx(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in CONTEXT_KEYS}

    @staticmethod
    def _norm_sources(sources: Any) -> list[dict[str, Any]]:
        """Coerce sources to a canonical list of dicts (drop text bodies)."""
        out: list[dict[str, Any]] = []
        for s in sources or []:
            if isinstance(s, str):
                out.append({"source_id": s})
                continue
            if not isinstance(s, dict):
                out.append({"value": s})
                continue
            item = dict(s)
            # Never persist full record text inside the source manifest; the
            # content hash is the version proxy.
            if "text" in item and "text_sha256" not in item:
                item["text_sha256"] = hash_obj(item.pop("text"))
            elif "text" in item:
                item.pop("text", None)
            out.append(item)
        return out

    @staticmethod
    def _norm_outputs(outputs: Any) -> list[dict[str, Any]]:
        """Each output: {name, sha256, bytes/chars, text?}."""
        out: list[dict[str, Any]] = []
        for o in outputs or []:
            if isinstance(o, str):
                out.append({"name": "output", "text": o,
                            "sha256": hash_obj(o), "chars": len(o)})
                continue
            if not isinstance(o, dict):
                out.append({"name": "output", "value": o})
                continue
            item = dict(o)
            text = item.get("text")
            if isinstance(text, str) and "sha256" not in item:
                item["sha256"] = hash_obj(text)
                item["chars"] = len(text)
            out.append(item)
        return out

    def finalize_hashes(self) -> "ReproRecord":
        """(Re)compute ``inputs_hash`` and ``output_hash`` from context."""
        self.sources = self._norm_sources(self.sources)
        self.outputs = self._norm_outputs(self.outputs)
        ctx = self.to_context()
        ctx["_kind"] = self.kind
        self.inputs_hash = compute_inputs_hash(ctx)
        self.output_hash = hash_obj(self.outputs) if self.outputs else ""
        self.updated_at = utcnow()
        return self

    # -- serialization ------------------------------------------------------

    def to_context(self) -> dict[str, Any]:
        ctx = self._ctx()
        ctx["sources"] = self._norm_sources(ctx.get("sources"))
        ctx["outputs"] = self._norm_outputs(ctx.get("outputs"))
        return ctx

    def to_dict(self) -> dict[str, Any]:
        ctx = self.to_context()
        return {
            "record_id": self.record_id,
            "kind": self.kind,
            "label": self.label,
            "tenant_id": self.tenant_id,
            "owner_id": self.owner_id,
            "workspace_id": self.workspace_id,
            "project_id": self.project_id,
            "correlation_id": self.correlation_id or self.record_id,
            "run_ref": self.run_ref,
            "status": self.status,
            "error": self.error,
            "inputs_hash": self.inputs_hash,
            "output_hash": self.output_hash,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            **{k: ctx.get(k) for k in CONTEXT_KEYS},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReproRecord":
        rec = cls()
        for f in cls.__dataclass_fields__:
            if f in data and data[f] is not None:
                setattr(rec, f, data[f])
        # ensure list/dict fields are sane even when stored JSON was odd
        rec.plan_revisions = list(rec.plan_revisions or [])
        rec.sources = cls._norm_sources(rec.sources)
        rec.tools = list(rec.tools or [])
        rec.outputs = cls._norm_outputs(rec.outputs)
        rec.interventions = list(rec.interventions or [])
        rec.policy_decisions = list(rec.policy_decisions or [])
        rec.retrieval = dict(rec.retrieval or {})
        rec.model = dict(rec.model or {})
        rec.prompt = dict(rec.prompt or {})
        rec.evaluations = dict(rec.evaluations or {})
        rec.timings = dict(rec.timings or {})
        if not rec.inputs_hash:
            rec.finalize_hashes()
        return rec


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------

def _inputs_projection(ctx: dict[str, Any]) -> dict[str, Any]:
    """The replay-relevant subset hashed into ``inputs_hash``.

    Excludes volatile/runtime-only fields (timings, interventions,
    evaluations, outputs, notes) so that a re-run with the same inputs
    produces the same ``inputs_hash`` even though wall-clock timings and
    later human edits differ.
    """
    return {
        "kind": ctx.get("_kind"),
        "question": ctx.get("question"),
        "scope": ctx.get("scope"),
        "plan": ctx.get("plan"),
        "retrieval": ctx.get("retrieval"),
        "model": ctx.get("model"),
        "prompt": ctx.get("prompt"),
        "agent": ctx.get("agent"),
        "tools": ctx.get("tools"),
    }


def compute_inputs_hash(ctx: dict[str, Any]) -> str:
    """sha256 over canonical replay-relevant inputs (see REPRODUCIBILITY.md)."""
    return hash_obj(_inputs_projection(ctx))


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

class ReproStore:
    """SQLite-backed store for :class:`ReproRecord` rows."""

    def __init__(self, db: "sqlite3.Connection | str | Path | None" = None):
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        if isinstance(db, sqlite3.Connection):
            self.conn = db
        else:
            path = Path(db) if db is not None else default_db_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = dbutil.connect(str(path), timeout=10, wal=True)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self.conn.executescript(_SCHEMA)
            if self._owns_conn:
                dbutil.stamp_schema_version(self.conn, "v4.repro", 1)
            self.conn.commit()

    # -- helpers -------------------------------------------------------------

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> "ReproStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        ctx = loads(data.pop("context_json", None), {}) or {}
        data.update(ctx)
        return data

    # -- CRUD ------------------------------------------------------------------

    def create(self, record: "ReproRecord | dict[str, Any]") -> dict[str, Any]:
        """Persist a record; returns the stored dict (hashes finalized)."""
        if isinstance(record, dict) and not isinstance(record, ReproRecord):
            rec = ReproRecord.from_dict(record)
        else:
            rec = record  # type: ignore[assignment]
        if rec.kind not in RECORD_KINDS:
            rec.kind = "generic"
        if rec.status not in RECORD_STATUSES:
            rec.status = "completed" if rec.error is None else "failed"
        if not rec.correlation_id:
            rec.correlation_id = rec.record_id
        rec.finalize_hashes()  # normalizes sources/outputs + sets both hashes
        ctx = rec.to_context()
        context_json = dumps({k: ctx.get(k) for k in CONTEXT_KEYS})

        col_names = (
            "record_id", "kind", "label", "tenant_id", "owner_id",
            "workspace_id", "project_id", "correlation_id", "run_ref",
            "status", "error", "inputs_hash", "output_hash",
            "started_at", "finished_at", "duration_ms",
        )
        values = [getattr(rec, c) for c in col_names]
        with self._lock:
            self.conn.execute(
                f"""
                INSERT INTO v4_repro_records (
                    {", ".join(col_names)}, context_json, created_at, updated_at
                ) VALUES ({", ".join("?" for _ in col_names)}, ?, ?, ?)
                """,
                (*values, context_json, rec.created_at, rec.updated_at),
            )
            self.conn.commit()
        return self.get(rec.record_id)  # type: ignore[arg-type]

    def get(self, record_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM v4_repro_records WHERE record_id = ?", (record_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_dict(row)

    def list(
        self,
        *,
        kind: str | None = None,
        tenant_id: str | None = None,
        status: str | None = None,
        correlation_id: str | None = None,
        run_ref: str | None = None,
        inputs_hash: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Keyset-paginated list ordered by created_at DESC, record_id DESC."""
        from ..missions._common import decode_cursor, encode_cursor  # local, stable

        limit = max(1, min(int(limit or 25), 100))
        clauses: list[str] = []
        params: list[Any] = []
        for col, val in (
            ("kind", kind), ("tenant_id", tenant_id), ("status", status),
            ("correlation_id", correlation_id), ("run_ref", run_ref),
            ("inputs_hash", inputs_hash),
        ):
            if val is not None:
                clauses.append(f"{col} = ?")
                params.append(val)
        sql = "SELECT * FROM v4_repro_records"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        key = decode_cursor(cursor)
        if key is not None:
            created_at, rid = key
            sql += " AND (created_at < ? OR (created_at = ? AND record_id < ?))"
            params.extend([created_at, created_at, rid])
        sql += " ORDER BY created_at DESC, record_id DESC LIMIT ?"
        params.append(limit + 1)
        rows = self.conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [self._row_to_dict(r) for r in rows]
        next_cursor = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = encode_cursor(last["created_at"], last["record_id"])
        return {"items": items, "next_cursor": next_cursor, "limit": limit}

    def add_intervention(
        self,
        record_id: str,
        intervention: dict[str, Any],
        *,
        actor: str | None = None,
    ) -> dict[str, Any] | None:
        """Append a human intervention/edit/approval note to a record."""
        row = self.conn.execute(
            "SELECT context_json FROM v4_repro_records WHERE record_id = ?",
            (record_id,),
        ).fetchone()
        if row is None:
            return None
        ctx = loads(row["context_json"], {}) or {}
        entry = dict(intervention)
        entry.setdefault("at", utcnow())
        if actor:
            entry.setdefault("actor", actor)
        interventions = list(ctx.get("interventions") or [])
        interventions.append(entry)
        ctx["interventions"] = interventions
        with self._lock:
            self.conn.execute(
                "UPDATE v4_repro_records SET context_json = ?, updated_at = ? "
                "WHERE record_id = ?",
                (dumps(ctx), utcnow(), record_id),
            )
            self.conn.commit()
        return self.get(record_id)

    def find_by_run_ref(self, run_ref: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM v4_repro_records WHERE run_ref = ? "
            "ORDER BY created_at DESC", (run_ref,),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Service — thin API-ready facade (create/get/list/diff/intervene)
# ---------------------------------------------------------------------------

class ReproService:
    """API-facing facade over :class:`ReproStore` + :mod:`replay` analysis."""

    def __init__(self, db: "sqlite3.Connection | str | Path | None" = None):
        self.store = ReproStore(db)

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "ReproService":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- record lifecycle ------------------------------------------------------

    def create(self, record: "ReproRecord | dict[str, Any]") -> dict[str, Any]:
        return self.store.create(record)

    def get(self, record_id: str) -> dict[str, Any]:
        data = self.store.get(record_id)
        if data is None:
            raise KeyError(f"repro record {record_id!r} not found")
        return data

    def get_or_none(self, record_id: str) -> dict[str, Any] | None:
        return self.store.get(record_id)

    def list(self, **filters: Any) -> dict[str, Any]:
        return self.store.list(**filters)

    def add_intervention(
        self, record_id: str, intervention: dict[str, Any], *, actor: str | None = None
    ) -> dict[str, Any]:
        data = self.store.get(record_id)
        if data is None:
            raise KeyError(f"repro record {record_id!r} not found")
        out = self.store.add_intervention(record_id, intervention, actor=actor)
        assert out is not None
        return out

    # -- replay analysis ---------------------------------------------------------

    def diff(self, record_id_a: str, record_id_b: str) -> dict[str, Any]:
        """Section-by-section diff of two stored records (see replay.py)."""
        from .replay import compare_records

        a = self.store.get(record_id_a)
        b = self.store.get(record_id_b)
        if a is None:
            raise KeyError(f"repro record {record_id_a!r} not found")
        if b is None:
            raise KeyError(f"repro record {record_id_b!r} not found")
        return compare_records(a, b)

    def exact_replay(self, record_id: str, rerun: "ReproRecord | dict[str, Any]") -> dict[str, Any]:
        """Compare a stored record against a fresh run intended as exact replay."""
        from .replay import exact_replay_report

        base = self.store.get(record_id)
        if base is None:
            raise KeyError(f"repro record {record_id!r} not found")
        other = rerun if isinstance(rerun, dict) else rerun.to_dict()
        other = dict(other)
        other.setdefault("record_id", new_id("rep"))
        other.setdefault("created_at", utcnow())
        other.setdefault("updated_at", utcnow())
        return exact_replay_report(base, other)

    def repeat_updated(self, record_id: str, new_run: "ReproRecord | dict[str, Any]") -> dict[str, Any]:
        """Diff a stored record against a re-run made after source updates."""
        from .replay import repeat_updated_report

        base = self.store.get(record_id)
        if base is None:
            raise KeyError(f"repro record {record_id!r} not found")
        other = new_run if isinstance(new_run, dict) else new_run.to_dict()
        other = dict(other)
        other.setdefault("record_id", new_id("rep"))
        other.setdefault("created_at", utcnow())
        other.setdefault("updated_at", utcnow())
        return repeat_updated_report(base, other)

    def validation_checklist(self, record_id: str) -> dict[str, Any]:
        """Independent-validation checklist for a stored record."""
        from .replay import independent_validation_checklist

        base = self.store.get(record_id)
        if base is None:
            raise KeyError(f"repro record {record_id!r} not found")
        return {
            "record_id": record_id,
            "kind": independent_validation_checklist(base),
        }


def default_db_path_public() -> Path:
    return default_db_path()


__all__ = [
    "ReproRecord",
    "ReproStore",
    "ReproService",
    "RECORD_KINDS",
    "RECORD_STATUSES",
    "CONTEXT_KEYS",
    "CONTEXT_SECTIONS",
    "compute_inputs_hash",
    "default_db_path",
    "default_db_path_public",
    "canonical",
    "hash_obj",
    "loads",
    "dumps",
    "utcnow",
    "new_id",
    "json",
    "sqlite3",
]

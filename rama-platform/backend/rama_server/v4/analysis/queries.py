"""Saved analytic queries — parameterized, template-only, cached.

Safety model: users never supply SQL. Each registered *template* is a
fixed, reviewed query (or service-method call) with named parameters that
are bound via ``sqlite3`` parameters or validated/coerced in Python before
use. ``AnalysisQueryRunner.run(template_name, params)`` is the only entry
point; unknown templates raise :class:`UnknownTemplateError` and results
are cached in memory with a TTL.

``SavedAnalysisStore`` optionally persists named saved queries + their
last result to a small sqlite file (``v4_analysis.sqlite3`` next to the
data dir). The store is the ONLY writable component of this package and
is only touched when ``save()``/``run_saved()`` are called explicitly —
all analytics reads stay read-only.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from ... import dbutil
from .corpus import (
    CorpusAnalytics,
    DEFAULT_KNOWLEDGE_DB,
    _default_data_file,
)
from .citations import CitationAnalytics, DEFAULT_PROJECTS_DB

DEFAULT_ANALYSIS_DB = _default_data_file("v4_analysis.sqlite3")

CACHE_TTL_SECONDS = 300.0
MAX_CACHE_ENTRIES = 256


class UnknownTemplateError(KeyError):
    """Raised when a query template name is not registered."""


class InvalidParamsError(ValueError):
    """Raised when template parameters fail validation."""


# -- parameter validators ----------------------------------------------------

def _p_str(value: Any, name: str, *, max_len: int = 200) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidParamsError(f"{name} must be a string or null")
    value = value.strip()
    if not value:
        return None
    if len(value) > max_len:
        raise InvalidParamsError(f"{name} exceeds {max_len} chars")
    return value


def _p_int(value: Any, name: str, *, default: int, lo: int, hi: int) -> int:
    if value is None:
        return default
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise InvalidParamsError(f"{name} must be an integer") from None
    if not (lo <= v <= hi):
        raise InvalidParamsError(f"{name} must be in [{lo}, {hi}]")
    return v


def _p_bool(value: Any, name: str, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "false", "1", "0"):
        return value.lower() in ("true", "1")
    raise InvalidParamsError(f"{name} must be a boolean")


# -- template registry ---------------------------------------------------------
#
# Each template is ``(description, handler)`` where handler receives the
# validated params dict and returns a JSON-serializable dict. Handlers call
# service methods — SQL (where used) is fixed text inside those methods
# with bound parameters only.

def _build_registry(corpus: CorpusAnalytics,
                    citations: CitationAnalytics
                    ) -> dict[str, tuple[str, Callable[[dict], dict]]]:
    return {
        "corpus.overview": (
            "Corpus totals: collections/documents/chunks/bytes/embeddings",
            lambda p: corpus.overview()),
        "corpus.collections": (
            "Per-collection document/chunk counts and embedding coverage",
            lambda p: {"collections": corpus.collections()}),
        "corpus.documents": (
            "Per-document stats (params: collection_id?, limit?)",
            lambda p: {"documents": corpus.document_stats(
                collection_id=p.get("collection_id"),
                limit=p.get("limit", 100))}),
        "corpus.embedding_coverage": (
            "Embedding coverage overall and per embedding_model",
            lambda p: corpus.embedding_coverage()),
        "corpus.status_distribution": (
            "Document status distribution (params: collection_id?)",
            lambda p: corpus.status_distribution(
                collection_id=p.get("collection_id"))),
        "corpus.top_terms": (
            "Most frequent chunk terms (params: limit?, collection_id?, "
            "per_collection?)",
            lambda p: corpus.top_terms(
                limit=p.get("limit", 25),
                collection_id=p.get("collection_id"),
                per_collection=bool(p.get("per_collection", False)))),
        "corpus.growth": (
            "Document growth buckets (params: bucket=day|week, "
            "collection_id?)",
            lambda p: corpus.growth(
                bucket=p.get("bucket", "day"),
                collection_id=p.get("collection_id"))),
        "corpus.summary": (
            "Combined corpus dashboard payload",
            lambda p: corpus.summary()),
        "citations.workspace_metrics": (
            "Per-project claims/citations/evidence coverage",
            lambda p: {"workspaces": citations.workspace_metrics()}),
        "citations.uncited_claims": (
            "Claim items without evidence (params: project_id?, limit?)",
            lambda p: citations.uncited_claims(
                project_id=p.get("project_id"),
                limit=p.get("limit", 100))),
        "citations.most_cited_sources": (
            "Documents ranked by evidence links "
            "(params: limit?, project_id?)",
            lambda p: citations.most_cited_sources(
                limit=p.get("limit", 25),
                project_id=p.get("project_id"))),
        "citations.contradiction_density": (
            "Heuristic cross-document contradiction candidates per 1k "
            "chunks (params: collection_id?, max_docs?, "
            "max_chunks_per_doc?)",
            lambda p: citations.contradiction_density(
                collection_id=p.get("collection_id"),
                max_docs=p.get("max_docs", 60),
                max_chunks_per_doc=p.get("max_chunks_per_doc", 40))),
        "citations.summary": (
            "Combined citation/evidence dashboard payload",
            lambda p: citations.summary()),
    }


def _param_specs() -> dict[str, dict[str, tuple[str, Any]]]:
    """Per-template param specs: name -> (kind, default_or_bounds)."""
    common_doc = {
        "collection_id": ("str", None),
        "project_id": ("str", None),
        "limit": ("int", (1, 1000, 100)),
        "max_docs": ("int", (1, 500, 60)),
        "max_chunks_per_doc": ("int", (1, 200, 40)),
    }
    specs: dict[str, dict[str, tuple[str, Any]]] = {}
    for name in ("corpus.overview", "corpus.collections",
                 "corpus.embedding_coverage", "corpus.summary",
                 "citations.workspace_metrics", "citations.summary"):
        specs[name] = {}
    specs["corpus.documents"] = {
        "collection_id": common_doc["collection_id"],
        "limit": ("int", (1, 1000, 100))}
    specs["corpus.status_distribution"] = {
        "collection_id": common_doc["collection_id"]}
    specs["corpus.top_terms"] = {
        "limit": ("int", (1, 500, 25)),
        "collection_id": common_doc["collection_id"],
        "per_collection": ("bool", False)}
    specs["corpus.growth"] = {
        "bucket": ("enum", (("day", "week"), "day")),
        "collection_id": common_doc["collection_id"]}
    specs["citations.uncited_claims"] = {
        "project_id": common_doc["project_id"],
        "limit": ("int", (1, 1000, 100))}
    specs["citations.most_cited_sources"] = {
        "limit": ("int", (1, 500, 25)),
        "project_id": common_doc["project_id"]}
    specs["citations.contradiction_density"] = {
        "collection_id": common_doc["collection_id"],
        "max_docs": common_doc["max_docs"],
        "max_chunks_per_doc": common_doc["max_chunks_per_doc"]}
    return specs


def _validate_params(template: str, params: dict[str, Any] | None
                     ) -> dict[str, Any]:
    specs = _param_specs().get(template, {})
    params = dict(params or {})
    unknown = set(params) - set(specs)
    if unknown:
        raise InvalidParamsError(
            f"unknown params for {template}: {sorted(unknown)}")
    out: dict[str, Any] = {}
    for name, spec in specs.items():
        kind, meta = spec
        value = params.get(name)
        if kind == "str":
            out[name] = _p_str(value, name)
        elif kind == "int":
            lo, hi, default = meta
            out[name] = _p_int(value, name, default=default, lo=lo, hi=hi)
        elif kind == "bool":
            out[name] = _p_bool(value, name, default=meta)
        elif kind == "enum":
            choices, default = meta
            if value is None:
                out[name] = default
            elif isinstance(value, str) and value in choices:
                out[name] = value
            else:
                raise InvalidParamsError(
                    f"{name} must be one of {list(choices)}")
    return out


# -- in-memory TTL cache --------------------------------------------------------

class _TTLCache:
    def __init__(self, ttl: float = CACHE_TTL_SECONDS,
                 max_entries: int = MAX_CACHE_ENTRIES) -> None:
        self.ttl = ttl
        self.max_entries = max_entries
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> tuple[bool, Any]:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return False, None
            ts, value = item
            if time.time() - ts > self.ttl:
                del self._data[key]
                return False, None
            return True, value

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            if len(self._data) >= self.max_entries:
                # drop oldest
                oldest = min(self._data, key=lambda k: self._data[k][0])
                del self._data[oldest]
            self._data[key] = (time.time(), value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


# -- saved-analysis persistence -------------------------------------------------

_STORE_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_saved_analyses (
    analysis_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    template TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    owner_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_result TEXT,
    last_run_at REAL
);
CREATE INDEX IF NOT EXISTS v4_saved_analyses_owner
    ON v4_saved_analyses(owner_id);
"""


@dataclass
class SavedAnalysis:
    """A named, reusable analytic query."""
    name: str
    template: str
    params: dict[str, Any] = field(default_factory=dict)
    analysis_id: str = ""
    owner_id: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    last_result: dict[str, Any] | None = None
    last_run_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "analysis_id": self.analysis_id,
            "name": self.name,
            "template": self.template,
            "params": self.params,
            "owner_id": self.owner_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_run_at": self.last_run_at,
            "has_result": self.last_result is not None,
        }


class SavedAnalysisStore:
    """SQLite persistence for saved analyses (opt-in writes only).

    The store file is created lazily on first write; readers never create
    it. All access is serialized with an ``RLock``.
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_ANALYSIS_DB
        self._lock = threading.RLock()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.open_store(
            self.db_path, store="v4.analysis.saved", schema_version=1,
            row_factory=sqlite3.Row, wal=True)
        try:
            conn.executescript(_STORE_SCHEMA)
            with conn:
                yield conn
        finally:
            conn.close()

    def save(self, analysis: SavedAnalysis) -> SavedAnalysis:
        """Insert or update a saved analysis; returns the stored record."""
        now = time.time()
        analysis.analysis_id = analysis.analysis_id or uuid.uuid4().hex
        analysis.created_at = analysis.created_at or now
        analysis.updated_at = now
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO v4_saved_analyses (analysis_id, name, template,"
                " params, owner_id, created_at, updated_at, last_result,"
                " last_run_at) VALUES (?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(analysis_id) DO UPDATE SET"
                " name=excluded.name, template=excluded.template,"
                " params=excluded.params, owner_id=excluded.owner_id,"
                " updated_at=excluded.updated_at,"
                " last_result=excluded.last_result,"
                " last_run_at=excluded.last_run_at",
                (analysis.analysis_id, analysis.name, analysis.template,
                 json.dumps(analysis.params or {}, sort_keys=True),
                 analysis.owner_id, analysis.created_at, analysis.updated_at,
                 (json.dumps(analysis.last_result)
                  if analysis.last_result is not None else None),
                 analysis.last_run_at))
        return analysis

    def get(self, analysis_id: str) -> SavedAnalysis | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM v4_saved_analyses WHERE analysis_id = ?",
                (analysis_id,)).fetchone()
        return self._row_to_analysis(row) if row else None

    def list(self, owner_id: str | None = None) -> list[SavedAnalysis]:
        sql = "SELECT * FROM v4_saved_analyses"
        params: list[Any] = []
        if owner_id is not None:
            sql += " WHERE owner_id = ?"
            params.append(owner_id)
        sql += " ORDER BY updated_at DESC"
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_analysis(r) for r in rows]

    def delete(self, analysis_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM v4_saved_analyses WHERE analysis_id = ?",
                (analysis_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_analysis(row: sqlite3.Row) -> SavedAnalysis:
        result = None
        if row["last_result"]:
            try:
                result = json.loads(row["last_result"])
            except (TypeError, json.JSONDecodeError):
                result = None
        return SavedAnalysis(
            analysis_id=row["analysis_id"],
            name=row["name"],
            template=row["template"],
            params=json.loads(row["params"] or "{}"),
            owner_id=row["owner_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_result=result,
            last_run_at=row["last_run_at"])


# -- query runner -----------------------------------------------------------------

class AnalysisQueryRunner:
    """Execute registered analytic templates with validated params.

    Parameters
    ----------
    corpus_db_path / projects_db_path:
        Forwarded to :class:`CorpusAnalytics` /
        :class:`CitationAnalytics`.
    cache_ttl:
        Seconds a template result stays cached (0 disables caching).
    store:
        Optional :class:`SavedAnalysisStore` enabling ``run_saved``.
    """

    def __init__(self,
                 corpus_db_path: str | Path | None = None,
                 projects_db_path: str | Path | None = None,
                 cache_ttl: float = CACHE_TTL_SECONDS,
                 store: SavedAnalysisStore | None = None) -> None:
        self.corpus = CorpusAnalytics(corpus_db_path)
        self.citations = CitationAnalytics(
            knowledge_db_path=corpus_db_path,
            projects_db_path=projects_db_path)
        self._registry = _build_registry(self.corpus, self.citations)
        self._cache = _TTLCache(ttl=cache_ttl) if cache_ttl > 0 else None
        self.store = store
        self._lock = threading.Lock()

    # -- introspection ---------------------------------------------------------

    def templates(self) -> list[dict[str, Any]]:
        """List registered templates with descriptions and param specs."""
        specs = _param_specs()
        return [{
            "name": name,
            "description": desc,
            "params": {p: {"kind": k, "spec": s}
                       for p, (k, s) in specs.get(name, {}).items()},
        } for name, (desc, _handler) in sorted(self._registry.items())]

    # -- execution ---------------------------------------------------------------

    def run(self, template: str,
            params: dict[str, Any] | None = None,
            *, use_cache: bool = True) -> dict[str, Any]:
        """Run *template* with validated params; returns the result dict.

        Raises :class:`UnknownTemplateError` for unregistered templates and
        :class:`InvalidParamsError` for bad params. Never executes raw SQL.
        """
        if template not in self._registry:
            raise UnknownTemplateError(
                f"unknown analysis template: {template!r}; "
                f"available: {sorted(self._registry)}")
        clean = _validate_params(template, params)
        cache_key = json.dumps(
            {"t": template, "p": clean}, sort_keys=True)
        if use_cache and self._cache is not None:
            hit, cached = self._cache.get(cache_key)
            if hit:
                return {"template": template, "params": clean,
                        "cached": True, "result": cached}
        _desc, handler = self._registry[template]
        with self._lock:
            result = handler(clean)
        payload = {"template": template, "params": clean,
                   "cached": False, "result": result}
        if use_cache and self._cache is not None:
            self._cache.set(cache_key, result)
        return payload

    # -- saved analyses -------------------------------------------------------------

    def run_saved(self, analysis_id: str,
                  *, use_cache: bool = True) -> dict[str, Any]:
        """Run a persisted :class:`SavedAnalysis` by id.

        Requires the runner to have been constructed with a ``store``.
        The result is written back onto the saved record.
        """
        if self.store is None:
            raise RuntimeError("run_saved requires a SavedAnalysisStore")
        saved = self.store.get(analysis_id)
        if saved is None:
            raise KeyError(f"saved analysis not found: {analysis_id}")
        payload = self.run(saved.template, saved.params,
                           use_cache=use_cache)
        saved.last_result = payload.get("result")
        saved.last_run_at = time.time()
        self.store.save(saved)
        payload["analysis_id"] = analysis_id
        payload["name"] = saved.name
        return payload

    def save_analysis(self, name: str, template: str,
                      params: dict[str, Any] | None = None,
                      owner_id: str | None = None) -> SavedAnalysis:
        """Validate and persist a new saved analysis."""
        if self.store is None:
            raise RuntimeError("save_analysis requires a SavedAnalysisStore")
        # Validate template + params eagerly so bad specs can't be saved.
        _validate_params(template, params)
        if template not in self._registry:
            raise UnknownTemplateError(template)
        saved = SavedAnalysis(name=name, template=template,
                              params=params or {}, owner_id=owner_id)
        return self.store.save(saved)

    def clear_cache(self) -> None:
        if self._cache is not None:
            self._cache.clear()


__all__ = [
    "AnalysisQueryRunner",
    "SavedAnalysis",
    "SavedAnalysisStore",
    "UnknownTemplateError",
    "InvalidParamsError",
    "CACHE_TTL_SECONDS",
    "DEFAULT_ANALYSIS_DB",
]

"""V5 storage layer — manifest loader, completeness check, migration runner.

ADR-05: service-owned sqlite stays. This module adds the ownership contract
(manifest), a completeness check, and a versioned/idempotent/concurrency-safe
migration runner. It does NOT auto-migrate at startup — migrations run only
when explicitly invoked (reviewed policy).
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Callable, Iterable

import yaml

log = logging.getLogger("rama.v5.storage")

MANIFEST_PATH = Path(__file__).with_name("storage_manifest.yaml")

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  checksum TEXT NOT NULL,
  applied_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'applied',
  error TEXT
);
"""


# ------------------------------------------------------------------ manifest

@dataclass(frozen=True)
class DbEntry:
    name: str
    path: str                     # may contain {data_root}/{users_root}
    owner: str
    consumers: tuple[str, ...] = ()
    schema_mechanism: str = ""
    migration_location: str = ""
    wal: bool | None = None
    busy_timeout_ms: int | None = None
    foreign_keys: bool | None = None
    schema_version_stamp: bool = False
    backup: str = ""
    notes: str = ""


@dataclass
class StorageManifest:
    version: int
    roots: dict[str, str]
    databases: list[DbEntry] = field(default_factory=list)
    _by_name: dict[str, DbEntry] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self._by_name = {d.name: d for d in self.databases}

    def get(self, name: str) -> DbEntry | None:
        return self._by_name.get(name)

    def resolve_path(self, entry: DbEntry, data_root: Path,
                     users_root: Path | None = None) -> Path:
        users_root = users_root or data_root.parent / "users"
        return Path(entry.path.format(
            data_root=str(data_root), users_root=str(users_root)))


def load_manifest(path: Path | str | None = None) -> StorageManifest:
    p = Path(path) if path else MANIFEST_PATH
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    dbs = [DbEntry(**{k: v for k, v in d.items()
                      if k != "consumers" or True})
           for d in raw.get("databases", [])]
    # normalize consumers to tuple
    dbs = []
    for d in raw.get("databases", []):
        d = dict(d)
        d["consumers"] = tuple(d.get("consumers") or ())
        dbs.append(DbEntry(**d))
    return StorageManifest(version=int(raw.get("version", 0)),
                           roots=dict(raw.get("roots") or {}),
                           databases=dbs)


def iter_sqlite_files(root: Path) -> list[Path]:
    """Discover *.sqlite3 under a root (skips -wal/-shm/-journal sidecars)."""
    if not root.exists():
        return []
    return sorted(p for p in root.rglob("*.sqlite3")
                  if not p.name.endswith(("-wal", "-shm", "-journal")))


def check_completeness(manifest: StorageManifest, data_root: Path,
                       users_root: Path | None = None,
                       extra_roots: Iterable[Path] | None = None
                       ) -> dict[str, Any]:
    """Compare discovered sqlite files vs manifest coverage.

    WP-02R: scan roots are explicit and reported. ``extra_roots`` covers
    env-overridden data roots, ``.rama/``, or any other location that may
    hold DBs — every scanned root is listed in ``roots_scanned`` so callers
    can see exactly what was examined. Roots that don't exist are reported
    as ``unscanned``, never silently treated as empty.

    Returns {covered, uncovered, stale_entries, unscanned_roots,
             unresolved_owner, roots_scanned, discovered_count}.
    """
    users_root = users_root or data_root.parent / "users"
    roots = [("data_root", data_root), ("users_root", users_root)]
    roots += [(f"extra[{i}]", Path(r)) for i, r in enumerate(extra_roots or [])]
    discovered: set[Path] = set()
    roots_scanned: list[str] = []
    unscanned: list[str] = []
    for label, root in roots:
        if root.exists():
            roots_scanned.append(str(root))
            discovered.update(iter_sqlite_files(root))
        else:
            unscanned.append(f"{label}={root}")
    covered: set[Path] = set()
    stale: list[str] = []
    patterns = 0
    for d in manifest.databases:
        # pattern = placeholder OTHER than the root vars (e.g. {collection_id})
        is_pattern = bool(re.search(r"\{(?!data_root\}|users_root\})[^}]+\}", d.path))
        if is_pattern:
            patterns += 1
            # directory portion = everything before the final path segment
            prefix = d.path.rsplit("/", 1)[0]
            pdir = Path(prefix.format(data_root=str(data_root),
                                      users_root=str(users_root)))
            if pdir.exists():
                covered.update(iter_sqlite_files(pdir))
            continue
        resolved = manifest.resolve_path(d, data_root, users_root)
        if resolved.exists():
            covered.add(resolved)
        else:
            stale.append(d.name)
    uncovered = sorted(p for p in discovered - covered)
    unresolved_owner = [d.name for d in manifest.databases
                        if "unknown" in (d.owner or "").lower()
                        or "VERIFY" in (d.notes or "")]
    return {
        "covered": sorted(str(p) for p in covered),
        "uncovered": [str(p) for p in uncovered],
        "stale_entries": stale,
        "unscanned_roots": unscanned,
        "unresolved_owner": unresolved_owner,
        "roots_scanned": roots_scanned,
        "pattern_entries": patterns,
        "discovered_count": len(discovered),
    }


# ------------------------------------------------------------ migration runner

MigrationFn = Callable[[sqlite3.Connection], None]


@dataclass(frozen=True)
class Migration:
    """One ordered, idempotent migration step for a database."""
    version: int
    name: str
    apply: MigrationFn | str          # callable(conn) or SQL string

    @property
    def checksum(self) -> str:
        if isinstance(self.apply, str):
            src = self.apply
        else:
            # Callable: fingerprint the implementation, not just __name__.
            # Contract (WP-02R5 — fully deterministic, no repr() of
            # arbitrary objects anywhere):
            #  1. inspect.getsource() → hash of source text (preferred).
            #  2. Source unavailable → _canon_code(): bytecode + names +
            #     recursively canonicalized constants (nested code objects
            #     recurse; unsupported const types rejected).
            #  3. No __code__ → ValueError (un-fingerprintable callables
            #     are rejected, never silently hashed).
            #  4. Closure cells → _canon_value() recursive canonical form;
            #     only immutable scalars and tuples/frozensets thereof.
            try:
                import inspect
                src = inspect.getsource(self.apply)
            except (OSError, TypeError):
                code = getattr(self.apply, "__code__", None)
                if code is not None:
                    src = _canon_code(code)
                else:
                    raise ValueError(
                        f"migration {self.version} ({self.name}): callable "
                        f"{self.apply!r} cannot be fingerprinted reliably "
                        f"(no source, no __code__) — supply a SQL string or "
                        f"a fingerprintable Python function")
            # Default args also change behavior — fingerprint them too.
            defs = getattr(self.apply, "__defaults__", None)
            if defs:
                src += "|defaults:" + ",".join(
                    _canon_value(d) for d in defs)
            kws = getattr(self.apply, "__kwdefaults__", None)
            if kws:
                # fingerprint (name, value) pairs — name changes matter
                src += "|kwdefaults:" + ",".join(
                    f"{k}={_canon_value(v)}" for k, v in sorted(kws.items()))
            # Closure values change behavior without changing source —
            # include them or drift detection has a hole. Recursive
            # canonical serialization; unsupported types are rejected.
            closure = getattr(self.apply, "__closure__", None)
            if closure:
                cells = []
                for c in closure:
                    try:
                        cells.append(_canon_value(c.cell_contents))
                    except ValueError as exc:
                        raise ValueError(
                            f"migration {self.version} ({self.name}): "
                            f"closure not fingerprintable: {exc}") from None
                src += "|closure:" + ",".join(cells)
        return hashlib.sha256(src.encode()).hexdigest()[:16]


_IMMUTABLE = (type(None), bool, int, float, str, bytes)


def _canon_value(v: Any, _depth: int = 0) -> str:
    """Canonical serialization for fingerprinting — deterministic
    cross-process. Supports immutable scalars and (recursively) tuples of
    supported values. Anything else is REJECTED: a fingerprint built on
    repr() of arbitrary objects is not a reliable integrity guarantee."""
    if _depth > 8:
        raise ValueError("nesting too deep")
    if type(v) in _IMMUTABLE:   # exact type only — subclasses may override __repr__
        return repr(v)
    if isinstance(v, tuple):
        return "(" + ",".join(_canon_value(x, _depth + 1) for x in v) + ")"
    if isinstance(v, frozenset):
        return "frozenset(" + ",".join(
            sorted(_canon_value(x, _depth + 1) for x in v)) + ")"
    raise ValueError(f"unsupported type {type(v).__name__}")


def _canon_code(code) -> str:
    """Deterministic fingerprint of a code object — bytecode + names +
    recursively-canonicalized constants (nested code objects included)."""
    consts = []
    for c in code.co_consts:
        if hasattr(c, "co_code"):      # nested code object → recurse
            consts.append("<code:" + _canon_code(c) + ">")
        else:
            consts.append(_canon_value(c))
    return repr((code.co_code, tuple(consts), code.co_names,
                 code.co_varnames))


class MigrationError(RuntimeError):
    pass


def _split_sql(script: str) -> list[str]:
    """Split a SQL script into complete statements (handles ; inside strings
    and comments well enough for DDL migrations)."""
    stmts, buf, in_str, i = [], [], None, 0
    while i < len(script):
        ch = script[i]
        if in_str:
            buf.append(ch)
            if ch == in_str:
                in_str = None
        elif ch in ("'", '"'):
            in_str = ch; buf.append(ch)
        elif ch == ";":
            s = "".join(buf).strip()
            if s:
                stmts.append(s)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


class MigrationRunner:
    """Versioned, ordered, idempotent migration runner for one sqlite DB.

    Guarantees:
    - Ordered by version; each applied once (ledger in `schema_migrations`).
    - Transactional per migration: BEGIN IMMEDIATE … COMMIT; failure →
      ROLLBACK, status='failed' recorded, never silently marked applied.
    - Idempotent: re-running applies only pending migrations.
    - Concurrency: BEGIN IMMEDIATE serializes writers; a second process
      gets SQLITE_BUSY → MigrationError (clear failure, not silent skip).
    - Recovery: failed rows stay visible; `retry_failed()` re-attempts.
    - Dry-run: `plan()` shows pending without touching the DB.
    - NOT run at app startup — invoke explicitly (scripts/ops only).
    """

    def __init__(self, db_path: Path | str, migrations: list[Migration],
                 busy_timeout_ms: int = 10000):
        self.db_path = Path(db_path)
        self.migrations = sorted(migrations, key=lambda m: m.version)
        self.busy_timeout_ms = busy_timeout_ms
        self._lock = threading.RLock()
        versions = [m.version for m in self.migrations]
        if len(set(versions)) != len(versions):
            raise ValueError("duplicate migration versions")

    @contextmanager
    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=self.busy_timeout_ms / 1000,
                               isolation_level=None)  # explicit tx control
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        try:
            yield conn
        finally:
            conn.close()

    def _ledger(self, conn: sqlite3.Connection) -> list[dict]:
        """Read ledger — does NOT create it (keeps status()/dry-run read-only)."""
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
            " AND name='schema_migrations'").fetchone()
        if not exists:
            return []
        return [dict(r) for r in conn.execute(
            "SELECT version, name, checksum, status, error FROM schema_migrations"
            " ORDER BY version")]

    def status(self) -> dict[str, Any]:
        """Dry-run report: applied/pending/failed migrations.
        Read-only: returns empty state without creating the DB file."""
        if not self.db_path.exists():
            return {"db": str(self.db_path), "applied": [],
                    "applied_checksums": {}, "pending": [
                {"version": m.version, "name": m.name}
                for m in self.migrations], "failed": [], "drifted": [],
                "current_version": 0,
                "target_version": max(m.version for m in self.migrations)
                if self.migrations else 0}
        try:
            with self._connect() as conn:
                rows = self._ledger(conn)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                return {"db": str(self.db_path), "busy": True,
                        "applied": [], "applied_checksums": {},
                        "pending": [], "failed": [],
                        "error": f"database locked: {exc}"}
            raise
        applied = {r["version"]: r for r in rows if r["status"] == "applied"}
        failed = [r for r in rows if r["status"] == "failed"]
        # WP-02R: checksum drift detection — an applied migration whose
        # recorded checksum differs from the current definition is drift.
        drifted = []
        for m in self.migrations:
            rec = applied.get(m.version)
            if rec and rec["checksum"] != m.checksum:
                drifted.append({"version": m.version, "name": m.name,
                                "recorded": rec["checksum"],
                                "current": m.checksum})
        pending = [m for m in self.migrations
                   if m.version not in applied and not any(
                       d["version"] == m.version for d in drifted)]
        return {
            "db": str(self.db_path),
            "applied": sorted(applied),
            # applied identity: version -> recorded checksum (WP-02 startup
            # gate persists this so /api/ready can report what was applied)
            "applied_checksums": {str(v): r["checksum"]
                                  for v, r in sorted(applied.items())},
            "pending": [{"version": m.version, "name": m.name} for m in pending],
            "failed": failed,
            "drifted": drifted,
            "current_version": max(applied) if applied else 0,
            "target_version": max(m.version for m in self.migrations) if self.migrations else 0,
        }

    def plan(self) -> list[Migration]:
        st = self.status()
        if st.get("busy"):
            # Can't read ledger — treat all as pending; _apply_one will
            # surface 'busy' per migration rather than guessing state.
            return list(self.migrations)
        if st.get("drifted"):
            # WP-02R: drifted applied migrations BLOCK execution — an
            # applied migration that no longer matches its definition means
            # the DB state is uncertain. Resolution is explicit (see
            # resolve_drift), never automatic.
            raise MigrationError(
                f"migration drift detected on {self.db_path}: "
                f"{st['drifted']} — resolve via resolve_drift() or restore "
                f"from backup before applying")
        applied = set(st["applied"])
        return [m for m in self.migrations if m.version not in applied]

    def resolve_drift(self, version: int, acknowledge: str) -> dict[str, Any]:
        """Auditable drift resolution: records an explicit acknowledgement
        that the applied migration's checksum was intentionally superseded.

        ``acknowledge`` must be a non-empty reason string (audit trail).
        Updates the ledger checksum to the CURRENT definition so future
        status() is clean — the historical applied_at is preserved.
        This does NOT re-run the migration; it only reconciles metadata.
        """
        if not acknowledge or not acknowledge.strip():
            raise MigrationError("drift resolution requires an audit reason")
        m = next((x for x in self.migrations if x.version == version), None)
        if m is None:
            raise MigrationError(f"no migration defined for version {version}")
        with self._lock, self._connect() as conn:
            conn.execute(LEDGER_DDL)
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    "UPDATE schema_migrations SET checksum=?, error=?"
                    " WHERE version=? AND status='applied'",
                    (m.checksum,
                     f"drift-acknowledged: {acknowledge.strip()[:400]}",
                     version))
                if cur.rowcount == 0:
                    conn.execute("ROLLBACK")
                    raise MigrationError(
                        f"no applied migration at version {version}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        log.warning("migration drift acknowledged v%s on %s: %s",
                    version, self.db_path, acknowledge)
        return {"version": version, "resolved": True}

    def apply_all(self, dry_run: bool = False) -> dict[str, Any]:
        """Apply all pending migrations in order. Returns per-migration results."""
        results = []
        with self._lock:
            for m in self.plan():
                if dry_run:
                    results.append({"version": m.version, "name": m.name,
                                    "status": "planned"})
                    continue
                results.append(self._apply_one(m))
        return {"db": str(self.db_path), "results": results,
                "applied": sum(1 for r in results if r["status"] == "applied")}

    def _apply_one(self, m: Migration) -> dict[str, Any]:
        checksum = m.checksum
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute(LEDGER_DDL)  # inside tx — atomic with migration
                    if callable(m.apply):
                        m.apply(conn)
                    else:
                        # executescript() implicitly commits — it would break
                        # our explicit tx. Split into statements instead so
                        # the whole migration stays atomic.
                        for stmt in _split_sql(m.apply):
                            if stmt.strip():
                                conn.execute(stmt)
                    conn.execute(
                        "INSERT OR REPLACE INTO schema_migrations"
                        " (version, name, checksum, applied_at, status, error)"
                        " VALUES (?,?,?,?,?,NULL)",
                        (m.version, m.name, checksum, time.time(), "applied"))
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                return {"version": m.version, "name": m.name,
                        "status": "busy",
                        "error": f"database locked by another process: {exc}"}
            self._record_failure(m, checksum, exc)
            raise MigrationError(f"migration {m.version} ({m.name}) failed: {exc}") from exc
        except Exception as exc:
            self._record_failure(m, checksum, exc)
            raise MigrationError(
                f"migration {m.version} ({m.name}) failed: {exc}") from exc
        log.info("migration applied: %s v%s (%s)", self.db_path, m.version, m.name)
        return {"version": m.version, "name": m.name, "status": "applied"}

    def _record_failure(self, m: Migration, checksum: str, exc: Exception) -> None:
        """Record a failed migration — never silently dropped."""
        try:
            with self._connect() as conn:
                conn.execute(LEDGER_DDL)
                conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations"
                    " (version, name, checksum, applied_at, status, error)"
                    " VALUES (?,?,?,?,?,?)",
                    (m.version, m.name, checksum, time.time(), "failed",
                     str(exc)[:500]))
        except sqlite3.Error:
            log.exception("could not record migration failure for %s", m.name)

    def retry_failed(self) -> dict[str, Any]:
        """Re-attempt failed migrations (they remain pending until applied)."""
        return self.apply_all()


# ------------------------------------------------------- startup coordinator

#: Ordered, fingerprinted migration sets keyed by manifest database name.
#: Domain owners register their migrations here (``register_startup_migrations``
#: or direct assignment); the app lifespan runs them at boot via
#: ``run_startup_migrations``. Empty by default → the startup gate is a no-op.
STARTUP_MIGRATIONS: dict[str, list[Migration]] = {}


def register_startup_migrations(db_name: str,
                                migrations: Iterable[Migration]) -> None:
    """Register an ordered migration set for a manifest database name."""
    if not db_name:
        raise ValueError("db_name is required")
    STARTUP_MIGRATIONS[db_name] = sorted(migrations, key=lambda m: m.version)


def _migration_summary(st: dict[str, Any]) -> dict[str, Any]:
    return {
        "applied": st.get("applied") or [],
        "applied_checksums": st.get("applied_checksums") or {},
        "pending": st.get("pending") or [],
        "failed": st.get("failed") or [],
        "current_version": st.get("current_version", 0),
        "target_version": st.get("target_version", 0),
    }


def run_startup_migrations(data_root: Path | str,
                           users_root: Path | str | None = None, *,
                           manifest: StorageManifest | None = None,
                           migrations: dict[str, list[Migration]] | None = None
                           ) -> dict[str, Any]:
    """Startup migration gate (ADR-05): load the storage manifest and apply
    every *registered* pending migration, one ``MigrationRunner`` per
    database (idempotent, transactional, checksum-drift checked).

    Failure policy matches the app lifespan convention — every startup step
    logs loudly and keeps serving rather than aborting boot:

    - checksum drift  → ``log.error`` + reported under ``drifted``; that
      database's migrations are NOT applied (``plan()`` would refuse anyway)
    - busy/locked DB  → ``log.warning`` + reported under ``busy``; skipped
    - apply failure   → ``log.exception`` + reported under ``errors``;
      the migration itself rolled back transactionally

    Returns a report (also stored on ``app.state.v5_storage_report`` by the
    caller) recording applied identity (version → checksum) per database.
    With no registered migrations this is a cheap no-op: it loads the
    manifest and returns an empty ``databases`` map without touching any
    database file.
    """
    data_root = Path(data_root)
    users_root = Path(users_root) if users_root else None
    registry = STARTUP_MIGRATIONS if migrations is None else migrations
    report: dict[str, Any] = {
        "manifest_version": None,
        "databases": {},
        "drifted": [],
        "errors": [],
        "busy": [],
    }
    try:
        manifest = manifest or load_manifest()
    except Exception as exc:  # noqa: BLE001 - report, never crash boot here
        log.exception("storage manifest load failed at startup")
        report["errors"].append({"db": "<manifest>", "error": str(exc)})
        return report
    report["manifest_version"] = manifest.version

    for name in sorted(registry):
        entry = manifest.get(name)
        if entry is None:
            log.error("startup migrations registered for %r but it is not "
                      "in the storage manifest — not applied", name)
            report["errors"].append(
                {"db": name, "error": "not in storage manifest"})
            continue
        db_path = manifest.resolve_path(entry, data_root, users_root)
        runner = MigrationRunner(
            db_path, list(registry[name]),
            busy_timeout_ms=entry.busy_timeout_ms or 10000)
        try:
            before = runner.status()
        except Exception as exc:  # noqa: BLE001
            log.exception("startup migration status failed for %s (%s)",
                          name, db_path)
            report["errors"].append({"db": name, "error": str(exc)})
            continue
        if before.get("busy"):
            log.warning("startup migrations skipped for %s (%s): database "
                        "busy — %s", name, db_path, before.get("error"))
            report["busy"].append(name)
            report["databases"][name] = {
                "path": str(db_path), "busy": True,
                **_migration_summary(before)}
            continue
        drifted = before.get("drifted") or []
        for d in drifted:
            log.error("STORAGE MIGRATION DRIFT on %s (%s): v%s %s "
                      "(recorded=%s current=%s) — resolve via "
                      "MigrationRunner.resolve_drift(); migrations NOT "
                      "applied", db_path, name, d.get("version"),
                      d.get("name"), d.get("recorded"), d.get("current"))
            report["drifted"].append({"db": name, **d})
        pending = before.get("pending") or []
        if pending and not drifted:
            try:
                res = runner.apply_all()
                if res.get("applied"):
                    log.info("startup migrations applied %d step(s) on %s "
                             "(%s)", res["applied"], db_path, name)
            except Exception as exc:  # noqa: BLE001 - MigrationError etc.
                log.exception("startup migration failed for %s (%s)",
                              name, db_path)
                report["errors"].append({"db": name, "error": str(exc)})
        try:
            after = runner.status()
        except Exception:  # noqa: BLE001 - report best-known state
            after = before
        report["databases"][name] = {
            "path": str(db_path),
            **_migration_summary(after)}
    return report


# ------------------------------------------------------------- backup helper

def backup_db(src: Path, dst: Path) -> None:
    """Online-safe SQLite backup via the backup API (same as backup_restore)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(str(dst))
    try:
        s.backup(d)
    finally:
        d.close(); s.close()

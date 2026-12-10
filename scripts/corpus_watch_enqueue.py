#!/usr/bin/env python3
"""Corpus watch enqueuer — re-queue ``north/*_corpus`` files into the Sydney
job queue when the corpus directories come back.

Background: the ``north/`` corpora (``economics_master_corpus`` etc.)
disappeared; their ``sydney.ingest_document``/``sydney.parse_document`` jobs
failed correctly with ``source file missing``. When the directories return,
this script scans them and enqueues one durable ``sydney.parse_document``
(``target="knowledge"``) job per supported file — the same ingest path used
before (parse -> chunk -> embed -> index via ``rag.ingest.ingest_path``).

It writes DIRECTLY to the backend SQLite stores (no HTTP/auth needed); the
running backend's ``WorkerPool`` picks queued jobs up automatically:

  * jobs DB      : ``<data-root>/sydney_jobs.sqlite3``  (table ``sydney_jobs``)
  * knowledge DB : ``<data-root>/knowledge.sqlite3``    (tables ``documents``/``chunks``)

Mirroring ``jobs_runtime._enqueue_parse`` / ``_upsert_connector_document``:
each enqueue first upserts a ``documents`` row (``status='processing'``,
content sha256, byte size) so ``ingest_path``'s ``add_chunks``/``fail_document``
UPDATEs have a row to land on, then inserts the job row with
``JobStore.enqueue`` semantics (``status='queued'``, ``attempts=0``,
``idempotency_key`` UNIQUE).

Idempotency: ``document_id`` is a stable hash of the repo-relative path and
the idempotency key embeds ``mtime_ns:size``, so:
  * unchanged file + existing queued/running/succeeded job  -> skipped
  * unchanged file + failed/cancelled job                   -> skipped unless ``--retry-failed``
  * changed file (new mtime/size)                           -> new key -> re-enqueued, documents row replaced
  * documents row already ``ready`` with matching sha256    -> skipped (already indexed)

Usage:
    /opt/anaconda3/bin/python3 scripts/corpus_watch_enqueue.py \
        --collection 91133d3d0b684e9c91888156f408731c --dry-run

Defaults: scan dirs = ``north/*_corpus`` + ``north/*master*`` under the repo
root; data root = ``<repo>/data``; user = the target collection's ``owner_id``
(fallback ``usr_00def6abb65c4a91a1df681def112fc1`` or ``--user``/env
``CORPUS_WATCH_USER``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "rama-platform" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:  # canonical extension list lives with the parsers
    from rama_server.rag.parsers import SUPPORTED_EXTENSIONS  # noqa: E402
except Exception:  # pragma: no cover - fallback if backend not importable
    SUPPORTED_EXTENSIONS = [
        ".txt", ".md", ".markdown", ".rst", ".html", ".htm", ".csv", ".tsv",
        ".json", ".jsonl", ".ndjson", ".rtf", ".pdf", ".docx", ".epub", ".xlsx",
    ]

SUPPORTED = {e.lower() for e in SUPPORTED_EXTENSIONS}
JOB_KIND = "sydney.parse_document"
DEFAULT_USER = "usr_00def6abb65c4a91a1df681def112fc1"

# Same DDL as platform_hardening/sydney_jobs.py (CREATE IF NOT EXISTS).
_JOBS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sydney_jobs (
    job_id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    priority INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    lease_until REAL,
    heartbeat_at REAL,
    result TEXT,
    error TEXT,
    stage TEXT,
    progress REAL,
    cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sydney_jobs_status ON sydney_jobs(status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_sydney_jobs_lease ON sydney_jobs(lease_until);
"""

_ACTIVE_JOB_STATUSES = {"queued", "running", "succeeded"}
_TERMINAL_RETRYABLE = {"failed", "cancelled"}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _stable_relpath(path: Path) -> str:
    """Repo-relative posix path when possible, else absolute — stable across runs."""
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _document_id(doc_prefix: str, relpath: str) -> str:
    return f"{doc_prefix}_{hashlib.sha256(relpath.encode('utf-8')).hexdigest()[:12]}"


def _iter_supported_files(roots: list[Path]):
    """Yield (path, relpath) for supported files under each root dir."""
    for root in roots:
        root = root.resolve()
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            p = p.resolve()
            if not p.is_file():
                continue
            rel_parts = p.relative_to(root).parts
            if any(part.startswith(".") for part in rel_parts):
                continue
            if p.suffix.lower() in SUPPORTED:
                yield p, _stable_relpath(p)


def _default_scan_dirs() -> list[Path]:
    north = REPO_ROOT / "north"
    dirs: list[Path] = []
    if north.is_dir():
        for p in sorted(north.iterdir()):
            if p.is_dir() and (p.name.endswith("_corpus") or "master" in p.name.lower()):
                dirs.append(p)
    return dirs


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _collection_owner(knowledge_db: Path, collection_id: str) -> str | None:
    if not knowledge_db.is_file():
        return None
    try:
        with _connect(knowledge_db) as c:
            row = c.execute(
                "SELECT owner_id FROM collections WHERE collection_id=?",
                (collection_id,)).fetchone()
        return row["owner_id"] if row else None
    except sqlite3.Error:
        return None


def _existing_job(jobs_conn: sqlite3.Connection, idem_key: str) -> sqlite3.Row | None:
    return jobs_conn.execute(
        "SELECT job_id, status, kind FROM sydney_jobs WHERE idempotency_key=?",
        (idem_key,)).fetchone()


def _upsert_document(knowledge_conn: sqlite3.Connection, *, document_id: str,
                     collection_id: str, name: str, path: Path, user_id: str) -> None:
    """Mirror KnowledgeIndex delete+create for a stable document_id (connector-sync style)."""
    digest = _sha256_file(path)
    size = int(path.stat().st_size)
    kind = path.suffix.lstrip(".").lower() or "file"
    with knowledge_conn:
        knowledge_conn.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
        knowledge_conn.execute("DELETE FROM documents WHERE document_id=?", (document_id,))
        knowledge_conn.execute(
            "INSERT INTO documents(document_id,collection_id,name,kind,sha256,bytes,"
            "status,created_at,created_by) VALUES (?,?,?,?,?,?,?,?,?)",
            (document_id, collection_id, name[:255], kind, digest, size,
             "processing", time.time(), user_id or None))


def _enqueue_job(jobs_conn: sqlite3.Connection, *, document_id: str,
                 collection_id: str, path: Path, filename: str,
                 relpath: str, user_id: str, idem_key: str,
                 max_attempts: int, priority: int) -> str:
    """JobStore.enqueue-equivalent INSERT; returns 'inserted' or 'existing:<status>'."""
    now = time.time()
    payload = {
        "target": "knowledge",
        "collection_id": collection_id,
        "document_id": document_id,
        "file_path": str(path),
        "filename": filename,
        "user_id": user_id,
        "delete_after": False,
        "source_relpath": relpath,
    }
    try:
        with jobs_conn:
            jobs_conn.execute(
                "INSERT INTO sydney_jobs(job_id,idempotency_key,kind,payload,status,"
                "attempts,max_attempts,priority,created_at,updated_at) "
                "VALUES (?,?,?,?,'queued',0,?,?,?,?)",
                (str(uuid.uuid4()), idem_key, JOB_KIND,
                 json.dumps(payload, ensure_ascii=False),
                 max_attempts, priority, now, now))
        return "inserted"
    except sqlite3.IntegrityError:
        row = _existing_job(jobs_conn, idem_key)
        return f"existing:{row['status'] if row else 'unknown'}"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Enqueue north/*_corpus files as sydney.parse_document "
                    "(target=knowledge) jobs in the backend job store.")
    ap.add_argument("dirs", nargs="*", type=Path,
                    help="Corpus dirs to scan (default: north/*_corpus + north/*master*)")
    ap.add_argument("--collection", required=True,
                    help="Knowledge collection_id to ingest into")
    ap.add_argument("--user", default=os.environ.get("CORPUS_WATCH_USER") or None,
                    help="user_id stamped on documents/jobs (default: collection owner)")
    ap.add_argument("--data-root", type=Path, default=REPO_ROOT / "data",
                    help="Backend data root (default: <repo>/data)")
    ap.add_argument("--jobs-db", type=Path, default=None,
                    help="Override sydney jobs sqlite path")
    ap.add_argument("--knowledge-db", type=Path, default=None,
                    help="Override knowledge sqlite path")
    ap.add_argument("--doc-prefix", default="cw",
                    help="document_id prefix (default: cw -> cw_<sha256[:12]>)")
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--priority", type=int, default=0)
    ap.add_argument("--retry-failed", action="store_true",
                    help="Re-enqueue files whose latest job for this fingerprint failed/cancelled")
    ap.add_argument("--dry-run", action="store_true",
                    help="Report what would be enqueued; write nothing")
    args = ap.parse_args()

    jobs_db = args.jobs_db or (args.data_root / "sydney_jobs.sqlite3")
    knowledge_db = args.knowledge_db or (args.data_root / "knowledge.sqlite3")

    scan_dirs = args.dirs or _default_scan_dirs()
    missing = [d for d in scan_dirs if not d.is_dir()]
    roots = [d for d in scan_dirs if d.is_dir()]

    user_id = args.user or os.environ.get("CORPUS_WATCH_USER") \
        or _collection_owner(knowledge_db, args.collection) or DEFAULT_USER

    # Validate collection exists when we can check.
    collection_ok = None
    if knowledge_db.is_file():
        try:
            with _connect(knowledge_db) as c:
                collection_ok = c.execute(
                    "SELECT 1 FROM collections WHERE collection_id=?",
                    (args.collection,)).fetchone() is not None
        except sqlite3.Error as exc:
            print(f"warning: cannot read {knowledge_db}: {exc}", file=sys.stderr)

    files = list(_iter_supported_files(roots))

    if args.dry_run:
        print(f"scan dirs : {len(roots)} present, {len(missing)} missing")
        for d in missing:
            print(f"  MISSING  {d}")
        print(f"collection: {args.collection} (exists={collection_ok})")
        print(f"knowledge : {knowledge_db}")
        print(f"jobs db   : {jobs_db}")
        print(f"files     : {len(files)} supported")
        if jobs_db.is_file():
            try:
                jc = _connect(jobs_db)
                existing = sum(
                    1 for _ in jc.execute(
                        "SELECT 1 FROM sydney_jobs WHERE kind=? AND status IN "
                        "('queued','running','succeeded')", (JOB_KIND,)))
                jc.close()
                print(f"active {JOB_KIND} jobs already in queue: {existing}")
            except sqlite3.Error:
                pass
        for p, rel in files[:50]:
            print(f"  WOULD-ENQUEUE {rel}")
        if len(files) > 50:
            print(f"  ... and {len(files) - 50} more")
        return 0

    # ---- real run ---------------------------------------------------------
    if not roots:
        print("no corpus directories found — nothing to enqueue.")
        return 0
    if collection_ok is False:
        print(f"error: collection {args.collection} not found in {knowledge_db}",
              file=sys.stderr)
        return 2

    jobs_conn = _connect(jobs_db)
    jobs_conn.executescript(_JOBS_SCHEMA)
    jobs_conn.commit()
    knowledge_conn = _connect(knowledge_db) if knowledge_db.is_file() else None

    inserted = skipped_active = skipped_failed = skipped_ready = errors = 0
    for path, rel in files:
        document_id = _document_id(args.doc_prefix, rel)
        st = path.stat()
        idem_key = (f"{JOB_KIND}:{document_id}:{st.st_mtime_ns}:{st.st_size}")
        try:
            existing = _existing_job(jobs_conn, idem_key)
            if existing is not None:
                status = existing["status"]
                if status in _ACTIVE_JOB_STATUSES:
                    skipped_active += 1
                    continue
                if status in _TERMINAL_RETRYABLE:
                    if not args.retry_failed:
                        skipped_failed += 1
                        continue
                    with jobs_conn:
                        jobs_conn.execute(
                            "DELETE FROM sydney_jobs WHERE job_id=?",
                            (existing["job_id"],))
            # already indexed with identical content? (documents row ready + same sha)
            if knowledge_conn is not None:
                row = knowledge_conn.execute(
                    "SELECT status, sha256 FROM documents WHERE document_id=?",
                    (document_id,)).fetchone()
                if row is not None and row["status"] == "ready" \
                        and row["sha256"] == _sha256_file(path):
                    skipped_ready += 1
                    continue
            if knowledge_conn is not None:
                _upsert_document(knowledge_conn, document_id=document_id,
                                 collection_id=args.collection, name=path.name,
                                 path=path, user_id=user_id)
            result = _enqueue_job(
                jobs_conn, document_id=document_id,
                collection_id=args.collection, path=path, filename=path.name,
                relpath=rel, user_id=user_id, idem_key=idem_key,
                max_attempts=args.max_attempts, priority=args.priority)
            if result == "inserted":
                inserted += 1
            else:
                skipped_active += 1
        except sqlite3.Error as exc:
            errors += 1
            print(f"  ERROR {rel}: {exc}", file=sys.stderr)

    jobs_conn.close()
    if knowledge_conn is not None:
        knowledge_conn.close()

    print(f"scanned {len(files)} supported files under {len(roots)} dir(s)")
    print(f"enqueued : {inserted}")
    print(f"skipped  : {skipped_active} already queued/running/succeeded, "
          f"{skipped_failed} failed/cancelled (use --retry-failed), "
          f"{skipped_ready} already indexed")
    print(f"errors   : {errors}")
    print(f"jobs db  : {jobs_db}  (backend workers pick these up automatically)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

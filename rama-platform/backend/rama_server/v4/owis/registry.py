"""WebSourceRegistry — persistence for OWIS canonical web sources and
citation/claim links.

Backed by SQLite tables ``v4_web_sources`` and ``v4_web_claim_links``
(additive ``CREATE TABLE IF NOT EXISTS``; schema is owned here so the package
is self-contained). Rows map 1:1 onto the pydantic contracts in
``contracts.py`` (CANONICAL_WEB_SOURCE_SCHEMA.json /
CITATION_AND_CLAIM_LINK_SCHEMA.json).

Dedup rule: ``(workspace_id, canonical_url, content_hash)`` — two captures of
the same URL with the same content hash resolve to the same source row;
different content hashes are kept as distinct captures.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from ... import dbutil
from .contracts import (
    CitationClaimLink,
    ClaimSupportType,
    ClaimValidationStatus,
    FetchStatus,
    RamaWebSource,
    SourceLifecycle,
    SourceType,
    utcnow,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_web_sources (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    original_url TEXT,
    title TEXT,
    publisher TEXT,
    author TEXT,
    source_type TEXT NOT NULL DEFAULT 'other',
    language TEXT,
    published_at TEXT,
    updated_at TEXT,
    captured_at TEXT,
    retrieved_at TEXT NOT NULL,
    content_hash TEXT,
    fetch_status TEXT NOT NULL DEFAULT 'metadata_only',
    rights_metadata TEXT,
    lineage_group_id TEXT,
    provenance TEXT NOT NULL DEFAULT '{}',
    lifecycle TEXT NOT NULL DEFAULT 'active',
    dedup_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    UNIQUE (workspace_id, dedup_key)
);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_workspace
    ON v4_web_sources(workspace_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_canonical
    ON v4_web_sources(canonical_url);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_lifecycle
    ON v4_web_sources(lifecycle);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_retrieved
    ON v4_web_sources(retrieved_at);

CREATE TABLE IF NOT EXISTS v4_web_claim_links (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL,
    source_id TEXT NOT NULL REFERENCES v4_web_sources(id),
    span_start INTEGER,
    span_end INTEGER,
    quoted_text_hash TEXT,
    support_type TEXT NOT NULL DEFAULT 'contextual',
    validation_status TEXT NOT NULL DEFAULT 'unvalidated',
    validator_version TEXT,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_v4_web_claim_links_dedup
    ON v4_web_claim_links(claim_id, source_id,
                          COALESCE(span_start, -1), COALESCE(span_end, -1));
CREATE INDEX IF NOT EXISTS idx_v4_web_claim_links_claim
    ON v4_web_claim_links(claim_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_claim_links_source
    ON v4_web_claim_links(source_id);
"""

# Allowed lifecycle transitions. ``deleted`` is terminal.
_LIFECYCLE_TRANSITIONS: dict[SourceLifecycle, set[SourceLifecycle]] = {
    SourceLifecycle.ACTIVE: {
        SourceLifecycle.ARCHIVED,
        SourceLifecycle.PENDING_DELETION,
    },
    SourceLifecycle.ARCHIVED: {
        SourceLifecycle.ACTIVE,
        SourceLifecycle.PENDING_DELETION,
    },
    SourceLifecycle.PENDING_DELETION: {
        SourceLifecycle.DELETED,
        SourceLifecycle.ACTIVE,  # restore before purge completes
    },
    SourceLifecycle.DELETED: set(),
}


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _dedup_key(canonical_url: str, content_hash: str | None) -> str:
    return f"{canonical_url}#{content_hash or ''}"


class WebSourceRegistry:
    """CRUD + lifecycle service over ``v4_web_sources`` / ``v4_web_claim_links``.

    Parameters
    ----------
    conn:
        An open ``sqlite3.Connection``, a ``Path``/``str`` database path, or any
        object exposing a ``connect()`` context manager yielding a connection
        (e.g. ``PlatformDB``).
    """

    def __init__(self, conn: sqlite3.Connection | str | Path | Any) -> None:
        self._conn = conn
        self._owns_connection = False
        self._db_path: Path | None = None
        with self._connect() as c:
            c.executescript(_SCHEMA)
            dbutil.stamp_schema_version(c, "owis.registry", 1)
            c.commit()

    # -- connection handling -------------------------------------------------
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
        # duck-typed: object with .connect() context manager (PlatformDB)
        with conn.connect() as c:
            yield c

    def close(self) -> None:
        """No-op for borrowed connections; path-based connections are per-call."""

    # -- row <-> model --------------------------------------------------------
    @staticmethod
    def _source_to_row(source: RamaWebSource) -> dict[str, Any]:
        now = _iso(utcnow())
        return {
            "id": source.id,
            "workspace_id": source.workspace_id,
            "canonical_url": source.canonical_url,
            "original_url": source.original_url,
            "title": source.title,
            "publisher": source.publisher,
            "author": source.author,
            "source_type": source.source_type.value,
            "language": source.language,
            "published_at": _iso(source.published_at),
            "updated_at": _iso(source.updated_at),
            "captured_at": _iso(source.captured_at),
            "retrieved_at": _iso(source.retrieved_at) or now,
            "content_hash": source.content_hash,
            "fetch_status": source.fetch_status.value,
            "rights_metadata": (
                json.dumps(source.rights_metadata)
                if source.rights_metadata is not None else None
            ),
            "lineage_group_id": source.lineage_group_id,
            "provenance": json.dumps(source.provenance or {}),
            "lifecycle": source.lifecycle.value,
            "dedup_key": _dedup_key(source.canonical_url, source.content_hash),
            "created_at": now,
            "modified_at": now,
        }

    @staticmethod
    def _row_to_source(row: sqlite3.Row | dict) -> RamaWebSource:
        get = row.get if isinstance(row, dict) else (lambda k, d=None: row[k] if k in row.keys() else d)
        rights = get("rights_metadata")
        provenance = get("provenance")
        return RamaWebSource(
            id=get("id"),
            workspace_id=get("workspace_id"),
            canonical_url=get("canonical_url"),
            original_url=get("original_url"),
            title=get("title"),
            publisher=get("publisher"),
            author=get("author"),
            source_type=SourceType(get("source_type") or "other"),
            language=get("language"),
            published_at=_parse_iso(get("published_at")),
            updated_at=_parse_iso(get("updated_at")),
            captured_at=_parse_iso(get("captured_at")),
            retrieved_at=_parse_iso(get("retrieved_at")) or utcnow(),
            content_hash=get("content_hash"),
            fetch_status=FetchStatus(get("fetch_status") or "metadata_only"),
            rights_metadata=json.loads(rights) if rights else None,
            lineage_group_id=get("lineage_group_id"),
            provenance=json.loads(provenance) if provenance else {},
            lifecycle=SourceLifecycle(get("lifecycle") or "active"),
        )

    # -- writes ---------------------------------------------------------------
    def register(self, source: RamaWebSource) -> tuple[RamaWebSource, bool]:
        """Insert a source; dedup on (workspace_id, canonical_url, content_hash).

        Returns ``(source, created)``. On a dedup hit the existing row is
        refreshed (metadata/timestamps) and returned with ``created=False``.
        """
        row = self._source_to_row(source)
        with self._connect() as c:
            existing = c.execute(
                "SELECT id FROM v4_web_sources WHERE workspace_id=? AND dedup_key=?",
                (row["workspace_id"], row["dedup_key"]),
            ).fetchone()
            if existing:
                source_id = existing["id"] if not isinstance(existing, dict) else existing["id"]
                c.execute(
                    """UPDATE v4_web_sources SET
                        original_url=?, title=?, publisher=?, author=?,
                        source_type=?, language=?, published_at=?, updated_at=?,
                        captured_at=?, retrieved_at=?, content_hash=?,
                        fetch_status=?, rights_metadata=?, lineage_group_id=?,
                        provenance=?, modified_at=?
                       WHERE id=?""",
                    (
                        row["original_url"], row["title"], row["publisher"],
                        row["author"], row["source_type"], row["language"],
                        row["published_at"], row["updated_at"], row["captured_at"],
                        row["retrieved_at"], row["content_hash"], row["fetch_status"],
                        row["rights_metadata"], row["lineage_group_id"],
                        row["provenance"], row["modified_at"], source_id,
                    ),
                )
                found = self.get(source_id)
                return (found or source, False)
            c.execute(
                """INSERT INTO v4_web_sources(
                    id, workspace_id, canonical_url, original_url, title,
                    publisher, author, source_type, language, published_at,
                    updated_at, captured_at, retrieved_at, content_hash,
                    fetch_status, rights_metadata, lineage_group_id,
                    provenance, lifecycle, dedup_key, created_at, modified_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                tuple(row[k] for k in (
                    "id", "workspace_id", "canonical_url", "original_url",
                    "title", "publisher", "author", "source_type", "language",
                    "published_at", "updated_at", "captured_at", "retrieved_at",
                    "content_hash", "fetch_status", "rights_metadata",
                    "lineage_group_id", "provenance", "lifecycle", "dedup_key",
                    "created_at", "modified_at",
                )),
            )
        return source, True

    def update(self, source: RamaWebSource) -> RamaWebSource:
        """Full-field update of an existing source row."""
        row = self._source_to_row(source)
        with self._connect() as c:
            cur = c.execute(
                """UPDATE v4_web_sources SET
                    workspace_id=?, canonical_url=?, original_url=?, title=?,
                    publisher=?, author=?, source_type=?, language=?,
                    published_at=?, updated_at=?, captured_at=?, retrieved_at=?,
                    content_hash=?, fetch_status=?, rights_metadata=?,
                    lineage_group_id=?, provenance=?, lifecycle=?, dedup_key=?,
                    modified_at=?
                   WHERE id=?""",
                (
                    row["workspace_id"], row["canonical_url"], row["original_url"],
                    row["title"], row["publisher"], row["author"],
                    row["source_type"], row["language"], row["published_at"],
                    row["updated_at"], row["captured_at"], row["retrieved_at"],
                    row["content_hash"], row["fetch_status"], row["rights_metadata"],
                    row["lineage_group_id"], row["provenance"], row["lifecycle"],
                    row["dedup_key"], row["modified_at"], source.id,
                ),
            )
            if cur.rowcount == 0:
                raise KeyError(f"web source not found: {source.id}")
        found = self.get(source.id)
        assert found is not None
        return found

    def transition(self, source_id: str,
                   lifecycle: SourceLifecycle | str) -> RamaWebSource:
        """Move a source through its lifecycle state machine."""
        target = SourceLifecycle(lifecycle)
        source = self.get(source_id)
        if source is None:
            raise KeyError(f"web source not found: {source_id}")
        allowed = _LIFECYCLE_TRANSITIONS[source.lifecycle]
        if target not in allowed:
            raise ValueError(
                f"invalid lifecycle transition {source.lifecycle.value} -> "
                f"{target.value}"
            )
        with self._connect() as c:
            c.execute(
                "UPDATE v4_web_sources SET lifecycle=?, modified_at=? WHERE id=?",
                (target.value, _iso(utcnow()), source_id),
            )
        found = self.get(source_id)
        assert found is not None
        return found

    # -- reads -----------------------------------------------------------------
    def get(self, source_id: str) -> RamaWebSource | None:
        with self._connect() as c:
            row = c.execute(
                "SELECT * FROM v4_web_sources WHERE id=?", (source_id,)
            ).fetchone()
        return self._row_to_source(row) if row else None

    def find_by_canonical_url(self, workspace_id: str,
                              canonical_url: str,
                              content_hash: str | None = None
                              ) -> RamaWebSource | None:
        key = _dedup_key(canonical_url, content_hash)
        with self._connect() as c:
            row = c.execute(
                "SELECT * FROM v4_web_sources WHERE workspace_id=? AND dedup_key=?",
                (workspace_id, key),
            ).fetchone()
        return self._row_to_source(row) if row else None

    def list(
        self,
        workspace_id: str | None = None,
        *,
        lifecycle: SourceLifecycle | str | None = None,
        source_type: SourceType | str | None = None,
        fetch_status: FetchStatus | str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[RamaWebSource]:
        clauses: list[str] = []
        params: list[Any] = []
        if workspace_id is not None:
            clauses.append("workspace_id=?")
            params.append(workspace_id)
        if lifecycle is not None:
            clauses.append("lifecycle=?")
            params.append(SourceLifecycle(lifecycle).value)
        if source_type is not None:
            clauses.append("source_type=?")
            params.append(SourceType(source_type).value)
        if fetch_status is not None:
            clauses.append("fetch_status=?")
            params.append(FetchStatus(fetch_status).value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([int(limit), int(offset)])
        with self._connect() as c:
            rows = c.execute(
                f"SELECT * FROM v4_web_sources {where} "
                "ORDER BY retrieved_at DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [self._row_to_source(r) for r in rows]

    # -- claim links -------------------------------------------------------------
    def link_claim(self, link: CitationClaimLink) -> tuple[CitationClaimLink, bool]:
        """Attach a claim->source support link; dedup on claim+source+span."""
        with self._connect() as c:
            existing = c.execute(
                """SELECT id FROM v4_web_claim_links
                   WHERE claim_id=? AND source_id=?
                     AND COALESCE(span_start,-1)=COALESCE(?, -1)
                     AND COALESCE(span_end,-1)=COALESCE(?, -1)""",
                (link.claim_id, link.source_id, link.span_start, link.span_end),
            ).fetchone()
            if existing:
                found = self.get_claim_link(
                    existing["id"] if not isinstance(existing, dict) else existing["id"]
                )
                return (found or link, False)
            c.execute(
                """INSERT INTO v4_web_claim_links(
                    id, claim_id, source_id, span_start, span_end,
                    quoted_text_hash, support_type, validation_status,
                    validator_version, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    link.id, link.claim_id, link.source_id, link.span_start,
                    link.span_end, link.quoted_text_hash,
                    link.support_type.value, link.validation_status.value,
                    link.validator_version, _iso(link.created_at) or _iso(utcnow()),
                ),
            )
        return link, True

    def get_claim_link(self, link_id: str) -> CitationClaimLink | None:
        with self._connect() as c:
            row = c.execute(
                "SELECT * FROM v4_web_claim_links WHERE id=?", (link_id,)
            ).fetchone()
        return self._row_to_claim_link(row) if row else None

    def list_claim_links(
        self,
        *,
        claim_id: str | None = None,
        source_id: str | None = None,
        validation_status: ClaimValidationStatus | str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[CitationClaimLink]:
        clauses: list[str] = []
        params: list[Any] = []
        if claim_id is not None:
            clauses.append("claim_id=?")
            params.append(claim_id)
        if source_id is not None:
            clauses.append("source_id=?")
            params.append(source_id)
        if validation_status is not None:
            clauses.append("validation_status=?")
            params.append(ClaimValidationStatus(validation_status).value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([int(limit), int(offset)])
        with self._connect() as c:
            rows = c.execute(
                f"SELECT * FROM v4_web_claim_links {where} "
                "ORDER BY created_at DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [self._row_to_claim_link(r) for r in rows]

    @staticmethod
    def _row_to_claim_link(row: sqlite3.Row | dict) -> CitationClaimLink:
        get = row.get if isinstance(row, dict) else (lambda k, d=None: row[k] if k in row.keys() else d)
        return CitationClaimLink(
            id=get("id"),
            claim_id=get("claim_id"),
            source_id=get("source_id"),
            span_start=get("span_start"),
            span_end=get("span_end"),
            quoted_text_hash=get("quoted_text_hash"),
            support_type=ClaimSupportType(get("support_type") or "contextual"),
            validation_status=ClaimValidationStatus(
                get("validation_status") or "unvalidated"
            ),
            validator_version=get("validator_version"),
            created_at=_parse_iso(get("created_at")) or utcnow(),
        )

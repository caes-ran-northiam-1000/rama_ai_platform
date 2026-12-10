"""OWIS v4 evidence store: claims and claim<->source evidence links.

Implements the v4 data contracts additive to the existing Sydney citation
surface:

- ``v4_claims`` — propositions extracted/interpreted/inferred from sources,
  carrying ``epistemic_status`` (per
  ``docs/v4/packages/additional_resources/02_DATA_AND_KNOWLEDGE/
  EVIDENCE_AND_INFERENCE_METHODS.md``), ``extraction_confidence`` and
  ``review_status``.
- ``v4_evidence_links`` — per-claim links to sources. The ``relation``
  column uses the master-v4 vocabulary ``supports|refutes|qualifies|mentions``
  (``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS``); the
  ``support_type``/``validation_status`` columns carry the OWIS
  ``CITATION_AND_CLAIM_LINK_SCHEMA.json`` vocabulary so claim-level citation
  validation can transition ``unvalidated -> supports|partially_supports|
  contradicts|unsupported`` without a destructive migration.

Storage is a single SQLite file (same convention as ``JobStore`` in
``sydney/platform_hardening/sydney_jobs.py``): one shared connection guarded
by an ``RLock`` so API and worker threads can share the service.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from ... import dbutil

# Epistemic categories from EVIDENCE_AND_INFERENCE_METHODS.md.
EPISTEMIC_STATUSES = frozenset({
    "source_statement",
    "extracted_claim",
    "interpretation",
    "inference",
    "assumption",
    "hypothesis",
    "finding",
    "decision",
})

# Relation vocabulary from master_v4 contracts.EvidenceLink.
EVIDENCE_RELATIONS = frozenset({"supports", "refutes", "qualifies", "mentions"})

# OWIS CITATION_AND_CLAIM_LINK_SCHEMA enums.
SUPPORT_TYPES = frozenset({"direct", "contextual", "contradictory", "background"})
VALIDATION_STATUSES = frozenset({
    "unvalidated", "supports", "partially_supports", "contradicts", "unsupported",
})

REVIEW_STATUSES = frozenset({"unreviewed", "accepted", "rejected", "needs_review"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_claims (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    claim_text TEXT NOT NULL,
    claim_type TEXT NOT NULL,
    epistemic_status TEXT NOT NULL,
    extraction_confidence REAL,
    review_status TEXT NOT NULL DEFAULT 'unreviewed',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_claims_tenant ON v4_claims(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_v4_claims_epistemic ON v4_claims(epistemic_status);

CREATE TABLE IF NOT EXISTS v4_evidence_links (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    support_type TEXT,
    validation_status TEXT NOT NULL DEFAULT 'unvalidated',
    span_start INTEGER,
    span_end INTEGER,
    quoted_text_hash TEXT,
    quote_text TEXT,
    locator_json TEXT NOT NULL DEFAULT '{}',
    extraction_method TEXT NOT NULL,
    validator_version TEXT,
    review_status TEXT NOT NULL DEFAULT 'unreviewed',
    reviewed_by TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_evidence_claim ON v4_evidence_links(claim_id);
CREATE INDEX IF NOT EXISTS idx_v4_evidence_source ON v4_evidence_links(source_id);
CREATE INDEX IF NOT EXISTS idx_v4_evidence_validation ON v4_evidence_links(validation_status);
"""


def _utcnow_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _row_to_claim(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "tenant_id": row["tenant_id"],
        "workspace_id": row["workspace_id"],
        "claim_text": row["claim_text"],
        "claim_type": row["claim_type"],
        "epistemic_status": row["epistemic_status"],
        "extraction_confidence": row["extraction_confidence"],
        "review_status": row["review_status"],
        "created_at": _utcnow_iso_from(row["created_at"]),
        "updated_at": _utcnow_iso_from(row["updated_at"]),
    }


def _utcnow_iso_from(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _row_to_link(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": row["id"],
        "claim_id": row["claim_id"],
        "source_id": row["source_id"],
        "relation": row["relation"],
        "support_type": row["support_type"] if "support_type" in keys else None,
        "validation_status": (
            row["validation_status"] if "validation_status" in keys else "unvalidated"
        ),
        "span_start": row["span_start"] if "span_start" in keys else None,
        "span_end": row["span_end"] if "span_end" in keys else None,
        "quoted_text_hash": (
            row["quoted_text_hash"] if "quoted_text_hash" in keys else None
        ),
        "quote_text": row["quote_text"] if "quote_text" in keys else None,
        "locator": json.loads(row["locator_json"] or "{}"),
        "extraction_method": row["extraction_method"],
        "validator_version": (
            row["validator_version"] if "validator_version" in keys else None
        ),
        "review_status": row["review_status"],
        "reviewed_by": row["reviewed_by"] if "reviewed_by" in keys else None,
        "created_at": _utcnow_iso_from(row["created_at"]),
        "updated_at": _utcnow_iso_from(row["updated_at"]),
    }


class EvidenceService:
    """SQLite-backed registry for v4 claims and evidence links.

    All mutations are additive: existing rows are never rewritten by schema
    changes, and review/validation fields are updated in place only through
    explicit methods so the audit trail stays reviewable.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = dbutil.open_store(
            self.path, store="owis.evidence", schema_version=1,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        self._connection.executescript(_SCHEMA)
        self._migrate()
        self._connection.commit()

    def _migrate(self) -> None:
        """Additive columns for databases created by earlier revisions."""
        link_cols = {
            r[1] for r in self._connection.execute(
                "PRAGMA table_info(v4_evidence_links)")
        }
        for column, ddl in (
            ("support_type", "ALTER TABLE v4_evidence_links ADD COLUMN support_type TEXT"),
            ("validation_status",
             "ALTER TABLE v4_evidence_links ADD COLUMN validation_status TEXT "
             "NOT NULL DEFAULT 'unvalidated'"),
            ("span_start", "ALTER TABLE v4_evidence_links ADD COLUMN span_start INTEGER"),
            ("span_end", "ALTER TABLE v4_evidence_links ADD COLUMN span_end INTEGER"),
            ("quoted_text_hash",
             "ALTER TABLE v4_evidence_links ADD COLUMN quoted_text_hash TEXT"),
            ("quote_text", "ALTER TABLE v4_evidence_links ADD COLUMN quote_text TEXT"),
            ("validator_version",
             "ALTER TABLE v4_evidence_links ADD COLUMN validator_version TEXT"),
            ("reviewed_by", "ALTER TABLE v4_evidence_links ADD COLUMN reviewed_by TEXT"),
            ("updated_at",
             "ALTER TABLE v4_evidence_links ADD COLUMN updated_at REAL NOT NULL DEFAULT 0"),
        ):
            if column not in link_cols:
                self._connection.execute(ddl)
        self._connection.commit()

    # -- claims --------------------------------------------------------------

    def register_claim(
        self,
        claim_text: str,
        *,
        tenant_id: str,
        workspace_id: str | None = None,
        claim_id: str | None = None,
        claim_type: str = "extracted_claim",
        epistemic_status: str = "extracted_claim",
        extraction_confidence: float | None = None,
        review_status: str = "unreviewed",
    ) -> dict[str, Any]:
        """Register a claim. ``epistemic_status`` must be one of
        :data:`EPISTEMIC_STATUSES`; ``claim_type`` stays free-form so callers
        can keep their own taxonomy alongside the epistemic category."""
        claim_text = (claim_text or "").strip()
        if not claim_text:
            raise ValueError("claim_text is required")
        if not tenant_id:
            raise ValueError("tenant_id is required")
        if epistemic_status not in EPISTEMIC_STATUSES:
            raise ValueError(
                f"epistemic_status must be one of {sorted(EPISTEMIC_STATUSES)}")
        if review_status not in REVIEW_STATUSES:
            raise ValueError(
                f"review_status must be one of {sorted(REVIEW_STATUSES)}")
        if extraction_confidence is not None:
            confidence = float(extraction_confidence)
            if not 0.0 <= confidence <= 1.0:
                raise ValueError("extraction_confidence must be within [0, 1]")
        now = time.time()
        new_id = claim_id or str(uuid.uuid4())
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO v4_claims
                (id, tenant_id, workspace_id, claim_text, claim_type,
                 epistemic_status, extraction_confidence, review_status,
                 created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id, tenant_id, workspace_id, claim_text, claim_type,
                    epistemic_status, extraction_confidence, review_status,
                    now, now,
                ),
            )
            self._connection.commit()
        return self.get_claim(new_id)

    def get_claim(self, claim_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v4_claims WHERE id = ?", (claim_id,)
            ).fetchone()
        return _row_to_claim(row) if row else None

    def list_claims(
        self,
        *,
        tenant_id: str | None = None,
        epistemic_status: str | None = None,
        review_status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if tenant_id:
            clauses.append("tenant_id = ?")
            args.append(tenant_id)
        if epistemic_status:
            clauses.append("epistemic_status = ?")
            args.append(epistemic_status)
        if review_status:
            clauses.append("review_status = ?")
            args.append(review_status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(limit, 1000))
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM v4_claims {where} ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [_row_to_claim(row) for row in rows]

    def update_claim_review(
        self, claim_id: str, review_status: str, *, reviewed_by: str | None = None
    ) -> dict[str, Any] | None:
        if review_status not in REVIEW_STATUSES:
            raise ValueError(
                f"review_status must be one of {sorted(REVIEW_STATUSES)}")
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE v4_claims SET review_status = ?, updated_at = ? "
                "WHERE id = ?",
                (review_status, time.time(), claim_id),
            )
            self._connection.commit()
        return self.get_claim(claim_id) if cursor.rowcount else None

    # -- evidence links ---------------------------------------------------------

    def link_evidence(
        self,
        claim_id: str,
        source_id: str,
        relation: str,
        *,
        locator: Mapping[str, Any] | None = None,
        quote_text: str | None = None,
        quoted_text_hash: str | None = None,
        span_start: int | None = None,
        span_end: int | None = None,
        extraction_method: str,
        support_type: str | None = None,
        validation_status: str = "unvalidated",
        validator_version: str | None = None,
        review_status: str = "unreviewed",
        reviewed_by: str | None = None,
        link_id: str | None = None,
    ) -> dict[str, Any]:
        """Attach a source to a claim.

        ``relation`` uses the master-v4 vocabulary; ``support_type`` and
        ``validation_status`` use the OWIS citation/claim-link schema. A link
        is registered ``unvalidated`` by default — existence of a citation is
        not proof of support (see EXTRACTION_AND_CITATION_RULES.md).
        """
        if relation not in EVIDENCE_RELATIONS:
            raise ValueError(
                f"relation must be one of {sorted(EVIDENCE_RELATIONS)}")
        if support_type is not None and support_type not in SUPPORT_TYPES:
            raise ValueError(
                f"support_type must be one of {sorted(SUPPORT_TYPES)}")
        if validation_status not in VALIDATION_STATUSES:
            raise ValueError(
                f"validation_status must be one of {sorted(VALIDATION_STATUSES)}")
        if review_status not in REVIEW_STATUSES:
            raise ValueError(
                f"review_status must be one of {sorted(REVIEW_STATUSES)}")
        if not extraction_method:
            raise ValueError("extraction_method is required")
        if not source_id:
            raise ValueError("source_id is required")
        if self.get_claim(claim_id) is None:
            raise KeyError(f"claim not found: {claim_id}")
        now = time.time()
        new_id = link_id or str(uuid.uuid4())
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO v4_evidence_links
                (id, claim_id, source_id, relation, support_type,
                 validation_status, span_start, span_end, quoted_text_hash,
                 quote_text, locator_json, extraction_method, validator_version,
                 review_status, reviewed_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id, claim_id, source_id, relation, support_type,
                    validation_status, span_start, span_end, quoted_text_hash,
                    quote_text,
                    json.dumps(dict(locator or {}), ensure_ascii=False,
                               sort_keys=True),
                    extraction_method, validator_version, review_status,
                    reviewed_by, now, now,
                ),
            )
            self._connection.commit()
        return self.get_link(new_id)

    def get_link(self, link_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v4_evidence_links WHERE id = ?", (link_id,)
            ).fetchone()
        return _row_to_link(row) if row else None

    def list_links(
        self,
        *,
        claim_id: str | None = None,
        source_id: str | None = None,
        relation: str | None = None,
        validation_status: str | None = None,
        review_status: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        for column, value in (
            ("claim_id", claim_id),
            ("source_id", source_id),
            ("relation", relation),
            ("validation_status", validation_status),
            ("review_status", review_status),
        ):
            if value:
                clauses.append(f"{column} = ?")
                args.append(value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = max(1, min(limit, 2000))
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM v4_evidence_links {where} "
                "ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [_row_to_link(row) for row in rows]

    # -- bidirectional queries ---------------------------------------------------

    def links_for_claim(self, claim_id: str) -> list[dict[str, Any]]:
        """All evidence links for one claim (sources-by-claim direction)."""
        return self.list_links(claim_id=claim_id)

    def sources_for_claim(self, claim_id: str) -> list[dict[str, Any]]:
        """Distinct sources linked to a claim, with their link detail."""
        links = self.links_for_claim(claim_id)
        seen: set[str] = set()
        sources: list[dict[str, Any]] = []
        for link in links:
            if link["source_id"] in seen:
                continue
            seen.add(link["source_id"])
            sources.append({
                "source_id": link["source_id"],
                "relation": link["relation"],
                "validation_status": link["validation_status"],
                "link_ids": [
                    other["id"] for other in links
                    if other["source_id"] == link["source_id"]
                ],
            })
        return sources

    def claims_for_source(self, source_id: str) -> list[dict[str, Any]]:
        """All claims a source is linked to (claims-by-source direction)."""
        links = self.list_links(source_id=source_id)
        claim_ids = list(dict.fromkeys(link["claim_id"] for link in links))
        claims: list[dict[str, Any]] = []
        for claim_id in claim_ids:
            claim = self.get_claim(claim_id)
            if claim is not None:
                claim = dict(claim)
                claim["links"] = [
                    link for link in links if link["claim_id"] == claim_id
                ]
                claims.append(claim)
        return claims

    # -- contradiction surfacing -------------------------------------------------

    def claim_evidence_summary(self, claim_id: str) -> dict[str, Any]:
        """Aggregate a claim's links into support/contradiction counts."""
        links = self.links_for_claim(claim_id)
        summary = {
            "claim_id": claim_id,
            "link_count": len(links),
            "supporting": 0,
            "refuting": 0,
            "qualifying": 0,
            "mentioning": 0,
            "unvalidated": 0,
            "contradicted": False,
            "contested": False,
        }
        for link in links:
            relation = link["relation"]
            if relation == "supports":
                summary["supporting"] += 1
            elif relation == "refutes":
                summary["refuting"] += 1
            elif relation == "qualifies":
                summary["qualifying"] += 1
            else:
                summary["mentioning"] += 1
            if link["validation_status"] == "unvalidated":
                summary["unvalidated"] += 1
            if (relation == "refutes"
                    or link["validation_status"] == "contradicts"):
                summary["contradicted"] = True
        summary["contested"] = summary["contradicted"] or (
            summary["supporting"] > 0 and summary["refuting"] > 0)
        return summary

    def contradictions(
        self,
        *,
        tenant_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Surface claims with refuting/contradicting evidence.

        A claim is reported when any link has ``relation='refutes'`` or
        ``validation_status='contradicts'``, or when it has both supporting
        and refuting links (contested). Contradictions are surfaced, never
        suppressed (EXTRACTION_AND_CITATION_RULES.md).
        """
        claims = self.list_claims(tenant_id=tenant_id, limit=limit)
        flagged: list[dict[str, Any]] = []
        for claim in claims:
            summary = self.claim_evidence_summary(claim["id"])
            if summary["contradicted"] or summary["contested"]:
                flagged.append({
                    "claim": claim,
                    "summary": summary,
                    "contradicting_links": [
                        link for link in self.links_for_claim(claim["id"])
                        if link["relation"] == "refutes"
                        or link["validation_status"] == "contradicts"
                    ],
                })
        return flagged

    def set_link_validation(
        self,
        link_id: str,
        validation_status: str,
        *,
        validator_version: str | None = None,
        review_status: str | None = None,
        reviewed_by: str | None = None,
    ) -> dict[str, Any] | None:
        """Record a validation outcome on an evidence link."""
        if validation_status not in VALIDATION_STATUSES:
            raise ValueError(
                f"validation_status must be one of {sorted(VALIDATION_STATUSES)}")
        if review_status is not None and review_status not in REVIEW_STATUSES:
            raise ValueError(
                f"review_status must be one of {sorted(REVIEW_STATUSES)}")
        with self._lock:
            cursor = self._connection.execute(
                """
                UPDATE v4_evidence_links
                SET validation_status = ?,
                    validator_version = COALESCE(?, validator_version),
                    review_status = COALESCE(?, review_status),
                    reviewed_by = COALESCE(?, reviewed_by),
                    updated_at = ?
                WHERE id = ?
                """,
                (validation_status, validator_version, review_status,
                 reviewed_by, time.time(), link_id),
            )
            self._connection.commit()
        return self.get_link(link_id) if cursor.rowcount else None

    def close(self) -> None:
        self._connection.close()

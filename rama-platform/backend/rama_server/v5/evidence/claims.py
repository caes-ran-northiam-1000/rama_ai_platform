"""ClaimLedgerService — V5 Phase-3 claim ledger + claim↔evidence links.

See ``v5/evidence/__init__.py`` for the boundary contract. This module is
stdlib-only apart from ``dbutil`` so it can be unit-tested without FastAPI.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from collections.abc import Mapping
from typing import Any

from ...data_paths import store_path
from ... import dbutil

# ------------------------------------------------------------------ vocab

#: Blueprint boundary: research evidence ≠ personal knowledge. The ledger
#: stores BOTH domains but a service instance is bound to exactly one —
#: Phase-4 Shelf Notes get their own instance; rows never mix.
DOMAIN_RESEARCH = "research"
DOMAIN_PERSONAL = "personal"
CLAIM_DOMAINS = frozenset({DOMAIN_RESEARCH, DOMAIN_PERSONAL})

#: Claim lifecycle (WP-16 contract). ``asserted`` is the entry state —
#: a claim exists before any evidence verdict. ``withdrawn`` is terminal
#: for the claim *version*: the only way back is re-assertion via
#: ``asserted`` (which is recorded as a new event, never a silent edit).
CLAIM_STATUSES = frozenset({
    "asserted", "supported", "contested", "refuted", "withdrawn",
})

CLAIM_TRANSITIONS: dict[str, frozenset[str]] = {
    "asserted": frozenset({"supported", "contested", "refuted", "withdrawn"}),
    "supported": frozenset({"contested", "refuted", "withdrawn", "asserted"}),
    "contested": frozenset({"supported", "refuted", "withdrawn", "asserted"}),
    "refuted": frozenset({"contested", "withdrawn", "asserted"}),
    "withdrawn": frozenset({"asserted"}),
}

#: Spec §2.2 claim_type vocabulary (free-form "etc." collapsed to `other`).
CLAIM_TYPES = frozenset({
    "fact", "quantitative", "causal", "comparative", "temporal",
    "attribution", "interpretation", "forecast", "recommendation", "other",
})

#: Spec §2.2 origin vocabulary — where the proposition came from.
CLAIM_ORIGINS = frozenset({
    "user_input", "retrieved_source", "model_synthesis", "tool_result",
    "prior_artifact", "manual",
})

MATERIALITY_LEVELS = frozenset({"material", "minor", "unknown"})
RISK_LEVELS = frozenset({"low", "medium", "high", "critical"})

ACTOR_KINDS = frozenset({"user", "service", "model", "tool", "system"})

#: Spec §4 relation taxonomy (stored lowercase). The WP-16 minimum —
#: supports / contradicts / contextualizes — is a subset; the full spec
#: vocabulary is implemented so partial/qualified/conflicted evidence is
#: never flattened into a binary label.
EVIDENCE_RELATIONS = frozenset({
    "supports", "partially_supports", "contradicts", "qualifies",
    "contextualizes", "insufficient", "irrelevant", "outdated_for_scope",
    "duplicate_dependent", "ambiguous",
})

#: Relations that count toward a support verdict in summaries.
SUPPORTING_RELATIONS = frozenset({"supports", "partially_supports"})
CONTRADICTING_RELATIONS = frozenset({"contradicts"})

#: Spec §4.1 direct vs indirect support.
SUPPORT_KINDS = frozenset({"direct", "indirect", "partial"})

#: Spec §2.4 assessment provenance.
ASSESSMENT_METHODS = frozenset({"rules", "model", "human", "tool", "hybrid"})

#: What the evidence_id on a link points at. Kept as a declared kind so
#: consumers know whether to resolve a v4 ledger entry, a Phase-2 source
#: record, a passage, or an external/manual reference — the ledger does
#: not silently fetch or verify the target.
EVIDENCE_KINDS = frozenset({
    "source_record", "snapshot", "passage", "ledger_entry",
    "external_record", "manual_note",
})

EVENT_TYPES = frozenset({
    "claim_asserted", "status_transition", "link_added", "link_removed",
})

DEFAULT_DB_NAME = "v5_evidence.sqlite3"


def default_db_path() -> Path:
    """``<data_root>/v5_evidence.sqlite3`` via ``RAMA_DATA_ROOT`` or cwd."""
    env = os.environ.get("RAMA_DATA_ROOT")
    if env:
        return store_path(Path(env), "v5", DEFAULT_DB_NAME)
    return store_path(Path.cwd() / "data", "v5", DEFAULT_DB_NAME)


def _utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


_SCHEMA = """
CREATE TABLE IF NOT EXISTS v5_claims (
    claim_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    text TEXT NOT NULL,
    claim_type TEXT NOT NULL DEFAULT 'other',
    status TEXT NOT NULL DEFAULT 'asserted',
    scope TEXT,
    time_scope TEXT,
    materiality TEXT NOT NULL DEFAULT 'unknown',
    risk_level TEXT,
    origin TEXT NOT NULL DEFAULT 'manual',
    research_artifact_id TEXT,
    asserted_by TEXT NOT NULL,
    asserted_by_kind TEXT NOT NULL DEFAULT 'system',
    asserted_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    status_reason TEXT,
    owner_id TEXT,
    workspace_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v5_claims_domain_status
    ON v5_claims(domain, status, created_at);
CREATE INDEX IF NOT EXISTS idx_v5_claims_artifact
    ON v5_claims(research_artifact_id);
CREATE INDEX IF NOT EXISTS idx_v5_claims_owner
    ON v5_claims(owner_id);

CREATE TABLE IF NOT EXISTS v5_claim_links (
    link_id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    evidence_kind TEXT NOT NULL,
    evidence_domain TEXT NOT NULL,
    relation TEXT NOT NULL,
    scope TEXT,
    support_kind TEXT,
    rationale TEXT,
    assessor TEXT,
    assessor_kind TEXT,
    assessment_method TEXT,
    assessment_version TEXT,
    confidence REAL,
    locator_json TEXT NOT NULL DEFAULT '{}',
    provenance_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v5_links_claim
    ON v5_claim_links(claim_id, created_at);
CREATE INDEX IF NOT EXISTS idx_v5_links_evidence
    ON v5_claim_links(evidence_id);
CREATE INDEX IF NOT EXISTS idx_v5_links_relation
    ON v5_claim_links(relation);
CREATE INDEX IF NOT EXISTS idx_v5_links_domain
    ON v5_claim_links(domain, evidence_domain);

CREATE TABLE IF NOT EXISTS v5_claim_events (
    event_id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    event_type TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    actor TEXT,
    actor_kind TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v5_events_claim
    ON v5_claim_events(claim_id, created_at);
"""


def _row_to_claim(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "claim_id": row["claim_id"],
        "domain": row["domain"],
        "text": row["text"],
        "claim_type": row["claim_type"],
        "status": row["status"],
        "scope": row["scope"],
        "time_scope": row["time_scope"],
        "materiality": row["materiality"],
        "risk_level": row["risk_level"],
        "origin": row["origin"],
        "research_artifact_id": row["research_artifact_id"],
        "asserted_by": row["asserted_by"],
        "asserted_by_kind": row["asserted_by_kind"],
        "asserted_at": row["asserted_at"],
        "status_changed_by": row["status_changed_by"],
        "status_changed_at": row["status_changed_at"],
        "status_reason": row["status_reason"],
        "owner_id": row["owner_id"],
        "workspace_id": row["workspace_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_link(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "link_id": row["link_id"],
        "claim_id": row["claim_id"],
        "domain": row["domain"],
        "evidence_id": row["evidence_id"],
        "evidence_kind": row["evidence_kind"],
        "evidence_domain": row["evidence_domain"],
        "relation": row["relation"],
        "scope": row["scope"],
        "support_kind": row["support_kind"],
        "rationale": row["rationale"],
        "assessor": row["assessor"],
        "assessor_kind": row["assessor_kind"],
        "assessment_method": row["assessment_method"],
        "assessment_version": row["assessment_version"],
        "confidence": row["confidence"],
        "locator": json.loads(row["locator_json"] or "{}"),
        "provenance": json.loads(row["provenance_json"] or "{}"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "event_id": row["event_id"],
        "claim_id": row["claim_id"],
        "domain": row["domain"],
        "event_type": row["event_type"],
        "from_status": row["from_status"],
        "to_status": row["to_status"],
        "actor": row["actor"],
        "actor_kind": row["actor_kind"],
        "detail": json.loads(row["detail_json"] or "{}"),
        "created_at": row["created_at"],
    }


class ClaimLedgerService:
    """SQLite-backed claim ledger bound to a single ``domain``.

    Parameters
    ----------
    path:
        SQLite file. ``None`` resolves via :func:`default_db_path`.
    domain:
        ``"research"`` (default) or ``"personal"``. The instance refuses
        claims whose domain differs — this is the enforcement point for
        the research-evidence ≠ personal-knowledge boundary.
    """

    def __init__(self, path: str | Path | None = None, *,
                 domain: str = DOMAIN_RESEARCH) -> None:
        if domain not in CLAIM_DOMAINS:
            raise ValueError(
                f"domain must be one of {sorted(CLAIM_DOMAINS)}")
        self.domain = domain
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = dbutil.open_store(
            self.path, store="v5.evidence.claims", schema_version=1,
            check_same_thread=False, row_factory=sqlite3.Row, wal=True)
        self._connection.executescript(_SCHEMA)
        self._connection.commit()

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    # ------------------------------------------------------------- helpers

    def _check_domain(self, domain: str | None) -> str:
        """Resolve + enforce the instance domain boundary."""
        resolved = domain or self.domain
        if resolved != self.domain:
            raise ValueError(
                f"claim domain {resolved!r} is outside this ledger's "
                f"domain {self.domain!r} — research evidence and personal "
                "knowledge are separate ledgers (Phase-3/Phase-4 boundary)")
        return resolved

    def _record_event(
        self,
        claim_id: str,
        domain: str,
        event_type: str,
        *,
        from_status: str | None = None,
        to_status: str | None = None,
        actor: str | None = None,
        actor_kind: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        if event_type not in EVENT_TYPES:
            raise ValueError(
                f"event_type must be one of {sorted(EVENT_TYPES)}")
        if actor_kind is not None and actor_kind not in ACTOR_KINDS:
            raise ValueError(
                f"actor_kind must be one of {sorted(ACTOR_KINDS)}")
        self._connection.execute(
            """
            INSERT INTO v5_claim_events
            (event_id, claim_id, domain, event_type, from_status, to_status,
             actor, actor_kind, detail_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex, claim_id, domain, event_type,
                from_status, to_status, actor, actor_kind,
                json.dumps(dict(detail or {}), ensure_ascii=False,
                           sort_keys=True),
                _utcnow(),
            ),
        )

    # ---------------------------------------------------------------- claims

    def create_claim(
        self,
        text: str,
        *,
        claim_type: str = "other",
        status: str = "asserted",
        domain: str | None = None,
        scope: str | None = None,
        time_scope: str | None = None,
        materiality: str = "unknown",
        risk_level: str | None = None,
        origin: str = "manual",
        research_artifact_id: str | None = None,
        asserted_by: str,
        asserted_by_kind: str = "system",
        owner_id: str | None = None,
        workspace_id: str | None = None,
        claim_id: str | None = None,
    ) -> dict[str, Any]:
        """Assert a claim. ``status`` defaults to ``asserted`` — claims are
        born unverified; support is earned through evidence links and
        explicit transitions, never assumed at creation."""
        text = (text or "").strip()
        if not text:
            raise ValueError("claim text is required")
        if not asserted_by:
            raise ValueError("asserted_by is required (provenance)")
        resolved_domain = self._check_domain(domain)
        if status not in CLAIM_STATUSES:
            raise ValueError(
                f"status must be one of {sorted(CLAIM_STATUSES)}")
        if claim_type not in CLAIM_TYPES:
            raise ValueError(
                f"claim_type must be one of {sorted(CLAIM_TYPES)}")
        if materiality not in MATERIALITY_LEVELS:
            raise ValueError(
                f"materiality must be one of {sorted(MATERIALITY_LEVELS)}")
        if risk_level is not None and risk_level not in RISK_LEVELS:
            raise ValueError(
                f"risk_level must be one of {sorted(RISK_LEVELS)}")
        if origin not in CLAIM_ORIGINS:
            raise ValueError(
                f"origin must be one of {sorted(CLAIM_ORIGINS)}")
        if asserted_by_kind not in ACTOR_KINDS:
            raise ValueError(
                f"asserted_by_kind must be one of {sorted(ACTOR_KINDS)}")

        now = _utcnow()
        new_id = claim_id or uuid.uuid4().hex
        with self._lock:
            self._connection.execute(
                """
                INSERT INTO v5_claims
                (claim_id, domain, text, claim_type, status, scope,
                 time_scope, materiality, risk_level, origin,
                 research_artifact_id, asserted_by, asserted_by_kind,
                 asserted_at, owner_id, workspace_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id, resolved_domain, text, claim_type, status,
                    scope, time_scope, materiality, risk_level, origin,
                    research_artifact_id, asserted_by, asserted_by_kind,
                    now, owner_id, workspace_id, now, now,
                ),
            )
            self._record_event(
                new_id, resolved_domain, "claim_asserted",
                to_status=status, actor=asserted_by,
                actor_kind=asserted_by_kind,
                detail={"origin": origin, "claim_type": claim_type,
                        "research_artifact_id": research_artifact_id})
            self._connection.commit()
        return self.get_claim(new_id)

    def get_claim(self, claim_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v5_claims WHERE claim_id = ? AND domain = ?",
                (claim_id, self.domain),
            ).fetchone()
        return _row_to_claim(row) if row else None

    def list_claims(
        self,
        *,
        status: str | None = None,
        claim_type: str | None = None,
        materiality: str | None = None,
        research_artifact_id: str | None = None,
        owner_id: str | None = None,
        workspace_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """List claims in THIS ledger's domain only — cross-domain rows
        are unreachable by construction (isolation, not filtering luck)."""
        clauses = ["domain = ?"]
        args: list[Any] = [self.domain]
        for column, value in (
            ("status", status),
            ("claim_type", claim_type),
            ("materiality", materiality),
            ("research_artifact_id", research_artifact_id),
            ("owner_id", owner_id),
            ("workspace_id", workspace_id),
        ):
            if value:
                clauses.append(f"{column} = ?")
                args.append(value)
        where = "WHERE " + " AND ".join(clauses)
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM v5_claims {where} "  # noqa: S608
                "ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [_row_to_claim(r) for r in rows]

    def transition_status(
        self,
        claim_id: str,
        to_status: str,
        *,
        actor: str,
        actor_kind: str = "system",
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Move a claim along the lifecycle. Transitions not in
        :data:`CLAIM_TRANSITIONS` are rejected; every accepted transition
        is appended to ``v5_claim_events`` with actor + reason."""
        if to_status not in CLAIM_STATUSES:
            raise ValueError(
                f"to_status must be one of {sorted(CLAIM_STATUSES)}")
        if actor_kind not in ACTOR_KINDS:
            raise ValueError(
                f"actor_kind must be one of {sorted(ACTOR_KINDS)}")
        if not actor:
            raise ValueError("actor is required (provenance)")
        with self._lock:
            row = self._connection.execute(
                "SELECT status FROM v5_claims WHERE claim_id = ? AND domain = ?",
                (claim_id, self.domain),
            ).fetchone()
            if row is None:
                raise KeyError(f"claim not found: {claim_id}")
            from_status = row["status"]
            if to_status == from_status:
                raise ValueError(
                    f"claim already {to_status!r} — no-op transitions are "
                    "not recorded")
            allowed = CLAIM_TRANSITIONS.get(from_status, frozenset())
            if to_status not in allowed:
                raise ValueError(
                    f"invalid transition {from_status!r} → {to_status!r}; "
                    f"allowed: {sorted(allowed)}")
            now = _utcnow()
            self._connection.execute(
                """
                UPDATE v5_claims
                SET status = ?, status_changed_by = ?,
                    status_changed_at = ?, status_reason = ?, updated_at = ?
                WHERE claim_id = ?
                """,
                (to_status, actor, now, reason, now, claim_id),
            )
            self._record_event(
                claim_id, self.domain, "status_transition",
                from_status=from_status, to_status=to_status,
                actor=actor, actor_kind=actor_kind,
                detail={"reason": reason} if reason else {})
            self._connection.commit()
        return self.get_claim(claim_id)

    def list_events(
        self, claim_id: str, *, limit: int = 500
    ) -> list[dict[str, Any]]:
        """Append-only audit trail for one claim (assertion + transitions
        + link events), oldest first."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM v5_claim_events "
                "WHERE claim_id = ? AND domain = ? "
                "ORDER BY rowid ASC LIMIT ?",
                (claim_id, self.domain, max(1, min(int(limit), 2000))),
            ).fetchall()
        return [_row_to_event(r) for r in rows]

    # ---------------------------------------------------------- evidence links

    def link_evidence(
        self,
        claim_id: str,
        evidence_id: str,
        relation: str,
        *,
        evidence_kind: str,
        evidence_domain: str | None = None,
        scope: str | None = None,
        support_kind: str | None = None,
        rationale: str | None = None,
        assessor: str | None = None,
        assessor_kind: str | None = None,
        assessment_method: str | None = None,
        assessment_version: str | None = None,
        confidence: float | None = None,
        locator: Mapping[str, Any] | None = None,
        provenance: Mapping[str, Any] | None = None,
        link_id: str | None = None,
    ) -> dict[str, Any]:
        """Attach an evidence record to a claim.

        ``relation`` uses the spec §4 taxonomy. ``evidence_domain`` declares
        which knowledge domain the evidence belongs to — it MUST equal the
        claim's domain, which is what makes "research claim citing
        personal-knowledge evidence" (and vice versa) impossible to record.
        """
        if relation not in EVIDENCE_RELATIONS:
            raise ValueError(
                f"relation must be one of {sorted(EVIDENCE_RELATIONS)}")
        if evidence_kind not in EVIDENCE_KINDS:
            raise ValueError(
                f"evidence_kind must be one of {sorted(EVIDENCE_KINDS)}")
        if support_kind is not None and support_kind not in SUPPORT_KINDS:
            raise ValueError(
                f"support_kind must be one of {sorted(SUPPORT_KINDS)}")
        if assessment_method is not None and \
                assessment_method not in ASSESSMENT_METHODS:
            raise ValueError(
                f"assessment_method must be one of "
                f"{sorted(ASSESSMENT_METHODS)}")
        if assessor_kind is not None and assessor_kind not in ACTOR_KINDS:
            raise ValueError(
                f"assessor_kind must be one of {sorted(ACTOR_KINDS)}")
        if confidence is not None:
            conf = float(confidence)
            if not 0.0 <= conf <= 1.0:
                raise ValueError("confidence must be within [0, 1]")
            confidence = conf
        if not evidence_id:
            raise ValueError("evidence_id is required")

        claim = self.get_claim(claim_id)
        if claim is None:
            raise KeyError(f"claim not found: {claim_id}")
        # Domain boundary on the evidence side: evidence declared to live
        # in another knowledge domain cannot be linked to this claim.
        ev_domain = evidence_domain or self.domain
        if ev_domain not in CLAIM_DOMAINS:
            raise ValueError(
                f"evidence_domain must be one of {sorted(CLAIM_DOMAINS)}")
        if ev_domain != claim["domain"]:
            raise ValueError(
                f"evidence_domain {ev_domain!r} does not match claim domain "
                f"{claim['domain']!r} — cross-domain evidence links are "
                "rejected (research ≠ personal knowledge)")

        now = _utcnow()
        new_id = link_id or uuid.uuid4().hex
        with self._lock:
            dup = self._connection.execute(
                "SELECT link_id FROM v5_claim_links "
                "WHERE claim_id = ? AND evidence_id = ? AND relation = ?",
                (claim_id, evidence_id, relation),
            ).fetchone()
            if dup is not None:
                raise ValueError(
                    f"duplicate link {dup['link_id']} already records "
                    f"{evidence_id!r} → {relation!r} for this claim")
            self._connection.execute(
                """
                INSERT INTO v5_claim_links
                (link_id, claim_id, domain, evidence_id, evidence_kind,
                 evidence_domain, relation, scope, support_kind, rationale,
                 assessor, assessor_kind, assessment_method,
                 assessment_version, confidence, locator_json,
                 provenance_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id, claim_id, claim["domain"], evidence_id,
                    evidence_kind, ev_domain, relation, scope, support_kind,
                    rationale, assessor, assessor_kind, assessment_method,
                    assessment_version, confidence,
                    json.dumps(dict(locator or {}), ensure_ascii=False,
                               sort_keys=True),
                    json.dumps(dict(provenance or {}), ensure_ascii=False,
                               sort_keys=True),
                    now, now,
                ),
            )
            self._record_event(
                claim_id, claim["domain"], "link_added",
                actor=assessor, actor_kind=assessor_kind,
                detail={"link_id": new_id, "evidence_id": evidence_id,
                        "evidence_kind": evidence_kind, "relation": relation})
            self._connection.commit()
        return self.get_link(new_id)

    def get_link(self, link_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v5_claim_links WHERE link_id = ? AND domain = ?",
                (link_id, self.domain),
            ).fetchone()
        return _row_to_link(row) if row else None

    def list_links(
        self,
        *,
        claim_id: str | None = None,
        evidence_id: str | None = None,
        relation: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses = ["domain = ?"]
        args: list[Any] = [self.domain]
        for column, value in (
            ("claim_id", claim_id),
            ("evidence_id", evidence_id),
            ("relation", relation),
        ):
            if value:
                clauses.append(f"{column} = ?")
                args.append(value)
        where = "WHERE " + " AND ".join(clauses)
        limit = max(1, min(int(limit), 2000))
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM v5_claim_links {where} "  # noqa: S608
                "ORDER BY created_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [_row_to_link(r) for r in rows]

    def unlink_evidence(
        self, link_id: str, *, actor: str, reason: str | None = None
    ) -> bool:
        """Remove a link. Deletion is permitted but NEVER silent — the
        removal is appended to the claim's event trail with actor+reason
        (research integrity: the audit record survives the link)."""
        if not actor:
            raise ValueError("actor is required (provenance)")
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM v5_claim_links WHERE link_id = ? AND domain = ?",
                (link_id, self.domain),
            ).fetchone()
            if row is None:
                return False
            link = _row_to_link(row)
            self._connection.execute(
                "DELETE FROM v5_claim_links WHERE link_id = ?", (link_id,))
            self._record_event(
                link["claim_id"], self.domain, "link_removed",
                actor=actor, actor_kind="user",
                detail={"link_id": link_id, "evidence_id": link["evidence_id"],
                        "relation": link["relation"], "reason": reason})
            self._connection.commit()
        return True

    # ------------------------------------------------------------- summaries

    def claim_evidence_summary(self, claim_id: str) -> dict[str, Any]:
        """Aggregate a claim's links into relation counts + an advisory
        suggested status. The suggestion is a heuristic, not a verdict —
        callers (and humans) still transition explicitly."""
        links = self.list_links(claim_id=claim_id)
        counts = {rel: 0 for rel in sorted(EVIDENCE_RELATIONS)}
        for link in links:
            counts[link["relation"]] += 1
        supporting = sum(counts[r] for r in SUPPORTING_RELATIONS)
        contradicting = sum(counts[r] for r in CONTRADICTING_RELATIONS)
        contextual = (counts["qualifies"] + counts["contextualizes"]
                      + counts["insufficient"] + counts["irrelevant"]
                      + counts["outdated_for_scope"]
                      + counts["duplicate_dependent"] + counts["ambiguous"])

        if supporting and contradicting:
            suggested = "contested"
        elif contradicting and not supporting:
            suggested = "refuted"
        elif supporting and not contradicting:
            suggested = "supported"
        else:
            suggested = "asserted"
        return {
            "claim_id": claim_id,
            "domain": self.domain,
            "link_count": len(links),
            "relation_counts": counts,
            "supporting": supporting,
            "contradicting": contradicting,
            "contextual": contextual,
            "contested": bool(supporting and contradicting),
            "suggested_status": suggested,
        }

    def claims_for_evidence(self, evidence_id: str) -> list[dict[str, Any]]:
        """Reverse lookup: claims linked to one evidence record."""
        links = self.list_links(evidence_id=evidence_id)
        out: list[dict[str, Any]] = []
        for link in links:
            claim = self.get_claim(link["claim_id"])
            if claim is not None:
                entry = dict(claim)
                entry["link"] = link
                out.append(entry)
        return out

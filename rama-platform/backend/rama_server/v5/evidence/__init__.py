"""V5 Phase-3 claim & evidence ledger — research-integrity surface.

Implements ``docs/v5/RAMA_V5_PHASE_3_EVIDENCE_CLAIM_VERIFICATION_
RESEARCH_INTEGRITY_SPECIFICATION.md`` §2.2/§2.4/§3.5/§4:

- ``claims`` — atomic propositions with lifecycle status
  (``asserted → supported|contested|refuted|withdrawn``) and full
  assertion provenance (who/what asserted, when, origin).
- ``v5_claim_links`` — claim↔evidence relations using the spec's
  relation taxonomy (``supports … ambiguous``), each carrying scope,
  support kind, assessor provenance and an optional locator.
- ``v5_claim_events`` — append-only audit trail of assertions and
  status transitions.

Boundary (spec §1/§9, blueprint Phase-4 boundary): this ledger is the
*research* claim store. ``domain`` is a first-class column on every
row; a service instance is bound to ONE domain (default ``research``)
and refuses claims/links outside it. Personal knowledge (Shelf Notes,
Phase 4) MUST use a separate instance/domain — research evidence is
never silently promoted into personal knowledge, and a research claim
cannot cite evidence declared to be personal-domain (and vice versa).

Storage: dedicated sqlite ``v5_evidence.sqlite3`` under ``data_root``
(service-owned sqlite convention, ADR-05; registered in
``v5/storage_manifest.yaml``). One shared connection guarded by an
``RLock`` (same convention as ``v4.owis.evidence.EvidenceService``).

Reuse note: this module deliberately does NOT subclass
``v4.owis.evidence.EvidenceService`` — the OWIS relation/validation
vocabulary (``supports|refutes|qualifies|mentions`` +
``unvalidated→supports|…``) is a different contract from the V5 spec
taxonomy, and the v4 claim store has no claim lifecycle status or
assertion provenance. ``v4.evidence.ledger`` (hash-chained entries)
remains the tamper-evident audit log; claim *content* lives here.
"""
from .audit import (CROSS_DOMAIN_LINK, EvidenceAuditor, FINDING_CODES,
                    HASH_MISMATCH, MISSING_VERSION, ORPHAN_LINK,
                    UNRESOLVABLE_EVIDENCE)
from .claims import (
    ASSESSMENT_METHODS,
    CLAIM_DOMAINS,
    CLAIM_ORIGINS,
    CLAIM_STATUSES,
    CLAIM_TRANSITIONS,
    CLAIM_TYPES,
    DOMAIN_PERSONAL,
    DOMAIN_RESEARCH,
    EVIDENCE_KINDS,
    EVIDENCE_RELATIONS,
    MATERIALITY_LEVELS,
    RISK_LEVELS,
    SUPPORT_KINDS,
    ClaimLedgerService,
    default_db_path,
)
from .lineage import (EVIDENCE_KIND_RESOLVERS, EvidenceResolutionError,
                      EvidenceTargetResolver, INVALID_URN, LineageLimits,
                      LineageService, NO_RESOLVER, RESOLVED, RESOLVER_KEYS,
                      UNRESOLVED, build_resolvers, make_target,
                      normalize_target)

__all__ = [
    "ASSESSMENT_METHODS",
    "CROSS_DOMAIN_LINK",
    "EVIDENCE_KIND_RESOLVERS",
    "EvidenceAuditor",
    "EvidenceResolutionError",
    "EvidenceTargetResolver",
    "FINDING_CODES",
    "HASH_MISMATCH",
    "INVALID_URN",
    "MISSING_VERSION",
    "NO_RESOLVER",
    "ORPHAN_LINK",
    "RESOLVED",
    "RESOLVER_KEYS",
    "UNRESOLVABLE_EVIDENCE",
    "UNRESOLVED",
    "build_resolvers",
    "make_target",
    "normalize_target",
    "CLAIM_DOMAINS",
    "CLAIM_ORIGINS",
    "CLAIM_STATUSES",
    "CLAIM_TRANSITIONS",
    "CLAIM_TYPES",
    "ClaimLedgerService",
    "DOMAIN_PERSONAL",
    "DOMAIN_RESEARCH",
    "EVIDENCE_KINDS",
    "EVIDENCE_RELATIONS",
    "MATERIALITY_LEVELS",
    "RISK_LEVELS",
    "SUPPORT_KINDS",
    "default_db_path",
]

"""V5 Part-2 — read-only evidence-lineage consistency auditor.

Walks every ``v5_claim_links`` row in the supplied claims ledger(s) and
reports structural integrity findings — it NEVER mutates anything and
never bypasses resolver authz (it reuses
:class:`lineage.LineageService.resolve_evidence_ref`, so "missing" and
"unauthorized" evidence are indistinguishable here too).

Finding codes (structured, stable):

- ``orphan_link``       — link's ``claim_id`` has no claim row.
- ``unresolvable_evidence`` — evidence target missing/unauthorized, or no
  resolver is registered for its kind/type.
- ``missing_version``   — the link pins a source ``version`` the resolved
  target does not expose or does not match.
- ``hash_mismatch``     — the link pins a ``content_hash``/``sha256`` that
  differs from the resolved target's hash.
- ``cross_domain_link`` — ``evidence_domain`` disagrees with the link's
  (claim) domain — research/personal boundary violation.
- ``invalid_urn``       — ``evidence_id`` looks like ``rama://…`` but fails
  the contract URN grammar.

Version/hash pins are read from the link's ``locator``/``provenance``
JSON (keys: ``version``/``source_version``/``resource_version`` and
``content_hash``/``sha256``/``hash``/``content_sha256``). A pinned hash on
a target that exposes no hash is NOT flagged — absence of a comparable
field is not evidence of mismatch (honest under-specification, documented
limitation).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .lineage import (INVALID_URN, NO_RESOLVER, RESOLVED, UNRESOLVED,
                      LineageLimits, LineageService, utcnow)

# ------------------------------------------------------------- finding codes

ORPHAN_LINK = "orphan_link"
UNRESOLVABLE_EVIDENCE = "unresolvable_evidence"
MISSING_VERSION = "missing_version"
HASH_MISMATCH = "hash_mismatch"
CROSS_DOMAIN_LINK = "cross_domain_link"
# INVALID_URN is imported from .lineage (same constant, single source).

FINDING_CODES = frozenset({
    ORPHAN_LINK, UNRESOLVABLE_EVIDENCE, MISSING_VERSION, HASH_MISMATCH,
    CROSS_DOMAIN_LINK, INVALID_URN,
})

#: locator/provenance keys that pin an expected source version.
_VERSION_KEYS = ("version", "source_version", "resource_version",
                 "snapshot_version")
#: locator/provenance keys that pin an expected content hash.
_HASH_KEYS = ("content_hash", "content_sha256", "sha256", "hash")

_SEVERITY = {
    ORPHAN_LINK: "error",
    UNRESOLVABLE_EVIDENCE: "error",
    CROSS_DOMAIN_LINK: "error",
    INVALID_URN: "error",
    MISSING_VERSION: "warning",
    HASH_MISMATCH: "warning",
}


def _pinned(mapping: Mapping[str, Any] | None, keys: tuple[str, ...]) -> Any:
    if not isinstance(mapping, Mapping):
        return None
    for key in keys:
        if mapping.get(key) is not None:
            return mapping[key]
    return None


def _norm_hash(value: Any) -> str | None:
    if value is None:
        return None
    return str(value).strip().lower() or None


class EvidenceAuditor:
    """Read-only consistency audit over claims-ledger link rows.

    Parameters
    ----------
    ledgers:
        One claims store or a ``{domain: store}`` mapping / iterable of
        ``(domain, store)`` pairs. Each store needs ``get_claim`` and
        ``list_links`` (``ClaimLedgerService`` qualifies). Because the
        ledger is domain-bound, audit BOTH a research and a personal
        instance to cover the whole evidence surface.
    resolvers / limits:
        Same resolver registry + bounds as :class:`LineageService` —
        resolution semantics are identical by construction.
    """

    def __init__(self, *, ledgers: Any,
                 resolvers: Mapping[str, Any] | None = None,
                 limits: LineageLimits | None = None) -> None:
        self.ledgers = self._normalize_ledgers(ledgers)
        self.limits = limits or LineageLimits()
        # One lineage facade per ledger — resolution is per-domain because
        # claim lookups are domain-bound, but the resolver registry is
        # shared (targets are domain-agnostic service calls).
        self._lineages = {
            domain: LineageService(claims=store, resolvers=resolvers,
                                   limits=self.limits)
            for domain, store in self.ledgers
        }

    @staticmethod
    def _normalize_ledgers(ledgers: Any) -> list[tuple[str, Any]]:
        if isinstance(ledgers, Mapping):
            items = list(ledgers.items())
        elif isinstance(ledgers, Iterable) and not hasattr(ledgers, "get_claim"):
            items = list(ledgers)
        else:
            items = [(getattr(ledgers, "domain", "unknown"), ledgers)]
        out = []
        for item in items:
            if isinstance(item, (tuple, list)) and len(item) == 2:
                domain, store = item
            else:
                domain, store = getattr(item, "domain", "unknown"), item
            out.append((str(domain), store))
        return out

    # ------------------------------------------------------------ auditing

    def _finding(self, code: str, *, domain: str, link: Mapping[str, Any],
                 detail: str, claim: Mapping[str, Any] | None = None
                 ) -> dict[str, Any]:
        return {
            "code": code,
            "severity": _SEVERITY.get(code, "warning"),
            "domain": domain,
            "claim_id": link.get("claim_id"),
            "link_id": link.get("link_id"),
            "evidence_id": link.get("evidence_id"),
            "evidence_kind": link.get("evidence_kind"),
            "claim_status": (claim or {}).get("status"),
            "detail": detail,
        }

    def _audit_link(self, domain: str, store: Any, lineage: LineageService,
                    link: Mapping[str, Any],
                    claim_cache: dict[str, Any],
                    findings: list[dict[str, Any]]) -> None:
        claim_id = link.get("claim_id")
        if claim_id not in claim_cache:
            claim_cache[claim_id] = store.get_claim(claim_id)
        claim = claim_cache[claim_id]

        if claim is None:
            findings.append(self._finding(
                ORPHAN_LINK, domain=domain, link=link,
                detail="link references a claim that does not exist in "
                       "this domain's ledger"))

        link_domain = link.get("domain")
        ev_domain = link.get("evidence_domain")
        if ev_domain and link_domain and ev_domain != link_domain:
            findings.append(self._finding(
                CROSS_DOMAIN_LINK, domain=domain, link=link, claim=claim,
                detail=f"evidence_domain {ev_domain!r} ≠ claim domain "
                       f"{link_domain!r} — research/personal boundary "
                       "violation"))

        res = lineage.resolve_evidence_ref(link.get("evidence_id"),
                                           link.get("evidence_kind"))
        resolution = res["resolution"]
        if resolution == INVALID_URN:
            findings.append(self._finding(
                INVALID_URN, domain=domain, link=link, claim=claim,
                detail=res.get("detail") or "malformed rama:// evidence id"))
            return
        if resolution in (UNRESOLVED, NO_RESOLVER):
            findings.append(self._finding(
                UNRESOLVABLE_EVIDENCE, domain=domain, link=link, claim=claim,
                detail=res.get("detail") or resolution))
            return
        if resolution != RESOLVED or res.get("target") is None:
            return

        target = res["target"]
        locator = link.get("locator") or {}
        provenance = link.get("provenance") or {}

        expected_version = (_pinned(locator, _VERSION_KEYS)
                            or _pinned(provenance, _VERSION_KEYS))
        if expected_version is not None:
            actual = target.get("version")
            try:
                mismatch = actual is None or int(actual) != int(expected_version)
            except (TypeError, ValueError):
                mismatch = str(actual) != str(expected_version)
            if mismatch:
                findings.append(self._finding(
                    MISSING_VERSION, domain=domain, link=link, claim=claim,
                    detail=f"link pins version {expected_version!r} but "
                           f"target {target.get('kind')}/{target.get('id')} "
                           f"reports version {actual!r} "
                           f"({'no version exposed' if actual is None else 'version differs'})"))

        expected_hash = (_norm_hash(_pinned(locator, _HASH_KEYS))
                         or _norm_hash(_pinned(provenance, _HASH_KEYS)))
        if expected_hash is not None:
            actual_hash = _norm_hash(target.get("content_hash"))
            if actual_hash is not None and actual_hash != expected_hash:
                findings.append(self._finding(
                    HASH_MISMATCH, domain=domain, link=link, claim=claim,
                    detail=f"link pins hash {expected_hash[:12]}… but target "
                           f"{target.get('kind')}/{target.get('id')} reports "
                           f"{actual_hash[:12]}…"))

    def audit(self) -> dict[str, Any]:
        """Run the full read-only audit. Returns the structured result:

        ``{ok, audited_at, findings[], counts{}, domains{}}`` — ``ok`` is
        True iff zero findings. ``domains`` reports per-ledger link counts
        and truncation so consumers know the audit's coverage.
        """
        findings: list[dict[str, Any]] = []
        domains: dict[str, Any] = {}
        counts: dict[str, int] = {code: 0 for code in FINDING_CODES}

        for domain, store in self.ledgers:
            lineage = self._lineages[domain]
            limit = self.limits.max_audit_links
            links = store.list_links(limit=limit)
            truncated = len(links) >= limit
            claim_cache: dict[str, Any] = {}
            for link in links:
                self._audit_link(domain, store, lineage, link,
                                 claim_cache, findings)
            domains[domain] = {
                "links": len(links),
                "claims_seen": len(claim_cache),
                "truncated": truncated,
            }

        for f in findings:
            counts[f["code"]] = counts.get(f["code"], 0) + 1

        return {
            "ok": not findings,
            "audited_at": utcnow(),
            "schema": "v5.evidence.audit/1",
            "domains": domains,
            "findings": findings,
            "counts": counts,
            "limits": {
                "max_links_per_claim": self.limits.max_links_per_claim,
                "max_audit_links": self.limits.max_audit_links,
            },
        }


__all__ = [
    "CROSS_DOMAIN_LINK",
    "EvidenceAuditor",
    "FINDING_CODES",
    "HASH_MISMATCH",
    "INVALID_URN",
    "MISSING_VERSION",
    "ORPHAN_LINK",
    "UNRESOLVABLE_EVIDENCE",
]

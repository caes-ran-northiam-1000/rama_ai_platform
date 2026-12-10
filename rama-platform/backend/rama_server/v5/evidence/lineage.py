"""V5 Part-2 — claim↔evidence lineage facade.

Resolves the provenance chains recorded by ``claims.ClaimLedgerService``
back to real, authorization-checked targets:

- **claim → evidence** (:meth:`LineageService.resolve_claim`) — every
  ``v5_claim_links`` row is resolved through an injected
  :class:`EvidenceTargetResolver`. Resolvers are *service-owned*: each one
  wraps an existing service (``V5IndexService.resolve_citation`` for
  passages, ``SourceIntakeService`` for intake sources/snapshots, the
  claims store for claim targets) and performs its own authz. The lineage
  layer NEVER bypasses authz and NEVER distinguishes "missing" from
  "exists but not visible" — both surface as ``unresolved``.
- **source → dependent claims** (:meth:`LineageService.dependent_claims`)
  — reverse traversal: resolve the source, expand it to every evidence id
  it owns (snapshots, imported document chunks, URN + raw forms), then
  collect the claims that cite any of them.
- **claim chains** (:meth:`LineageService.claim_chain`) — depth-limited,
  cycle-safe recursion when resolved evidence is itself a claim.

``build_resolvers`` wires the real services as callables; tests and other
work packages can inject fakes implementing the same protocol.

Storage: none — this module is a read-only facade over the claims ledger
and the injected resolvers.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Protocol, runtime_checkable
from collections.abc import Callable, Iterable, Mapping

from ..contracts import parse_urn

log = logging.getLogger("rama.v5.evidence.lineage")

# ------------------------------------------------------------------ errors


class EvidenceResolutionError(Exception):
    """Lineage resolution failed in a way the caller must see.

    Raised for a missing claim at the root of a chain and for sources that
    cannot be resolved (missing OR unauthorized — the two are
    indistinguishable by contract). Per-link evidence failures do NOT
    raise; they are reported inline as ``unresolved``/``no_resolver``/
    ``invalid_urn`` so one bad link never hides the rest of the chain.
    """


# ------------------------------------------------------------- vocabulary

#: Per-link resolution outcomes.
RESOLVED = "resolved"
UNRESOLVED = "unresolved"          # target missing OR unauthorized
NO_RESOLVER = "no_resolver"        # kind/type has no registered resolver
INVALID_URN = "invalid_urn"        # rama:// id failed contract parsing

#: ``v5_claim_links.evidence_kind`` → resolver registry key. Kinds with no
#: real backing service (``ledger_entry``, ``external_record``,
#: ``manual_note``) are deliberately unmapped — they report
#: ``no_resolver`` rather than fabricating a target.
EVIDENCE_KIND_RESOLVERS: dict[str, str] = {
    "passage": "passage",
    "source_record": "source",
    "snapshot": "source_snapshot",
}

#: Resolver keys that ``build_resolvers`` can populate. URN resource types
#: (``rama://<type>/<id>``) map onto the same keys directly.
RESOLVER_KEYS = ("passage", "document", "source", "source_snapshot", "claim")


@runtime_checkable
class EvidenceTargetResolver(Protocol):
    """Callable resolving ONE evidence target id → normalized target.

    Contract (service-owned authz):

    - ``(target_id: str) -> Mapping | None``
    - Return ``None`` for BOTH "missing" and "exists but caller may not
      see it" — the resolver decides authorization internally and never
      leaks existence through the return channel.
    - On success return a mapping produced by :func:`make_target` (or any
      mapping with the same keys): ``kind``, ``id``, ``version``,
      ``content_hash``, ``evidence_ids`` (every id form that denotes this
      target, for reverse traversal) and ``record`` (the raw service
      record — informational only).
    """

    def __call__(self, target_id: str) -> Mapping[str, Any] | None: ...


@dataclass(frozen=True)
class LineageLimits:
    """Traversal bounds — lineage walks are always capped, never unbounded."""

    max_links_per_claim: int = 200
    max_claims_per_source: int = 200
    max_targets_per_source: int = 500
    max_chain_depth: int = 4
    max_audit_links: int = 5000
    max_source_snapshots: int = 100
    max_document_chunks: int = 500


# ------------------------------------------------------- target normalization

_TARGET_FIELDS = frozenset(
    {"kind", "id", "version", "content_hash", "evidence_ids", "record"})


def make_target(*, kind: str, id: str, version: Any = None,  # noqa: A002
                content_hash: str | None = None,
                evidence_ids: Iterable[str] = (),
                record: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Build the normalized resolver return value."""
    return {
        "kind": str(kind),
        "id": str(id),
        "version": version,
        "content_hash": content_hash,
        "evidence_ids": [str(e) for e in evidence_ids],
        "record": dict(record or {}),
    }


def normalize_target(raw: Any, *, kind: str, target_id: str) -> dict[str, Any]:
    """Coerce a resolver's return into the canonical target shape.

    Resolvers may return either a :func:`make_target` dict or a bare
    service record — a bare record is wrapped with ``kind``/``id`` filled
    in and the whole mapping kept under ``record``.
    """
    if isinstance(raw, Mapping) and "record" in raw:
        rec = raw.get("record")
        out = {k: raw.get(k) for k in _TARGET_FIELDS}
        out["kind"] = str(out["kind"] or kind)
        out["id"] = str(out["id"] or target_id)
        out["version"] = out.get("version")
        out["content_hash"] = out.get("content_hash")
        out["evidence_ids"] = [str(e) for e in (out.get("evidence_ids") or [])]
        out["record"] = dict(rec) if isinstance(rec, Mapping) else {}
        return out
    record = dict(raw) if isinstance(raw, Mapping) else {"value": raw}
    return make_target(kind=kind, id=target_id, record=record)


def _urn(rtype: str, rid: str) -> str:
    return f"rama://{rtype}/{rid}"


_URN_ID_OK = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.")


def _urn_if_valid(rtype: str, rid: str | None) -> str | None:
    """URN form of ``rid`` only when it satisfies the contract id grammar
    (single segment, no '/' or ':' — chunk ids like ``doc:0`` get None)."""
    if not rid or any(ch not in _URN_ID_OK for ch in rid):
        return None
    return _urn(rtype, rid)


# ---------------------------------------------------------------- service


class LineageService:
    """Claim↔evidence lineage facade over a claims ledger + resolvers.

    Parameters
    ----------
    claims:
        A claims-store protocol object — anything with ``get_claim`` and
        ``list_links`` (``ClaimLedgerService`` satisfies it; the service is
        domain-bound, so instantiate one per domain).
    resolvers:
        ``{resolver_key: callable}`` — see :data:`RESOLVER_KEYS` and
        :func:`build_resolvers`. Missing keys are honest ``no_resolver``
        outcomes, never errors.
    limits:
        :class:`LineageLimits` bounds.
    """

    def __init__(self, *, claims: Any,
                 resolvers: Mapping[str, EvidenceTargetResolver] | None = None,
                 limits: LineageLimits | None = None) -> None:
        self.claims = claims
        self.resolvers = dict(resolvers or {})
        self.limits = limits or LineageLimits()

    # ------------------------------------------------------------ internals

    def _call_resolver(self, key: str, target_id: str) -> dict[str, Any] | None:
        resolver = self.resolvers.get(key)
        if resolver is None:
            return None
        try:
            raw = resolver(target_id)
        except Exception as exc:  # noqa: BLE001 - surfaced as resolution error
            raise EvidenceResolutionError(
                f"resolver {key!r} failed for {target_id!r}: "
                f"{type(exc).__name__}: {exc}") from exc
        if raw is None:
            return None
        return normalize_target(raw, kind=key, target_id=target_id)

    def resolve_evidence_ref(self, evidence_id: str,
                             evidence_kind: str | None = None) -> dict[str, Any]:
        """Resolve one link's ``evidence_id`` → status + normalized target.

        ``rama://`` ids are routed by URN resource type; bare ids by the
        link's declared ``evidence_kind``. Never raises for missing /
        unauthorized / unresolvable targets — the outcome is data.
        """
        eid = str(evidence_id or "").strip()
        out: dict[str, Any] = {"evidence_id": eid, "resolution": UNRESOLVED,
                               "target": None, "detail": None}
        if not eid:
            out["resolution"] = INVALID_URN
            out["detail"] = "empty evidence_id"
            return out

        target_id, resolver_key = eid, None
        if eid.lower().startswith("rama://"):
            try:
                rtype, rid = parse_urn(eid)
            except ValueError as exc:
                out["resolution"] = INVALID_URN
                out["detail"] = str(exc)
                return out
            target_id, resolver_key = rid, rtype.value
        else:
            resolver_key = EVIDENCE_KIND_RESOLVERS.get(evidence_kind or "")

        if resolver_key not in self.resolvers:
            out["resolution"] = (INVALID_URN if resolver_key is None
                                 and eid.lower().startswith("rama://")
                                 else NO_RESOLVER)
            out["detail"] = (f"no resolver registered for {resolver_key!r}"
                             if resolver_key else
                             f"no resolver for evidence_kind "
                             f"{evidence_kind!r}")
            return out

        target = self._call_resolver(resolver_key, target_id)
        if target is None:
            out["detail"] = "missing or not visible to caller"
            return out
        out.update(resolution=RESOLVED, target=target,
                   target_id=target["id"], target_kind=target["kind"])
        return out

    # ------------------------------------------------------ claim → evidence

    def resolve_claim(self, claim_id: str) -> dict[str, Any]:
        """Resolve every evidence link of one claim (bounded).

        The claim itself MUST exist in this lineage's claims store —
        a missing root claim raises :class:`EvidenceResolutionError`.
        """
        claim = self.claims.get_claim(claim_id)
        if claim is None:
            raise EvidenceResolutionError(f"claim not found: {claim_id}")
        limit = self.limits.max_links_per_claim
        links = self.claims.list_links(claim_id=claim_id, limit=limit + 1)
        truncated = len(links) > limit
        entries = []
        counts = {RESOLVED: 0, UNRESOLVED: 0, NO_RESOLVER: 0, INVALID_URN: 0}
        for link in links[:limit]:
            res = self.resolve_evidence_ref(link.get("evidence_id"),
                                            link.get("evidence_kind"))
            counts[res["resolution"]] += 1
            entries.append({**link, "resolution": res["resolution"],
                            "target": res["target"],
                            "target_id": res.get("target_id"),
                            "target_kind": res.get("target_kind"),
                            "resolution_detail": res.get("detail")})
        return {
            "claim_id": claim_id,
            "domain": claim.get("domain"),
            "claim": claim,
            "links": entries,
            "summary": {"total": len(entries), **counts},
            "truncated": truncated,
        }

    def claim_chain(self, claim_id: str, *,
                    _visited: frozenset[str] = frozenset(),
                    _depth: int = 0) -> dict[str, Any]:
        """Nested claim→evidence→claim chain, depth- and cycle-bounded.

        When a resolved evidence target is itself a claim (``kind ==
        'claim'``), its own evidence links are resolved recursively up to
        ``limits.max_chain_depth``. Revisiting a claim already on the
        current path yields ``{"cycle": True}`` instead of infinite
        recursion.
        """
        if claim_id in _visited:
            return {"claim_id": claim_id, "cycle": True, "links": []}
        node = self.resolve_claim(claim_id)
        visited = _visited | {claim_id}
        if _depth >= self.limits.max_chain_depth:
            for entry in node["links"]:
                entry["chain"] = None
                if (entry.get("target_kind") == "claim"
                        and entry.get("resolution") == RESOLVED):
                    entry["chain_truncated"] = True
            node["depth_truncated"] = True
            return node
        for entry in node["links"]:
            entry["chain"] = None
            if (entry.get("target_kind") == "claim"
                    and entry.get("resolution") == RESOLVED):
                child_id = entry["target"]["id"]
                try:
                    entry["chain"] = self.claim_chain(
                        child_id, _visited=visited, _depth=_depth + 1)
                except EvidenceResolutionError as exc:
                    entry["chain"] = {"claim_id": child_id,
                                      "error": str(exc), "links": []}
        node["depth"] = _depth
        return node

    # ------------------------------------------------- source → dependents

    def _source_kind_id(self, source: Any) -> tuple[str | None, str]:
        if isinstance(source, Mapping):
            sid = (source.get("id") or source.get("source_id")
                   or source.get("target_id"))
            kind = (source.get("kind") or source.get("target_kind")
                    or source.get("resolver"))
            return (str(kind) if kind else None,
                    str(sid) if sid else "")
        return None, str(source or "")

    def _resolve_source(self, kind: str | None, sid: str
                        ) -> tuple[str, dict[str, Any]]:
        """Resolve a traversal root. Explicit ``kind`` uses that resolver;
        otherwise the first resolver (registration order) that returns a
        target wins. Missing/unauthorized → EvidenceResolutionError."""
        if not sid:
            raise EvidenceResolutionError("source id is required")
        if kind is not None:
            if kind not in self.resolvers:
                raise EvidenceResolutionError(
                    f"no resolver registered for source kind {kind!r}")
            target = self._call_resolver(kind, sid)
            if target is None:
                raise EvidenceResolutionError(
                    f"source not found or not visible: {sid}")
            return kind, target
        for name in self.resolvers:
            target = self._call_resolver(name, sid)
            if target is not None:
                return name, target
        raise EvidenceResolutionError(
            f"source not found or not visible: {sid}")

    def dependent_claims(self, source: Any, *,
                         expand: Callable[[str], Iterable[str]] | None = None
                         ) -> dict[str, Any]:
        """Reverse traversal: which claims cite this source?

        ``source`` is a bare id or ``{"kind": ..., "id": ...}``. The source
        must resolve through an authz-owning resolver first — an
        unresolvable/unauthorized source raises
        :class:`EvidenceResolutionError` rather than leaking whether it
        exists. Candidate evidence ids come from the resolved target's
        ``evidence_ids`` (raw + URN + member forms) plus optional
        ``expand(source_id)`` extras; links are matched by exact
        ``evidence_id``.
        """
        kind, sid = self._source_kind_id(source)
        resolved_kind, target = self._resolve_source(kind, sid)

        ids: list[str] = []
        seen: set[str] = set()

        def _add(eid: Any) -> None:
            e = str(eid or "").strip()
            if e and e not in seen:
                seen.add(e)
                ids.append(e)

        for eid in target.get("evidence_ids") or [target["id"]]:
            _add(eid)
        _add(sid)
        if expand is not None:
            for eid in expand(sid) or ():
                _add(eid)
        ids = ids[: self.limits.max_targets_per_source]

        per_claim: dict[str, dict[str, Any]] = {}
        truncated_targets = False
        for eid in ids:
            links = self.claims.list_links(evidence_id=eid,
                                           limit=self.limits.max_links_per_claim + 1)
            if len(links) > self.limits.max_links_per_claim:
                truncated_targets = True
                links = links[: self.limits.max_links_per_claim]
            for link in links:
                cid = link.get("claim_id")
                entry = per_claim.get(cid)
                if entry is None:
                    if len(per_claim) >= self.limits.max_claims_per_source:
                        truncated_targets = True
                        continue
                    claim = self.claims.get_claim(cid)
                    entry = {"claim_id": cid, "claim": claim, "links": []}
                    per_claim[cid] = entry
                entry["links"].append(link)

        return {
            "source": {"kind": resolved_kind, "id": target["id"],
                       "version": target.get("version"),
                       "content_hash": target.get("content_hash"),
                       "record": target.get("record") or {}},
            "evidence_ids": ids,
            "claims": list(per_claim.values()),
            "claim_count": len(per_claim),
            "truncated": truncated_targets,
        }


# ------------------------------------------------------------- resolvers --


def _passage_resolver(index_service: Any, user_id: str | None,
                      ) -> EvidenceTargetResolver:
    def _resolve(cite_id: str) -> dict[str, Any] | None:
        rec = index_service.resolve_citation(cite_id, user_id=user_id)
        if rec is None:
            return None
        doc_id = rec.get("document_id")
        cite_urn = _urn_if_valid("passage", rec.get("cite_id") or cite_id)
        doc_urn = _urn_if_valid("document", doc_id)
        ids = [rec.get("cite_id"), cite_urn, doc_id, doc_urn]
        return make_target(
            kind="passage", id=rec.get("cite_id") or cite_id,
            evidence_ids=[i for i in ids if i], record=rec)
    return _resolve


def _document_resolver(index_service: Any, user_id: str | None,
                       limits: LineageLimits) -> EvidenceTargetResolver:
    def _resolve(doc_id: str) -> dict[str, Any] | None:
        st = index_service.indexed_status(doc_id, user_id=user_id)
        if st is None:
            return None
        chunks = int(st.get("chunks") or 0)
        cap = min(chunks, limits.max_document_chunks)
        ids = [doc_id, _urn("document", doc_id)]
        ids += [f"{doc_id}:{i}" for i in range(cap)]
        return make_target(kind="document", id=doc_id, evidence_ids=ids,
                           record=st)
    return _resolve


def _intake_principal(user_id: str | None, principal: Any) -> Any:
    if principal is not None:
        return principal
    return SimpleNamespace(user_id=user_id or "", is_admin=False)


def _source_resolver(intake: Any, principal: Any,
                     limits: LineageLimits) -> EvidenceTargetResolver:
    """``source_record`` → ``SourceIntakeService.get`` (authz-owned; its
    404 covers missing AND unauthorized)."""
    from ..intake.service import IntakeError  # deferred: keep module light

    def _resolve(source_id: str) -> dict[str, Any] | None:
        try:
            rec = intake.get(source_id, principal)
        except IntakeError:
            return None
        ids = [source_id, _urn("source", source_id)]
        try:
            snaps = intake.snapshots(source_id, principal)
        except IntakeError:
            snaps = []
        for snap in (snaps or [])[: limits.max_source_snapshots]:
            sid = snap.get("snapshot_id")
            if sid:
                ids += [sid, _urn("source_snapshot", sid)]
        return make_target(
            kind="source", id=source_id, version=rec.get("version"),
            content_hash=rec.get("content_hash"),
            evidence_ids=ids, record=rec)
    return _resolve


def _snapshot_resolver(intake: Any, principal: Any) -> EvidenceTargetResolver:
    """``snapshot`` → parent-source authz first, then the snapshot row —
    snapshot ids never bypass the owning source's visibility rules."""
    from ..intake.service import IntakeError

    store = getattr(intake, "store", None)

    def _resolve(snapshot_id: str) -> dict[str, Any] | None:
        if store is None:
            return None
        snap = store.get_snapshot(snapshot_id)
        if snap is None:
            return None
        try:
            intake.get(snap["source_id"], principal)  # authz gate
        except (IntakeError, KeyError):
            return None
        src = snap["source_id"]
        return make_target(
            kind="source_snapshot", id=snapshot_id,
            version=snap.get("version"),
            content_hash=snap.get("content_hash"),
            evidence_ids=[snapshot_id, _urn("source_snapshot", snapshot_id),
                          src, _urn("source", src)],
            record=snap)
    return _resolve


def _claim_resolver(claims: Any) -> EvidenceTargetResolver:
    def _resolve(claim_id: str) -> dict[str, Any] | None:
        claim = claims.get_claim(claim_id)
        if claim is None:
            return None
        return make_target(kind="claim", id=claim_id,
                           evidence_ids=[claim_id, _urn("claim", claim_id)],
                           record=claim)
    return _resolve


def build_resolvers(*, index_service: Any = None, intake: Any = None,
                    claims: Any = None, user_id: str | None = None,
                    principal: Any = None,
                    limits: LineageLimits | None = None
                    ) -> dict[str, EvidenceTargetResolver]:
    """Wire the REAL services as :class:`EvidenceTargetResolver` callables.

    Every resolver delegates authorization to the owning service —
    ``resolve_citation``/``indexed_status`` apply collection visibility,
    ``SourceIntakeService.get`` applies owner/shared rules, ``get_claim``
    is the claims store's own domain binding. Nothing here re-implements
    or bypasses authz.

    ``user_id`` scopes the index resolvers; ``principal`` (any object with
    ``user_id``) scopes the intake resolvers — a ``SimpleNamespace`` is
    synthesized when only ``user_id`` is given.
    """
    lim = limits or LineageLimits()
    resolvers: dict[str, EvidenceTargetResolver] = {}
    if index_service is not None:
        resolvers["passage"] = _passage_resolver(index_service, user_id)
        resolvers["document"] = _document_resolver(index_service, user_id, lim)
    if intake is not None:
        pr = _intake_principal(user_id, principal)
        resolvers["source"] = _source_resolver(intake, pr, lim)
        resolvers["source_snapshot"] = _snapshot_resolver(intake, pr)
    if claims is not None:
        resolvers["claim"] = _claim_resolver(claims)
    return resolvers


def new_id(prefix: str = "lin") -> str:
    """Unique id helper for callers building audit/lineage artifacts."""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


__all__ = [
    "EVIDENCE_KIND_RESOLVERS",
    "INVALID_URN",
    "NO_RESOLVER",
    "RESOLVED",
    "RESOLVER_KEYS",
    "UNRESOLVED",
    "EvidenceResolutionError",
    "EvidenceTargetResolver",
    "LineageLimits",
    "LineageService",
    "build_resolvers",
    "make_target",
    "new_id",
    "normalize_target",
    "utcnow",
]

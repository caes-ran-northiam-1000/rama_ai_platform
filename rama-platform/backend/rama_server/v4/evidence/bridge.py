"""EvidenceBridge — project existing citation/evidence surfaces into the
append-only ledger.

Two ingestion paths:

- :meth:`EvidenceBridge.import_citation_report` — Sydney citation reports
  (``rama_server.sydney.core_rag.sydney_citations.CitationReport`` /
  ``CitationValidator.validate`` output) become ledger entries on the
  producing ``run`` (or resolved ``source_version`` object when a
  :class:`SourceVersionTracker` or explicit ``citation_map`` can resolve the
  cited id). Citations record *presence*, not entailment — default relation
  is ``mentions``; pass ``relation="supports"`` only after claim-level
  validation.

- :meth:`EvidenceBridge.import_owis_links` — OWIS claim<->source links
  (``v4.owis.evidence.EvidenceService.list_links`` rows or
  ``v4.owis.registry.WebSourceRegistry.list_claim_links`` rows) become
  ledger entries on the ``claim`` object, preserving relation, locator,
  span, quoted-text hash and extraction method.

Both paths are additive projections: source rows are never mutated, and a
re-run appends new entries (dedup is the caller's concern — pass stable
``entry_id`` values when idempotency matters).
"""
from __future__ import annotations

from typing import Any
from collections.abc import Iterable, Mapping

from .ledger import OBJECT_TYPES, EvidenceLedgerService
from .versions import SourceVersionTracker

# OWIS validation_status -> ledger entry_type fallback when a link carries
# no explicit ``relation``.
_VALIDATION_TO_RELATION = {
    "supports": "supports",
    "partially_supports": "qualifies",
    "contradicts": "refutes",
    "unsupported": "mentions",
    "unvalidated": "mentions",
}


def _as_report_dict(report: Any) -> dict[str, Any]:
    """Accept a CitationReport dataclass, mapping, or object with as_dict."""
    if isinstance(report, Mapping):
        return dict(report)
    as_dict = getattr(report, "as_dict", None)
    if callable(as_dict):
        return as_dict()
    if hasattr(report, "__dataclass_fields__"):
        import dataclasses
        return dataclasses.asdict(report)
    raise TypeError(
        f"cannot interpret citation report of type {type(report).__name__}")


def _relation_for_link(link: Mapping[str, Any]) -> str:
    relation = link.get("relation")
    if relation:
        return str(relation)
    validation = link.get("validation_status")
    if validation:
        return _VALIDATION_TO_RELATION.get(str(validation), "mentions")
    support_type = link.get("support_type")
    if support_type == "contradictory":
        return "refutes"
    if support_type in ("direct", "contextual"):
        return "supports"
    return "mentions"


class EvidenceBridge:
    """Project citation reports and OWIS evidence links into the ledger.

    Parameters
    ----------
    ledger:
        :class:`EvidenceLedgerService` (or compatible object with
        ``append``/``latest_version`` not required — only ``append``).
    versions:
        Optional :class:`SourceVersionTracker` used to resolve cited source
        ids to ``source_version`` objects.
    default_actor:
        Actor recorded on bridged entries when the caller doesn't supply one.
    extraction_version:
        Version tag recorded on bridged entries (e.g. the OWIS validator
        version or bridge release).
    """

    def __init__(
        self,
        ledger: EvidenceLedgerService,
        versions: SourceVersionTracker | None = None,
        *,
        default_actor: Any = None,
        extraction_version: str | None = None,
    ) -> None:
        self.ledger = ledger
        self.versions = versions
        self.default_actor = default_actor
        self.extraction_version = extraction_version

    def _append_once(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """``ledger.append`` with PK-collision tolerance: a supplied
        ``entry_id`` that already exists returns the stored entry instead of
        raising, so re-imports are idempotent."""
        entry_id = kwargs.get("entry_id")
        if entry_id:
            existing = self.ledger.get(str(entry_id))
            if existing is not None:
                return {**existing, "deduplicated": True}
        return self.ledger.append(*args, **kwargs)

    # -- sydney citation reports -------------------------------------------------

    def _resolve_citation_object(
        self,
        citation_id: str,
        citation_map: Mapping[str, Mapping[str, Any]] | None,
        run_id: str,
    ) -> tuple[str, str, dict[str, Any]]:
        """Map a citation id to ``(object_type, object_id, locator)``.

        Priority: explicit ``citation_map`` entry > tracked source version >
        the producing ``run``.
        """
        locator: dict[str, Any] = {"citation_id": citation_id}
        override = (citation_map or {}).get(citation_id)
        if override:
            object_type = str(override.get("object_type") or "run")
            object_id = str(override.get("object_id") or run_id)
            if object_type not in OBJECT_TYPES:
                object_type = "run"
            locator.update(dict(override.get("locator") or {}))
            return object_type, object_id, locator
        if self.versions is not None:
            latest = self.versions.latest_version(citation_id)
            if latest is not None:
                return "source_version", latest["id"], locator
        return "run", run_id, locator

    def import_citation_report(
        self,
        report: Any,
        *,
        run_id: str,
        relation: str = "mentions",
        citation_map: Mapping[str, Mapping[str, Any]] | None = None,
        actor: Any = None,
        review_status: str = "unreviewed",
        extraction_method: str = "sydney.citation_validator",
        entry_id_prefix: str | None = None,
    ) -> list[dict[str, Any]]:
        """Project a Sydney ``CitationReport`` into ledger entries.

        One entry per distinct cited id. ``detail`` records whether the
        citation was ``unknown`` (not in the validator's allowed set),
        ``duplicate`` or malformed-adjacent — mirroring the report fields so
        downstream review can distinguish "cited but invalid" from "cited and
        supplied".
        """
        data = _as_report_dict(report)
        citations = [str(c) for c in (data.get("citations") or [])]
        unknown = {str(c) for c in (data.get("unknown_ids") or [])}
        duplicates = {str(c) for c in (data.get("duplicates") or [])}
        malformed = list(data.get("malformed") or [])

        entries: list[dict[str, Any]] = []
        seen: set[str] = set()
        for citation_id in citations:
            if citation_id in seen:
                continue
            seen.add(citation_id)
            object_type, object_id, locator = self._resolve_citation_object(
                citation_id, citation_map, run_id)
            detail = {
                "citation_id": citation_id,
                "run_id": run_id,
                "unknown": citation_id in unknown,
                "duplicate": citation_id in duplicates,
                "report_valid": bool(data.get("valid", True)),
                "malformed_count": len(malformed),
            }
            entry = self._append_once(
                object_type,
                object_id,
                relation,
                locator=locator,
                extraction_method=extraction_method,
                extraction_version=self.extraction_version,
                actor=actor if actor is not None else self.default_actor,
                detail=detail,
                review_status=review_status,
                entry_id=(
                    f"{entry_id_prefix}:{citation_id}" if entry_id_prefix else None
                ),
            )
            entries.append(entry)
        return entries

    # -- owis claim<->source links ------------------------------------------------

    def import_owis_links(
        self,
        links: Iterable[Mapping[str, Any]],
        *,
        actor: Any = None,
        review_status: str | None = None,
        extraction_method: str | None = None,
    ) -> list[dict[str, Any]]:
        """Project OWIS evidence links into ledger entries on ``claim``.

        Accepts rows from either OWIS store:

        - ``v4.owis.evidence.EvidenceService.list_links`` — has ``relation``,
          ``locator``, ``quoted_text_hash``, ``extraction_method``,
          ``review_status``, ``span_start``/``span_end``.
        - ``v4.owis.registry.WebSourceRegistry.list_claim_links`` — has
          ``support_type``/``validation_status`` instead of ``relation``.

        The claim is the ledger object; the linked source id, span and quote
        hash are preserved in ``locator``/``content_hash`` so the entry still
        points at the precise evidence span.
        """
        entries: list[dict[str, Any]] = []
        for link in links:
            if not isinstance(link, Mapping):
                raise TypeError(
                    f"owis link must be a mapping, got {type(link).__name__}")
            claim_id = link.get("claim_id")
            if not claim_id:
                raise ValueError("owis link is missing claim_id")
            locator: dict[str, Any] = {"source_id": link.get("source_id")}
            base_locator = link.get("locator")
            if isinstance(base_locator, Mapping):
                locator.update(dict(base_locator))
            for key in ("span_start", "span_end"):
                if link.get(key) is not None:
                    locator[key] = link[key]
            detail = {
                "owis_link_id": link.get("id"),
                "source_id": link.get("source_id"),
                "support_type": link.get("support_type"),
                "validation_status": link.get("validation_status"),
            }
            entry = self._append_once(
                "claim",
                str(claim_id),
                _relation_for_link(link),
                locator=locator,
                content_hash=link.get("quoted_text_hash")
                or link.get("content_hash"),
                extraction_method=(
                    extraction_method
                    or link.get("extraction_method")
                    or "owis.evidence_link"
                ),
                extraction_version=(
                    self.extraction_version or link.get("validator_version")
                ),
                actor=actor if actor is not None else self.default_actor,
                detail=detail,
                review_status=(
                    review_status
                    if review_status is not None
                    else (link.get("review_status") or "unreviewed")
                ),
                entry_id=link.get("id"),
            )
            entries.append(entry)
        return entries

"""V5 Part-1 boundary helpers — resource/provenance identity & shape checks.

Additive layer over ``v5.contracts`` / ``v5.resources``. These helpers validate
IDENTITY and SHAPE ONLY:

- they NEVER perform authorization (a well-formed ref proves nothing about
  access — ``v5.resources.resolve`` owns authz and stays 404-safe);
- they NEVER claim existence (a parseable URN may name nothing);
- they NEVER invent versions or provenance.

All failures raise :class:`BoundaryContractError` (a ``ValueError``) so
callers can treat contract violations uniformly.
"""
from __future__ import annotations

import re
from typing import Any
from collections.abc import Mapping

from .contracts import (ProvenanceRef, ResourceRef, ResourceScope,
                        ResourceType, parse_urn)

__all__ = [
    "BoundaryContractError",
    "ALLOWED_PROVENANCE_RELATIONS",
    "MAX_LOCATOR_LENGTH",
    "validate_resource_id",
    "make_resource_ref",
    "parse_resource_ref",
    "validate_resource_ref",
    "make_provenance_ref",
    "normalize_provenance",
    "validate_handoff",
    "preserve_source_version",
]


class BoundaryContractError(ValueError):
    """Boundary contract violation — malformed identity, bad relation,
    invalid version, self-derivation, oversized locator, etc."""


# URN id segment charset — identical to contracts._URN_RE's id group so a
# validated id can ALWAYS round-trip through rama://<type>/<id>. Single
# segment: no '/', no whitespace, no '?'/'#' (query/fragment), no control
# chars. Percent-encoding is not used — unsafe ids are rejected, not escaped.
_ID_RE = re.compile(r"^[A-Za-z0-9_\-.]+$")

MAX_ID_LENGTH = 256
MAX_LOCATOR_LENGTH = 2048

ALLOWED_PROVENANCE_RELATIONS = frozenset({
    "derived_from", "quoted_from", "computed_from", "reviewed_against",
})

# Fields consulted, in order, when lifting a version out of a source record.
_SOURCE_VERSION_KEYS = ("source_version", "version")


def _fail(msg: str) -> None:
    raise BoundaryContractError(msg)


def _coerce_type(rtype: Any) -> ResourceType:
    if isinstance(rtype, ResourceType):
        return rtype
    try:
        return ResourceType(str(rtype))
    except ValueError:
        _fail(f"unknown resource type: {rtype!r}")


def _coerce_scope(scope: Any) -> ResourceScope:
    if scope is None:
        return ResourceScope()
    if isinstance(scope, ResourceScope):
        return scope
    if isinstance(scope, Mapping):
        try:
            return ResourceScope.model_validate(dict(scope))
        except Exception as exc:
            _fail(f"invalid resource scope: {exc}")
    _fail(f"invalid resource scope: {scope!r}")


def _valid_version(version: Any, *, field: str = "version") -> int | None:
    """Validate an explicit version. ``None`` stays ``None`` (current
    identity); anything else must be a positive int — bools and strings
    are rejected (never silently coerced)."""
    if version is None:
        return None
    if isinstance(version, bool) or not isinstance(version, int):
        _fail(f"{field} must be a positive int or None, got {version!r}")
    if version < 1:
        _fail(f"{field} must be >= 1, got {version!r}")
    return version


# ------------------------------------------------------------- resource ids

def validate_resource_id(resource_id: Any) -> str:
    """Return ``resource_id`` iff it is a safe single URN id segment.

    Rejects: non-str, empty/whitespace-padded, any whitespace, '/', '?',
    '#', control characters, characters outside ``[A-Za-z0-9_.-]``, and
    ids longer than :data:`MAX_ID_LENGTH`. Raises
    :class:`BoundaryContractError`.
    """
    if not isinstance(resource_id, str):
        _fail(f"resource id must be str, got {type(resource_id).__name__}")
    if not resource_id:
        _fail("resource id must not be empty")
    if resource_id != resource_id.strip():
        _fail(f"resource id must not have leading/trailing whitespace: "
              f"{resource_id!r}")
    if len(resource_id) > MAX_ID_LENGTH:
        _fail(f"resource id exceeds {MAX_ID_LENGTH} chars: {len(resource_id)}")
    if not _ID_RE.match(resource_id):
        _fail(f"resource id is not a safe single segment "
              f"(allowed: [A-Za-z0-9_\\-.]): {resource_id!r}")
    if set(resource_id) <= {"."}:
        _fail(f"resource id must not be a dot-only segment: {resource_id!r}")
    return resource_id


# ------------------------------------------------------------ resource refs

def make_resource_ref(rtype: Any, resource_id: Any, *,
                      version: Any = None,
                      scope: Any = None) -> ResourceRef:
    """Build a validated :class:`ResourceRef`.

    ``version=None`` means *current identity* — it is never invented.
    ``scope=None`` yields the default private/unscoped
    :class:`ResourceScope`.
    """
    return ResourceRef(
        type=_coerce_type(rtype),
        id=validate_resource_id(resource_id),
        version=_valid_version(version, field="version"),
        scope=_coerce_scope(scope),
    )


def parse_resource_ref(ref: Any) -> ResourceRef:
    """Accept a :class:`ResourceRef` or a ``rama://<type>/<id>`` URN string
    and return a validated :class:`ResourceRef`.

    URNs carry ONLY type+id (contracts.py WP-01R2) — parsed refs get the
    default scope and ``version=None``; callers needing scope/version must
    supply them explicitly (resolution is the resolver's job).
    """
    if isinstance(ref, ResourceRef):
        return validate_resource_ref(ref)
    if isinstance(ref, str):
        try:
            rtype, rid = parse_urn(ref)
        except ValueError as exc:
            raise BoundaryContractError(str(exc)) from None
        return make_resource_ref(rtype, rid)
    _fail(f"cannot parse resource ref from {type(ref).__name__}: {ref!r}")


def validate_resource_ref(ref: Any) -> ResourceRef:
    """Validate a :class:`ResourceRef` (or URN string) including a URN
    round-trip check: ``ref.urn()`` must re-parse to the same type+id.

    This proves the ref is well-formed — NOT that it exists or is
    authorized.
    """
    if isinstance(ref, str):
        return parse_resource_ref(ref)
    if not isinstance(ref, ResourceRef):
        _fail(f"expected ResourceRef or URN str, got {type(ref).__name__}")
    rid = validate_resource_id(ref.id)
    _valid_version(ref.version, field="version")
    try:
        rtype, parsed_id = parse_urn(ref.urn())
    except ValueError as exc:
        raise BoundaryContractError(f"ref does not round-trip through URN: "
                                    f"{exc}") from None
    if rtype is not ref.type or parsed_id != rid:
        _fail(f"ref URN round-trip mismatch: {ref.urn()!r}")
    return ref


# ---------------------------------------------------------- provenance refs

def _coerce_urn(value: Any, *, field: str = "resource_urn") -> str:
    """Accept a URN string or a ResourceRef/ResourceRef-like and return a
    canonical ``rama://<type>/<id>`` URN string."""
    if isinstance(value, ResourceRef):
        return validate_resource_ref(value).urn()
    if isinstance(value, str):
        stripped = value.strip()
        try:
            rtype, rid = parse_urn(stripped)
        except ValueError as exc:
            raise BoundaryContractError(
                f"{field} is not a valid rama:// URN: {exc}") from None
        # re-emit canonically so callers can't smuggle odd casing/spacing
        return f"rama://{rtype.value}/{rid}"
    _fail(f"{field} must be a rama:// URN string or ResourceRef, "
          f"got {type(value).__name__}")


def make_provenance_ref(resource_urn: Any, relation: Any, *,
                        resource_version: Any = None,
                        locator: Any = None) -> ProvenanceRef:
    """Build a validated :class:`ProvenanceRef`.

    - ``relation`` must be one of :data:`ALLOWED_PROVENANCE_RELATIONS`.
    - ``locator`` (page/section/offset/marker) is optional but, when
      present, must be a str of at most :data:`MAX_LOCATOR_LENGTH` chars.
    - ``resource_version=None`` means unpinned/current — never invented.
    """
    urn = _coerce_urn(resource_urn)
    rel = str(relation)
    if rel not in ALLOWED_PROVENANCE_RELATIONS:
        _fail(f"provenance relation must be one of "
              f"{sorted(ALLOWED_PROVENANCE_RELATIONS)}, got {relation!r}")
    if locator is not None:
        if not isinstance(locator, str):
            _fail(f"locator must be str or None, got {type(locator).__name__}")
        if len(locator) > MAX_LOCATOR_LENGTH:
            _fail(f"locator exceeds {MAX_LOCATOR_LENGTH} chars: "
                  f"{len(locator)}")
    return ProvenanceRef(
        resource_urn=urn,
        resource_version=_valid_version(resource_version,
                                        field="resource_version"),
        relation=rel,  # type: ignore[arg-type]
        locator=locator,
    )


def normalize_provenance(item: Any) -> ProvenanceRef:
    """Coerce ``item`` into a canonical :class:`ProvenanceRef`.

    Accepts:
    - ``ProvenanceRef`` → re-validated (relation/locator/URN checked);
    - ``Mapping`` → keys ``resource_urn`` (or ``urn``/``resource``),
      ``relation`` (required), ``resource_version`` (or ``version``),
      ``locator``;
    - anything else → :class:`BoundaryContractError`.
    """
    if isinstance(item, ProvenanceRef):
        return make_provenance_ref(
            item.resource_urn, item.relation,
            resource_version=item.resource_version, locator=item.locator)
    if isinstance(item, Mapping):
        data = dict(item)
        urn = data.get("resource_urn", data.get("urn", data.get("resource")))
        if urn is None:
            _fail("provenance mapping lacks resource_urn/urn/resource")
        relation = data.get("relation")
        if relation is None:
            _fail("provenance mapping lacks relation")
        version = data.get("resource_version", data.get("version"))
        return make_provenance_ref(
            urn, relation, resource_version=version,
            locator=data.get("locator"))
    _fail(f"cannot normalize provenance from {type(item).__name__}: {item!r}")


# --------------------------------------------------------------- handoffs

def _ref_urn(value: Any, *, field: str) -> tuple[ResourceRef, str]:
    ref = parse_resource_ref(value)
    return ref, ref.urn()


def validate_handoff(source: Any, derived: Any, *,
                     provenance: Any = None) -> dict[str, Any]:
    """Validate a provenance handoff ``source → derived``.

    - Both endpoints must be valid resource refs (URN str or
      :class:`ResourceRef`); returned canonicalized.
    - **No self-derivation**: ``source`` and ``derived`` must name
      different resources (URN equality — type+id; scope/version are not
      part of URN identity).
    - ``provenance`` (optional): a single provenance item or list of them;
      each is normalized and must NOT point back at ``derived`` itself
      (a resource cannot be its own parent).

    Identity/shape only — does not check that either resource exists or
    that the caller may read them.
    """
    source_ref, source_urn = _ref_urn(source, field="source")
    derived_ref, derived_urn = _ref_urn(derived, field="derived")
    if source_urn == derived_urn:
        _fail(f"self-derivation is not allowed: {derived_urn!r}")

    edges: list[ProvenanceRef] = []
    if provenance is not None:
        items = provenance if isinstance(provenance, (list, tuple)) \
            else [provenance]
        for item in items:
            edge = normalize_provenance(item)
            if edge.resource_urn == derived_urn:
                _fail(f"provenance edge points at the derived resource "
                      f"itself (self-loop): {derived_urn!r}")
            edges.append(edge)

    return {"source": source_ref, "derived": derived_ref,
            "source_urn": source_urn, "derived_urn": derived_urn,
            "provenance": edges}


# --------------------------------------------------------- version merging

def _lift_version(record: Mapping[str, Any]) -> Any:
    for key in _SOURCE_VERSION_KEYS:
        if key in record:
            return record[key]
    return None


def preserve_source_version(source_record: Mapping[str, Any],
                            contract_record: Mapping[str, Any]
                            ) -> dict[str, Any]:
    """Merge ``source_version`` into a contract-shaped record — honestly.

    Rules:
    - An explicit ``source_version`` already on ``contract_record`` is
      NEVER overwritten (not even by ``None`` semantics — explicit wins).
    - When the contract record's ``source_version`` is ``None``, the
      source record's version is carried over ONLY if the source actually
      declares one (``source_version`` or ``version`` key).
    - Versions are never invented: no declared version anywhere →
      ``source_version`` stays ``None``.
    - Any non-``None`` version encountered (on either record) must be a
      positive int — bools, strings, zero, negatives → ``ValueError``
      (:class:`BoundaryContractError`).

    Returns a NEW dict (inputs are not mutated).
    """
    if not isinstance(source_record, Mapping):
        _fail(f"source_record must be a mapping, got "
              f"{type(source_record).__name__}")
    if not isinstance(contract_record, Mapping):
        _fail(f"contract_record must be a mapping, got "
              f"{type(contract_record).__name__}")

    explicit = contract_record.get("source_version")
    if explicit is not None:
        # validate but keep — explicit contract version always wins
        _valid_version(explicit, field="source_version")
        return dict(contract_record)

    source_version = _lift_version(source_record)
    if source_version is not None:
        _valid_version(source_version, field="source_record version")
    out = dict(contract_record)
    out["source_version"] = source_version
    return out

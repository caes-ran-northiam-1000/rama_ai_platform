"""Boundary regression tests for V5 resource/provenance URNs.

These tests guard a subtle but important invariant: a typed ResourceRef must
always emit a URN accepted by the canonical parser, and every persisted
cross-service reference must be syntactically resolvable.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from rama_server.v5.contracts import (
    EvidenceRecord,
    ProvenanceRef,
    ResourceRef,
    ResourceScope,
    ResourceType,
    parse_urn,
)


@pytest.mark.parametrize(
    "resource_id",
    [
        "",
        "nested/id",
        "white space",
        "query?value",
        "fragment#value",
        "percent%2Fencoded",
        "leading/trailing/",
    ],
)
def test_resource_ref_rejects_ids_that_cannot_form_one_urn_segment(
    resource_id: str,
) -> None:
    with pytest.raises(ValidationError):
        ResourceRef(
            type=ResourceType.DOCUMENT,
            id=resource_id,
            scope=ResourceScope(owner_id="owner-1"),
        )


@pytest.mark.parametrize("resource_id", ["doc-1", "doc_1", "doc.1", "A9"])
def test_resource_ref_urn_always_round_trips(resource_id: str) -> None:
    for resource_type in ResourceType:
        ref = ResourceRef(
            type=resource_type,
            id=resource_id,
            scope=ResourceScope(owner_id="owner-1"),
        )
        parsed_type, parsed_id = parse_urn(ref.urn())
        assert parsed_type is resource_type
        assert parsed_id == resource_id


@pytest.mark.parametrize(
    "urn",
    [
        "",
        "document/doc-1",
        "rama://unknown/doc-1",
        "rama://document/",
        "rama://document/doc-1/child",
        "rama://document/doc 1",
    ],
)
def test_provenance_ref_rejects_malformed_resource_urn(urn: str) -> None:
    with pytest.raises(ValidationError):
        ProvenanceRef(resource_urn=urn, relation="derived_from")


def test_provenance_ref_accepts_typed_reference_and_preserves_version() -> None:
    ref = ProvenanceRef(
        resource_urn="rama://document/doc-1",
        resource_version=7,
        relation="quoted_from",
        locator="page:3",
    )
    assert parse_urn(ref.resource_urn) == (ResourceType.DOCUMENT, "doc-1")
    assert ref.resource_version == 7
    assert ref.locator == "page:3"


@pytest.mark.parametrize("field", ["source_urn", "claim_urn"])
@pytest.mark.parametrize("urn", ["not-a-urn", "rama://bogus/x", "rama://source/a/b"])
def test_evidence_record_rejects_malformed_cross_service_urns(
    field: str, urn: str
) -> None:
    values = {"id": "ev-1", "source_urn": "rama://document/doc-1"}
    values[field] = urn
    with pytest.raises(ValidationError):
        EvidenceRecord(**values)


def test_evidence_record_accepts_optional_claim_and_source_urns() -> None:
    supplied = EvidenceRecord(
        id="ev-1",
        source_urn="rama://document/doc-1",
        source_version=2,
    )
    linked = EvidenceRecord(
        id="ev-2",
        source_urn="rama://document/doc-1",
        claim_urn="rama://claim/claim-1",
    )
    assert supplied.claim_urn is None
    assert linked.claim_urn == "rama://claim/claim-1"

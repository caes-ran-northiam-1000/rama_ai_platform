"""Contract tests for ``rama_server.v4.contracts``.

Targets the production pydantic contracts in
``rama-platform/backend/rama_server/v4/contracts/`` (ported from
``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/contracts.py``):

- ``Actor`` / ``ActorType`` — actor id/type, tenant + workspace scope.
- ``DomainEvent`` — full envelope per EVENTS_AND_VERSIONING.md: event_id,
  event_type, event_version, occurred_at, actor, scope, object,
  correlation_id, causation_id, idempotency_key, policy_context_ref, payload.
- ``AgentManifest.validate_limits`` — bounded runtime/tool/token budgets,
  autonomy L0-L4, semver, approval-required tools must exist.
- ``EvidenceLink`` — relation + review-status vocabularies.
- ``FetchStatus`` / ``ContentStatus`` — OWIS canonical enums and the
  ``snippet_only -> metadata_only`` boundary mapping (ADR-V4-06).

Module-level skip keeps the file inert until the package lands.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from conftest_v4 import enum_values, require_v4

mod = require_v4("contracts")

Actor = getattr(mod, "Actor", None)
ActorType = getattr(mod, "ActorType", None)
DomainEvent = getattr(mod, "DomainEvent", None)
DomainObject = getattr(mod, "DomainObject", None)
EventScope = getattr(mod, "EventScope", None)
AgentManifest = getattr(mod, "AgentManifest", None)
EvidenceLink = getattr(mod, "EvidenceLink", None)
EvidenceRelation = getattr(mod, "EvidenceRelation", None)
EvidenceReviewStatus = getattr(mod, "EvidenceReviewStatus", None)
FetchStatus = getattr(mod, "FetchStatus", None)
ContentStatus = getattr(mod, "ContentStatus", None)
CONTENT_TO_FETCH_STATUS = getattr(mod, "CONTENT_TO_FETCH_STATUS", None)
SourceType = getattr(mod, "SourceType", None)
SourceVersion = getattr(mod, "SourceVersion", None)

pytestmark = pytest.mark.skipif(
    DomainEvent is None or Actor is None,
    reason="v4.contracts models not fully landed",
)


def make_actor(**over):
    kwargs = dict(actor_id="u-1", actor_type="user", tenant_id="tenant-1",
                  workspace_id="workspace-1")
    kwargs.update(over)
    return Actor(**kwargs)


def make_event(**over):
    base = dict(
        event_type="mission.created",
        actor=make_actor(),
        correlation_id="req-1",
        object_type="mission",
        object_id="m-1",
        payload={"title": "Study"},
        idempotency_key="idem-1",
    )
    base.update(over)
    return DomainEvent.create(**base)


VALID_MANIFEST = dict(
    agent_id="researcher",
    version="1.0.0",
    purpose="Research",
    input_schema={},
    output_schema={},
    allowed_tools=(),
    allowed_scopes=("mission:read",),
    max_runtime_seconds=300,
    max_tool_calls=10,
)


# ------------------------------------------------------------------ actor


def test_actor_fields_and_scope():
    actor = make_actor()
    assert actor.actor_id == "u-1"
    assert actor.actor_type == ActorType.USER
    assert actor.tenant_id == "tenant-1"
    assert actor.workspace_id == "workspace-1"


@pytest.mark.parametrize("actor_type", ["user", "service", "agent"])
def test_actor_type_vocabulary(actor_type):
    actor = make_actor(actor_type=actor_type)
    assert actor.actor_type.value == actor_type


def test_actor_rejects_unknown_type():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_actor(actor_type="robot")


def test_actor_scaffold_aliases():
    """``id``/``type`` input aliases from the scaffold still work."""
    actor = Actor(id="u-9", type="service", tenant_id="t-2")
    assert actor.actor_id == "u-9"
    assert actor.actor_type == ActorType.SERVICE
    assert actor.workspace_id is None


# ------------------------------------------------------------------ event


def test_event_envelope_required_fields():
    event = make_event()
    assert event.event_id
    assert event.event_type == "mission.created"
    assert event.event_version == 1
    assert isinstance(event.occurred_at, datetime)
    assert event.occurred_at.tzinfo is not None
    assert event.correlation_id == "req-1"
    assert event.causation_id is None
    assert event.policy_context_ref is None
    assert event.idempotency_key == "idem-1"
    assert event.payload == {"title": "Study"}


def test_event_object_and_scope():
    event = make_event()
    assert event.object_type == "mission"
    assert event.object_id == "m-1"
    assert event.scope.tenant_id == "tenant-1"
    assert event.scope.workspace_id == "workspace-1"
    assert event.tenant_id == "tenant-1"
    assert event.workspace_id == "workspace-1"


def test_event_scope_explicit_overrides_actor():
    event = make_event(scope={"tenant_id": "other-tenant",
                              "workspace_id": "other-ws"})
    assert event.scope.tenant_id == "other-tenant"
    assert event.tenant_id == "other-tenant"


def test_event_requires_object_reference():
    with pytest.raises((ValueError, Exception)):  # noqa: BLE001
        DomainEvent.create(event_type="x.y", actor=make_actor(),
                           correlation_id="c")


def test_event_ids_are_unique():
    e1 = make_event(idempotency_key=None)
    e2 = make_event(idempotency_key=None)
    assert e1.event_id != e2.event_id


def test_event_model_round_trip():
    event = make_event(causation_id="cause-1", policy_context_ref="pol-1")
    restored = DomainEvent.model_validate(event.model_dump())
    assert restored.event_id == event.event_id
    assert restored.correlation_id == "req-1"
    assert restored.causation_id == "cause-1"
    assert restored.policy_context_ref == "pol-1"
    assert restored.object_type == "mission"
    assert restored.payload == {"title": "Study"}


def test_event_is_immutable():
    event = make_event()
    with pytest.raises(Exception):  # noqa: BLE001 - pydantic frozen
        event.event_type = "mutated"  # type: ignore[misc]


# --------------------------------------------------------------- manifest


def _manifest(**over):
    kwargs = dict(VALID_MANIFEST)
    kwargs.update(over)
    return AgentManifest(**kwargs)


def test_valid_manifest_passes_validate_limits():
    _manifest().validate_limits()


@pytest.mark.parametrize(
    "over",
    [
        {"max_runtime_seconds": 99999},
        {"max_runtime_seconds": 0},
        {"max_runtime_seconds": 3601},
        {"max_tool_calls": 101},
        {"max_tool_calls": -1},
        {"max_tokens": 0},
        {"max_tokens": 10_000_001},
        {"autonomy_level": 5},
        {"autonomy_level": -1},
    ],
)
def test_manifest_validate_limits_rejects_bad_budgets(over):
    manifest = _manifest(**over)
    with pytest.raises(ValueError):
        manifest.validate_limits()


@pytest.mark.parametrize("over", [{"agent_id": ""}, {"version": ""},
                                  {"purpose": ""}])
def test_manifest_rejects_missing_identity(over):
    from pydantic import ValidationError

    with pytest.raises((ValueError, ValidationError)):
        _manifest(**over)


def test_manifest_version_must_be_semver():
    manifest = _manifest(version="1.0")
    with pytest.raises(ValueError):
        manifest.validate_limits()


def test_manifest_boundary_budgets_accepted():
    _manifest(max_runtime_seconds=3600, max_tool_calls=100,
              max_tokens=10_000_000, autonomy_level=4).validate_limits()


def test_manifest_known_tools_satisfy_approval_requirement():
    # contracts.AgentManifest.validate_limits covers budgets/identity only;
    # the requires_approval_for ⊆ tools check lives in agents.AgentManifest
    # (covered in test_v4_agents.py). Here we only assert the field exists.
    m = _manifest(allowed_tools=("web.search",),
                  requires_approval_for=("web.search",))
    m.validate_limits()


# --------------------------------------------------------------- evidence


def test_evidence_link_relation_vocabulary():
    if EvidenceLink is None or EvidenceRelation is None:
        pytest.skip("EvidenceLink not landed")
    assert enum_values(EvidenceRelation) == {
        "supports", "refutes", "qualifies", "mentions"}
    link = EvidenceLink(claim_id="c-1", source_version_id="sv-1",
                        locator={"page": 3}, relation="supports",
                        quote="q", extraction_method="regex")
    assert link.relation == EvidenceRelation.SUPPORTS
    assert link.review_status == EvidenceReviewStatus.UNREVIEWED


def test_evidence_link_rejects_unknown_relation():
    if EvidenceLink is None:
        pytest.skip("EvidenceLink not landed")
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        EvidenceLink(claim_id="c-1", source_version_id="sv-1", locator={},
                     relation="bogus", extraction_method="regex")


# ------------------------------------------------------------------ enums


def test_fetch_status_canonical_set():
    if FetchStatus is None:
        pytest.skip("FetchStatus not landed")
    assert enum_values(FetchStatus) == {
        "metadata_only", "fetched", "partial", "blocked", "failed"}


def test_source_type_canonical_set():
    if SourceType is None:
        pytest.skip("SourceType not landed")
    assert enum_values(SourceType) == {
        "webpage", "news", "feed", "dataset", "market_data", "archive",
        "scholarly", "government", "other"}


def test_content_status_maps_to_fetch_status():
    """ADR-V4-06: ``snippet_only`` -> ``metadata_only`` at the boundary."""
    if ContentStatus is None:
        pytest.skip("ContentStatus not landed")
    assert enum_values(ContentStatus) == {
        "snippet_only", "fetched", "partial", "blocked", "failed"}
    mapping = CONTENT_TO_FETCH_STATUS or {}
    assert mapping.get(ContentStatus.SNIPPET_ONLY) == FetchStatus.METADATA_ONLY
    for member in ContentStatus:
        if member is ContentStatus.SNIPPET_ONLY:
            continue
        assert mapping.get(member) == FetchStatus(member.value)


def test_source_version_defaults_to_metadata_only():
    if SourceVersion is None or FetchStatus is None:
        pytest.skip("SourceVersion/FetchStatus not landed")
    sv = SourceVersion(source_id="s-1")
    assert sv.fetch_status == FetchStatus.METADATA_ONLY

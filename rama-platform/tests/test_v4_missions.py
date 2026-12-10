"""Tests for ``rama_server.v4.missions`` — MissionService lifecycle.

Spec basis:
- ``08_RESEARCH_AND_ANALYSIS/MISSIONS_AND_RESEARCH_STUDIO.md`` mission
  lifecycle (the implementation uses the compact chain
  ``draft -> planned -> awaiting_approval -> running -> evidence -> report
  -> done`` with ``cancelled`` reachable from every non-terminal state —
  see ``missions/service.py:TRANSITIONS``).
- ``13_IMPLEMENTATION_SCAFFOLDS/schema_v4_direction.sql`` — ``v4_missions``
  defaults ``status='draft'``, ``version=1``.
- Optimistic concurrency via ``expected_version`` -> VersionConflictError;
  invalid moves -> InvalidTransitionError; visibility via ``Principal``.

Uses a real sqlite file under ``tmp_path``.
"""
from __future__ import annotations

import sqlite3

import pytest

from conftest_v4 import require_v4, tmp_sqlite_path

mod = require_v4("missions")

Principal = getattr(mod, "Principal", None)
MissionService = getattr(mod, "MissionService", None)
TRANSITIONS = getattr(mod, "TRANSITIONS", None)
TERMINAL_STATES = getattr(mod, "TERMINAL_STATES", frozenset())
MissionError = getattr(mod, "MissionError", Exception)
NotFoundError = getattr(mod, "NotFoundError", MissionError)
ForbiddenError = getattr(mod, "ForbiddenError", MissionError)
InvalidTransitionError = getattr(mod, "InvalidTransitionError", MissionError)
VersionConflictError = getattr(mod, "VersionConflictError", MissionError)

pytestmark = pytest.mark.skipif(
    MissionService is None or Principal is None or TRANSITIONS is None,
    reason="v4.missions service not landed",
)


def principal(**over):
    base = dict(tenant_id="tenant-1", user_id="u-1",
                workspace_ids=("ws-1",), is_admin=False)
    base.update(over)
    return Principal(**base)


@pytest.fixture
def service(tmp_path):
    svc = MissionService(tmp_sqlite_path(tmp_path, "missions.sqlite3"))
    yield svc
    svc.close()


def create_mission(svc, **over):
    base = dict(title="Melbourne coffee study", goal="Understand X",
                workspace_id="ws-1")
    base.update(over)
    return svc.create(principal(), **base)


# ------------------------------------------------------------- transitions


def test_transitions_map_shape():
    assert TRANSITIONS["draft"] == frozenset({"planned", "cancelled"})
    assert TRANSITIONS["done"] == frozenset()
    assert TRANSITIONS["cancelled"] == frozenset()
    for state, targets in TRANSITIONS.items():
        assert isinstance(targets, frozenset)
        for t in targets:
            assert t in TRANSITIONS, f"{state} -> {t} target missing"


def test_new_mission_starts_draft(service):
    m = create_mission(service)
    assert m["status"] == "draft"
    assert m["version"] == 1
    assert m["owner_id"] == "u-1"
    assert m["tenant_id"] == "tenant-1"


def test_happy_path_lifecycle(service):
    m = create_mission(service)
    mid = m["id"]
    for target in ("planned", "awaiting_approval", "running", "evidence",
                   "report", "done"):
        m = service.transition(principal(), mid, target)
        assert m["status"] == target
    assert m["version"] == 7  # 1 + 6 transitions


def test_invalid_transition_rejected(service):
    m = create_mission(service)
    with pytest.raises(InvalidTransitionError):
        service.transition(principal(), m["id"], "done")
    with pytest.raises(InvalidTransitionError):
        service.transition(principal(), m["id"], "running")


def test_terminal_states_have_no_exits(service):
    m = create_mission(service)
    mid = m["id"]
    for target in ("planned", "awaiting_approval", "running", "evidence",
                   "report", "done"):
        service.transition(principal(), mid, target)
    with pytest.raises(InvalidTransitionError):
        service.transition(principal(), mid, "draft")
    with pytest.raises(InvalidTransitionError):
        service.transition(principal(), mid, "cancelled")


def test_cancel_from_non_terminal(service):
    m = create_mission(service)
    m = service.transition(principal(), m["id"], "planned")
    m = service.cancel(principal(), m["id"])
    assert m["status"] == "cancelled"


def test_create_rejects_non_draft_status(service):
    with pytest.raises(MissionError):
        create_mission(service, status="planned")
    with pytest.raises(MissionError):
        create_mission(service, status="bogus")


def test_create_requires_title_and_goal(service):
    with pytest.raises(MissionError):
        create_mission(service, title="")
    with pytest.raises(MissionError):
        create_mission(service, goal="")


# -------------------------------------------------------- concurrency/acl


def test_expected_version_conflict(service):
    m = create_mission(service)
    service.transition(principal(), m["id"], "planned")
    with pytest.raises(VersionConflictError):
        service.transition(principal(), m["id"], "awaiting_approval",
                           expected_version=1)  # stale; now version=2


def test_expected_version_success(service):
    m = create_mission(service)
    m = service.transition(principal(), m["id"], "planned",
                           expected_version=1)
    assert m["status"] == "planned" and m["version"] == 2


def test_other_user_cannot_see_or_mutate(service):
    m = create_mission(service)
    other = principal(user_id="u-2", workspace_ids=())
    with pytest.raises(NotFoundError):
        service.get(other, m["id"])
    with pytest.raises(NotFoundError):
        service.transition(other, m["id"], "planned")


def test_admin_sees_tenant_missions(service):
    m = create_mission(service)
    admin = principal(user_id="admin-1", is_admin=True, workspace_ids=())
    got = service.get(admin, m["id"])
    assert got["id"] == m["id"]


def test_workspace_member_sees_mission(service):
    m = create_mission(service)
    member = principal(user_id="u-2", workspace_ids=("ws-1",))
    # visible but cannot mutate (not owner, not admin)
    got = service.get(member, m["id"])
    assert got["id"] == m["id"]
    with pytest.raises(ForbiddenError):
        service.transition(member, m["id"], "planned")


# ---------------------------------------------------------------- events


def test_lifecycle_emits_domain_events(service, tmp_path):
    db = tmp_sqlite_path(tmp_path, "missions.sqlite3")
    m = create_mission(service)
    service.transition(principal(), m["id"], "planned")
    service.transition(principal(), m["id"], "cancelled")
    con = sqlite3.connect(str(db))
    try:
        types = [r[0] for r in con.execute(
            "SELECT event_type FROM v4_domain_events ORDER BY occurred_at, rowid")]
    finally:
        con.close()
    assert "mission.created" in types
    assert "mission.status.changed" in types

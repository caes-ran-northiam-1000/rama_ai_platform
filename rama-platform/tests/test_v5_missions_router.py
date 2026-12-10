"""P0.8.1a — mission router ownership ordering (direct handler calls)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from rama_server.routers import v5_missions as rm
from rama_server.security import Principal
from rama_server.v5.execution.mission_service import MissionExecutionService


def _principal(uid="u-1", admin=False):
    return Principal(user={"user_id": uid, "is_admin": admin}, via="session")


def _request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))


class _Rec:
    """Recording fake service."""
    def __init__(self, snap):
        self.snap = snap
        self.calls = []

    def status(self, mid):
        self.calls.append(("status", mid))
        return self.snap

    def advance(self, mid):
        self.calls.append(("advance", mid))
        return self.snap

    def cancel(self, mid):
        self.calls.append(("cancel", mid))
        return {"mission_id": mid}

    def start(self, nodes, ctx, owner_user_id=None, orchestration=None):
        self.calls.append(("start", owner_user_id))
        return self.snap


SNAP = {"mission_id": "m-1", "actor": {"user_id": "u-1"}, "state": "running"}


def test_owner_can_advance(monkeypatch):
    svc = _Rec(SNAP)
    monkeypatch.setattr(rm, "shared_mission_service", lambda st: svc)
    out = rm.v5_mission_advance("m-1", _request(), p=_principal("u-1"))
    assert out["mission_id"] == "m-1"
    assert ("advance", "m-1") in svc.calls


def test_non_owner_cannot_advance_and_no_mutation(monkeypatch):
    svc = _Rec(SNAP)
    monkeypatch.setattr(rm, "shared_mission_service", lambda st: svc)
    with pytest.raises(Exception) as ei:
        rm.v5_mission_advance("m-1", _request(), p=_principal("u-2"))
    assert getattr(ei.value, "status_code", None) == 404
    # advance must NOT have been called — ownership checked first
    assert ("advance", "m-1") not in svc.calls
    assert ("status", "m-1") in svc.calls


def test_non_owner_cannot_get_or_cancel(monkeypatch):
    svc = _Rec(SNAP)
    monkeypatch.setattr(rm, "shared_mission_service", lambda st: svc)
    for fn in (rm.v5_mission_status, rm.v5_mission_cancel):
        with pytest.raises(Exception) as ei:
            fn("m-1", _request(), p=_principal("u-2"))
        assert getattr(ei.value, "status_code", None) == 404
    assert ("cancel", "m-1") not in svc.calls


def test_admin_bypasses_ownership(monkeypatch):
    svc = _Rec(SNAP)
    monkeypatch.setattr(rm, "shared_mission_service", lambda st: svc)
    rm.v5_mission_advance("m-1", _request(), p=_principal("u-9", admin=True))
    assert ("advance", "m-1") in svc.calls


def test_start_passes_owner_user_id(monkeypatch):
    svc = _Rec(SNAP)
    monkeypatch.setattr(rm, "shared_mission_service", lambda st: svc)
    body = rm.MissionStartIn(nodes=[rm.MissionNodeIn(id="a")],
                             mission_id="m-1")
    rm.v5_mission_start(body, _request(), p=_principal("u-1"))
    assert ("start", "u-1") in svc.calls
    # admin passes None (service-level bypass)
    rm.v5_mission_start(body, _request(), p=_principal("u-9", admin=True))
    assert ("start", None) in svc.calls

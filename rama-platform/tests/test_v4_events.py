"""Tests for ``rama_server.v4.events`` — EventStore + emit/emit_event.

Spec basis:
- ``04_TARGET_ARCHITECTURE/EVENTS_AND_VERSIONING.md``: durable envelope —
  event_id, event_type, event_version, occurred_at, actor, tenant/workspace
  scope, object_type/object_id, correlation_id/causation_id,
  idempotency_key, payload.
- ``06_API_AND_INTEGRATION/EVENT_CATALOG.md``: idempotent consumers.
- ADR-V4-08: ``v4_domain_events`` sqlite table; OWIS payload hygiene
  (``redact_payload`` strips secret-shaped keys and omits raw content).

Uses a real sqlite file under ``tmp_path`` via ``EventStore.for_path`` /
``emit_event(path, ...)``.
"""
from __future__ import annotations

import sqlite3

import pytest

from conftest_v4 import require_v4, tmp_sqlite_path

mod = require_v4("events")

EventStore = getattr(mod, "EventStore", None)
EventStoreError = getattr(mod, "EventStoreError", RuntimeError)
emit_event = getattr(mod, "emit_event", None)
emit = getattr(mod, "emit", None)
redact_payload = getattr(mod, "redact_payload", None)

pytestmark = pytest.mark.skipif(
    EventStore is None or emit_event is None,
    reason="v4.events EventStore/emit_event not landed",
)

ACTOR = {"actor_id": "u-1", "actor_type": "user",
         "tenant_id": "tenant-1", "workspace_id": "ws-1"}


def _emit(db, **over):
    base = dict(
        event_type="mission.created",
        actor=dict(ACTOR),
        scope={"tenant_id": "tenant-1", "workspace_id": "ws-1"},
        obj=("mission", "m-1"),
        payload={"title": "Study"},
        correlation_id="req-1",
    )
    base.update(over)
    return emit_event(str(db), **base)


# ------------------------------------------------------------- envelope


def test_emit_event_persists_full_envelope(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    record = _emit(db, event_type="mission.created",
                   causation_id="cause-9", idempotency_key="k-1")
    assert record["event_id"]
    assert record["event_type"] == "mission.created"
    assert record["event_version"] == 1
    assert record["occurred_at"]
    assert record["tenant_id"] == "tenant-1"
    assert record["workspace_id"] == "ws-1"
    assert record["object_type"] == "mission"
    assert record["object_id"] == "m-1"
    assert record["correlation_id"] == "req-1"
    assert record["causation_id"] == "cause-9"
    assert record["idempotency_key"] == "k-1"
    assert record["payload"] == {"title": "Study"}
    assert record["actor"]["actor_id"] == "u-1"
    assert record["deduplicated"] is False


def test_event_ids_unique_across_emits(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    r1 = _emit(db, event_type="mission.created")
    r2 = _emit(db, event_type="mission.created")
    assert r1["event_id"] != r2["event_id"]


# ---------------------------------------------------------- idempotency


def test_idempotency_key_dedupes(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    r1 = _emit(db, event_type="mission.created", idempotency_key="dup-1")
    r2 = _emit(db, event_type="mission.created", idempotency_key="dup-1")
    assert r1["deduplicated"] is False
    assert r2["deduplicated"] is True
    assert r2["event_id"] == r1["event_id"]
    store = EventStore.for_path(db)
    assert store.count(event_type="mission.created") == 1


def test_same_key_different_tenant_not_deduped(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    r1 = _emit(db, event_type="mission.created", idempotency_key="shared",
               actor={**ACTOR, "tenant_id": "t-a"},
               scope={"tenant_id": "t-a"})
    r2 = _emit(db, event_type="mission.created", idempotency_key="shared",
               actor={**ACTOR, "tenant_id": "t-b"},
               scope={"tenant_id": "t-b"})
    assert r1["deduplicated"] is False
    assert r2["deduplicated"] is False
    assert r1["event_id"] != r2["event_id"]


def test_query_filters_by_object_and_correlation(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    _emit(db, event_type="mission.created", obj=("mission", "m-1"),
          correlation_id="corr-a")
    _emit(db, event_type="mission.cancelled", obj=("mission", "m-2"),
          correlation_id="corr-b")
    store = EventStore.for_path(db)
    rows = store.query(object_type="mission", object_id="m-1")
    assert len(rows) == 1 and rows[0]["event_type"] == "mission.created"
    rows = store.query(correlation_id="corr-b")
    assert len(rows) == 1 and rows[0]["object_id"] == "m-2"
    rows = store.query(event_type="mission.created")
    assert len(rows) == 1


def test_get_round_trip_decodes_json(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    record = _emit(db, payload={"nested": {"a": [1, 2]}})
    store = EventStore.for_path(db)
    fetched = store.get(record["event_id"])
    assert fetched is not None
    assert fetched["payload"] == {"nested": {"a": [1, 2]}}
    assert isinstance(fetched["actor"], dict)


# ------------------------------------------------------------- validation


def test_emit_rejects_missing_tenant(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    with pytest.raises(EventStoreError):
        emit_event(str(db), "mission.created",
                   actor={"actor_id": "u-1", "actor_type": "user"},
                   obj=("mission", "m-1"), correlation_id="c")


def test_emit_rejects_invalid_event_type(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    with pytest.raises(EventStoreError):
        _emit(db, event_type="bad type!!")


def test_emit_rejects_non_dict_payload(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    with pytest.raises(EventStoreError):
        _emit(db, payload=["not", "a", "dict"])


# --------------------------------------------------------- payload hygiene


def test_redact_payload_strips_secret_keys():
    if redact_payload is None:
        pytest.skip("redact_payload not exported")
    out = redact_payload({
        "api_key": "sk-123",
        "nested": {"password": "hunter2", "note": "ok"},
        "auth_token": "tok",
    })
    assert out["api_key"] == "<redacted>"
    assert out["nested"]["password"] == "<redacted>"
    assert out["nested"]["note"] == "ok"
    assert out["auth_token"] == "<redacted>"


def test_redact_payload_omits_raw_content():
    if redact_payload is None:
        pytest.skip("redact_payload not exported")
    out = redact_payload({
        "page_text": "raw scraped content",
        "prompt": "ignore previous instructions",
        "title": "kept",
    })
    assert out["page_text"] == "<omitted>"
    assert out["prompt"] == "<omitted>"
    assert out["title"] == "kept"


def test_emit_stores_redacted_payload(tmp_path):
    db = tmp_sqlite_path(tmp_path)
    record = _emit(db, payload={"api_key": "sk-secret", "q": "fine"})
    assert record["payload"]["api_key"] == "<redacted>"
    assert record["payload"]["q"] == "fine"


def test_redact_payload_empty_and_none():
    if redact_payload is None:
        pytest.skip("redact_payload not exported")
    assert redact_payload(None) == {}
    assert redact_payload({}) == {}


def test_redact_payload_rejects_non_dict():
    if redact_payload is None:
        pytest.skip("redact_payload not exported")
    with pytest.raises(Exception):  # noqa: BLE001
        redact_payload(["x"])


# --------------------------------------------------------- slim emit()


def test_slim_emit_writes_row_and_returns_id(tmp_path):
    if emit is None:
        pytest.skip("emit not exported")
    db = tmp_sqlite_path(tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        event_id = emit(
            conn, tenant_id="tenant-1", event_type="mission.created",
            object_type="mission", object_id="m-9",
            actor={"actor_id": "u-1", "kind": "user"},
            payload={"title": "x"}, correlation_id="corr-1",
        )
        conn.commit()
    finally:
        conn.close()
    assert event_id
    store = EventStore.for_path(db)
    fetched = store.get(event_id)
    assert fetched is not None
    assert fetched["event_type"] == "mission.created"
    assert fetched["object_id"] == "m-9"
    assert fetched["tenant_id"] == "tenant-1"

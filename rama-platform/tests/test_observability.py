"""Tests for rama_server.observability: structured logs, request metrics,
token accounting, and app wiring."""
from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from rama_server import observability
from conftest import app_factory, client, sse_events  # noqa: F401


@pytest.fixture(autouse=True)
def _clean_observability():
    observability.reset()
    yield
    observability.reset()


def test_emit_produces_structured_json():
    import io
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("rama.observability")
    logger.addHandler(handler)
    try:
        observability.emit("warning", "test.event2", path="/api/x", nested={"a": 1})
    finally:
        logger.removeHandler(handler)
    line = stream.getvalue().strip().splitlines()[-1]
    payload = json.loads(line)
    assert payload["event"] == "test.event2"
    assert payload["level"] == "warning"
    assert payload["path"] == "/api/x"
    assert payload["nested"] == {"a": 1}
    assert "ts" in payload


def test_emit_redacts_sensitive_fields():
    import io
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("rama.observability")
    logger.addHandler(handler)
    logger = logging.getLogger("rama.observability")
    logger.setLevel(logging.DEBUG)
    try:
        observability.emit(
            "info", "auth.login",
            username="alice",
            password="hunter2",
            api_key="sk-live-123",
            authorization="Bearer abc",
            session_token="tok_zzz",
            csrf_token="csrf-xyz-999",
            nested={"client_secret": "shh", "ok": "fine"},
        )
    finally:
        logger.removeHandler(handler)
    raw = stream.getvalue()
    payload = json.loads(raw.strip().splitlines()[-1])
    for key in ("password", "api_key", "authorization", "session_token", "csrf_token"):
        assert payload[key] == "<redacted>", key
    assert payload["nested"]["client_secret"] == "<redacted>"
    assert payload["nested"]["ok"] == "fine"
    assert payload["username"] == "alice"
    # raw secrets must not appear anywhere in the serialized line
    for secret in ("hunter2", "sk-live-123", "Bearer abc", "tok_zzz",
                   "csrf-xyz-999", "shh"):
        assert secret not in raw


def test_emit_never_raises_on_bad_fields():
    class Boom:
        def __str__(self):
            raise RuntimeError("boom")

    observability.emit("info", "test.bad", weird=Boom())


# ---- middleware -------------------------------------------------------------
def _tiny_app() -> Starlette:
    async def ping(request):
        return JSONResponse({"ok": True})

    async def fail(request):
        return PlainTextResponse("nope", status_code=503)

    async def asset(request):
        return PlainTextResponse("body")

    return Starlette(routes=[
        Route("/api/ping", ping),
        Route("/api/fail", fail),
        Route("/static/app.js", asset),
    ])


def test_middleware_records_requests():
    app = observability.RequestMetricsMiddleware(_tiny_app())
    with TestClient(app) as tc:
        r = tc.get("/api/ping")
        assert r.status_code == 200
        r2 = tc.get("/api/fail")
        assert r2.status_code == 503
        tc.get("/static/app.js")  # non-api path: not recorded

    snap = observability.snapshot()
    assert set(snap) == {"requests", "totals", "tokens"}
    requests = snap["requests"]
    paths = [e["path"] for e in requests]
    assert "/api/ping" in paths and "/api/fail" in paths
    assert "/static/app.js" not in paths
    ping = next(e for e in requests if e["path"] == "/api/ping")
    assert ping["method"] == "GET" and ping["status"] == 200
    assert ping["duration_ms"] >= 0 and ping["request_id"]
    fail = next(e for e in requests if e["path"] == "/api/fail")
    assert fail["status"] == 503

    totals = snap["totals"]
    assert totals["count"] == 2
    assert totals["errors"] == 1
    assert totals["avg_ms"] >= 0


def test_middleware_sets_request_id_contextvar():
    seen = {}

    async def probe(request):
        seen["rid"] = observability.current_request_id()
        return JSONResponse({"ok": True})

    inner = Starlette(routes=[Route("/api/x", probe)])
    mw = observability.RequestMetricsMiddleware(inner)
    with TestClient(mw) as tc:
        tc.get("/api/x")
    assert seen["rid"]
    assert observability.snapshot()["requests"][0]["request_id"] == seen["rid"]


# ---- token ledger -----------------------------------------------------------
def test_record_tokens_math():
    observability.record_tokens(user_id="u1", prompt_tokens=100, completion_tokens=40)
    observability.record_tokens(user_id="u1", prompt_tokens=50, completion_tokens=10)
    observability.record_tokens(prompt_tokens=7, completion_tokens=3)  # anonymous

    snap = observability.snapshot()
    tokens = snap["tokens"]
    assert tokens["totals"] == {"requests": 3, "prompt_tokens": 157,
                              "completion_tokens": 53}
    assert tokens["per_user"]["u1"] == {"requests": 2, "prompt_tokens": 150,
                                       "completion_tokens": 50}
    assert tokens["per_user"]["anonymous"]["prompt_tokens"] == 7
    assert len(tokens["recent"]) == 3
    assert tokens["recent"][0]["request_id"] is None or isinstance(
        tokens["recent"][0]["request_id"], str)


def test_record_tokens_never_raises():
    observability.record_tokens(prompt_tokens=None, completion_tokens="bad")  # type: ignore[arg-type]
    # invalid values are dropped inside the ledger, not raised
    assert observability.snapshot()["tokens"]["totals"]["requests"] == 0


# ---- app wiring --------------------------------------------------------------
def test_app_middleware_records_health(client):  # noqa: F811 - fixture
    client.get("/api/health")
    snap = observability.snapshot()
    assert any(e["path"] == "/api/health" for e in snap["requests"])


def test_chat_stream_records_token_usage(app_factory):  # noqa: F811 - fixture
    with TestClient(app_factory(guest_chat=True)) as c:
        r = c.post("/api/chat/stream", json={"question": "hello there"})
        assert r.status_code == 200, r.text
        done = next(e for e in sse_events(r.text) if e["type"] == "done")
        tel = done.get("telemetry") or {}
        expected_prompt = int(tel.get("est_prompt_tokens") or 0)
        expected_completion = int(tel.get("est_output_tokens") or 0)

    snap = observability.snapshot()
    totals = snap["tokens"]["totals"]
    assert totals["requests"] >= 1
    assert totals["prompt_tokens"] >= expected_prompt
    assert totals["completion_tokens"] >= expected_completion
    # the chat request itself was also timed by the middleware
    assert any(e["path"] == "/api/chat/stream" for e in snap["requests"])

"""FUB-01 — chat end-to-end verification (Journey B).

Real HTTP through ``fastapi.testclient.TestClient`` against a real
``create_app`` instance: register → ``POST /api/chat/stream`` (SSE) →
``AnswerPipeline.run`` → ``ModelManager.stream`` → backend → persist →
``POST /api/chat/{request_id}/cancel``.

Model backend honesty note: the test config uses ``model.backend = "echo"``
(same as ``conftest.make_settings`` / ``test_v5_e2e_journeys``). Echo is a
*deterministic development backend* — it exercises the REAL pipeline
(parse → plan → retrieve → stream → eval → persist → SSE framing) but emits
templated tokens, not neural output. These tests assert SSE *structure*,
routing, persistence, and cancellation — never answer quality.

ProviderGateway coverage (``v5.provider_gateway`` flag):
- flag OFF (default): ``app.state.v5_gateway is None`` and
  ``pipeline.gateway is None`` → generation streams directly through
  ``ModelManager.stream``.
- flag ON (``v5.resource_contracts_v1`` + ``v5.provider_gateway_v1`` in
  config): ``app.state.v5_gateway`` is a real ``ProviderGateway`` wrapping a
  ``ModelManagerGatewayAdapter``; the pipeline's ``(self.gateway or
  self.models)`` call sites route chat through it. A spy adapter proves the
  gateway path was actually taken (not just wired).
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import PASSWORD, register, sse_events


def _settings(tmp_path: Path, *, v5: dict | None = None):
    """conftest.make_settings + optional ``v5`` config section (flag tests)."""
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]}}
    if v5:
        cfg["v5"] = v5
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def client(tmp_path):
    """Default app: echo backend, v5.provider_gateway OFF (direct path)."""
    with TestClient(create_app(_settings(tmp_path), frontend_dist=tmp_path / "nodist")) as c:
        yield c


@pytest.fixture
def gw_client(tmp_path):
    """App with v5.provider_gateway ON → ProviderGateway wraps ModelManager."""
    v5 = {"resource_contracts_v1": True, "provider_gateway_v1": True}
    with TestClient(create_app(_settings(tmp_path, v5=v5),
                               frontend_dist=tmp_path / "nodist")) as c:
        yield c


def _chat_stream(u, question: str, **extra) -> list[dict]:
    r = u.req("POST", "/api/chat/stream", json={"question": question, **extra})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return sse_events(r.text)


def _assert_chat_journey(events: list[dict], question: str) -> str:
    """Shared SSE + persistence assertions; returns conversation_id."""
    types = [e["type"] for e in events]
    assert types[0] == "start", types
    assert "plan" in types and "sources" in types
    assert "token" in types, f"no token events in {types}"
    assert "done" in types, types
    done = next(e for e in events if e["type"] == "done")
    assert isinstance(done.get("answer"), str) and done["answer"]
    assert done.get("error") in (None, "")
    saved = events[-1]
    assert saved["type"] == "saved", types
    conv_id = saved["conversation_id"]
    assert conv_id
    return conv_id


# ---------------------------------------------------------------------------
# 1. Flag OFF — direct ModelManager path end-to-end
# ---------------------------------------------------------------------------

def test_fub01_flag_off_direct_chat_stream(client):
    app = client.app
    # flag OFF → no gateway anywhere in the chat path
    assert app.state.v5_gateway is None
    assert app.state.pipeline.gateway is None

    u = register(client, "fub01_direct")
    events = _chat_stream(u, "What is the capital of Nepal?")
    conv_id = _assert_chat_journey(events, "capital")

    # conversation persisted with user+assistant pair
    conv = u.req("GET", f"/api/conversations/{conv_id}")
    assert conv.status_code == 200
    msgs = conv.json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["text"] == "What is the capital of Nepal?"
    assert msgs[1]["text"]  # echo answer, non-empty


# ---------------------------------------------------------------------------
# 2. Flag ON — ProviderGateway path end-to-end (spy proves real routing)
# ---------------------------------------------------------------------------

class _SpyAdapter:
    """Wraps the real ModelManagerGatewayAdapter; counts gateway invocations."""

    def __init__(self, inner):
        self.inner = inner
        self.name = "local-daemon"
        self.stream_calls = 0
        self.embed_calls = 0

    async def stream(self, messages, params=None, cancel=None):
        self.stream_calls += 1
        async for chunk in self.inner.stream(messages, params, cancel):
            yield chunk

    async def embed(self, texts):
        self.embed_calls += 1
        return await self.inner.embed(texts)

    async def complete(self, messages, params=None):
        return await self.inner.complete(messages, params)


def test_fub01_flag_on_provider_gateway_chat(gw_client):
    app = gw_client.app
    gw = app.state.v5_gateway
    # flag ON → real ProviderGateway wired into the pipeline
    assert gw is not None, "v5.provider_gateway flag ON must build a gateway"
    assert app.state.pipeline.gateway is gw
    assert "local-daemon" in gw.adapters

    spy = _SpyAdapter(gw.adapters["local-daemon"])
    gw.adapters["local-daemon"] = spy

    u = register(gw_client, "fub01_gw")
    events = _chat_stream(u, "Tell me a short fact about Kathmandu.")
    conv_id = _assert_chat_journey(events, "Kathmandu")

    # the gateway adapter actually served the generation stream
    assert spy.stream_calls >= 1, "chat did not route through ProviderGateway"

    # conversation persisted identically on the gateway path
    conv = u.req("GET", f"/api/conversations/{conv_id}")
    assert conv.status_code == 200
    assert [m["role"] for m in conv.json()["messages"]] == ["user", "assistant"]


def test_fub01_flag_on_gateway_flag_state_reported(gw_client):
    """Sanity: the flags endpoint agrees the gateway flag is effectively ON."""
    u = register(gw_client, "fub01_flags")
    r = u.req("GET", "/api/v5/flags")
    assert r.status_code == 200
    flags = r.json()["flags"]
    assert flags["v5.provider_gateway"]["enabled"] is True
    assert flags["v5.resource_contracts"]["enabled"] is True


# ---------------------------------------------------------------------------
# 3. Cancel endpoint mid-stream
# ---------------------------------------------------------------------------

class _SlowBackend:
    """Deterministic slow chat backend — same contract as EchoBackend but
    yields fixed chunks with a delay so cancellation lands mid-stream."""

    name = "slow-echo"
    supports_embeddings = False

    def __init__(self, delay: float = 0.05, chunks: int = 60):
        self.delay = delay
        self.chunks = chunks

    async def stream(self, messages, params, cancel):
        for i in range(self.chunks):
            if cancel.is_set():
                return
            yield f"tok{i} "
            await asyncio.sleep(self.delay)

    async def embed(self, texts):
        return None

    def info(self):
        return {"backend": self.name, "model": "slow-echo", "loaded": True}

    async def close(self):
        pass


def test_fub01_cancel_mid_stream(tmp_path):
    """POST /api/chat/{request_id}/cancel stops generation mid-stream.

    Runs a REAL uvicorn server on localhost: ``fastapi.testclient.TestClient``
    and ``httpx.ASGITransport`` both buffer the entire SSE body before
    delivering it, so a mid-stream cancel is impossible through them. A live
    socket gives a genuine in-flight window: the slow swapped-in backend
    streams for ~3s and cancel lands after the ``start`` event.
    """
    import socket
    import threading

    import httpx
    import uvicorn

    app = create_app(_settings(tmp_path), frontend_dist=tmp_path / "nodist")

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                           log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                if httpx.get(f"{base}/api/auth/config", timeout=1).status_code == 200:
                    break
            except Exception:  # noqa: BLE001 - server still booting
                pass
            time.sleep(0.1)
        else:
            pytest.fail("test server did not start within 30s")

        # slow deterministic backend so the stream is genuinely in-flight
        app.state.models.backend = _SlowBackend(delay=0.05, chunks=60)

        with httpx.Client(base_url=base, timeout=30) as hc:
            r = hc.post("/api/auth/register", json={
                "first_name": "T", "last_name": "U", "username": "fub01_cancel",
                "email": "fub01_cancel@example.com", "password": PASSWORD,
                "confirm_password": PASSWORD})
            assert r.status_code == 200, r.text
            csrf = r.json()["csrf_token"]

            events: list[dict] = []
            request_id = None
            with hc.stream("POST", "/api/chat/stream",
                           json={"question": "cancel me mid answer please"},
                           headers={"X-CSRF-Token": csrf}) as resp:
                assert resp.status_code == 200, resp.read()[:400]
                assert resp.headers["content-type"].startswith("text/event-stream")
                for line in resp.iter_lines():
                    line = line.strip()
                    if not line.startswith("data: "):
                        continue
                    ev = json.loads(line[6:])
                    events.append(ev)
                    if ev["type"] == "start":
                        request_id = ev["request_id"]
                        # stream is registered server-side now — cancel it
                        rc = hc.post(f"/api/chat/{request_id}/cancel",
                                     headers={"X-CSRF-Token": csrf})
                        assert rc.status_code == 200, rc.text
                        assert rc.json()["cancelled"] == request_id

            assert request_id, "never saw the start event"
            types = [e["type"] for e in events]
            assert "done" in types, f"stream ended without done: {types}"
            done = next(e for e in events if e["type"] == "done")
            assert done.get("cancelled") is True, done
            # partial answer may still persist (documented behaviour)
            saved = [e for e in events if e["type"] == "saved"]
            if saved and saved[-1].get("conversation_id"):
                conv = hc.get(f"/api/conversations/{saved[-1]['conversation_id']}")
                assert conv.status_code == 200
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_fub01_cancel_unknown_request_404(client):
    u = register(client, "fub01_cancel404")
    r = u.req("POST", "/api/chat/nonexistent/cancel")
    # cancel is deliberately idempotent (60b65db5): unknown/already-finished
    # ids return 200 {"active": false} rather than 404.
    assert r.status_code == 200
    assert r.json()["active"] is False
    u2 = register(client, "fub01_cancel404b")
    r2 = u2.req("POST", "/api/chat/nonexistent/cancel")
    assert r2.status_code == 200
    assert r2.json()["active"] is False

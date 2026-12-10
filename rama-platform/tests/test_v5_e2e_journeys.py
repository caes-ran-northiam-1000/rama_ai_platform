"""WP-11 — V5 E2E journey tests over the frontend-facing HTTP surface.

These are *journey* tests: real HTTP through ``fastapi.testclient.TestClient``
against a real ``create_app`` instance — no mocked pipeline, no unit-level
stubs. State (users, conversations, knowledge index, sydney jobs) lives under
``tmp_path`` per app instance, so journeys are isolated and repeatable.

Model backend honesty note: the test config uses ``model.backend = "echo"``
(conftest.make_settings), so generation paths exercise the REAL pipeline
(parse → plan → retrieve → generate → eval → persist) but the token stream is
the deterministic echo backend, not a neural model. Journeys assert response
*structure* (SSE event ordering, citation shape, persistence), never answer
quality. A live-daemon journey is included but skipped unless
``RAMA_E2E_BASE_URL`` points at a running deployment.

Flag posture covered here:
- ``v4_core_v1`` / ``owis_v1`` OFF (defaults): ``/api/v4/*`` surfaces 404 while
  v1/v3 chat + knowledge journeys keep working unchanged.
- ``sydney_jobs_v1`` OFF (default config): document upload ingests inline and
  ``GET /api/sydney/jobs`` 404s; ON: upload returns ``job_id`` and the durable
  worker pool drives the document to ``ready``.
- V5 flag surface (``/api/v5/flags*``) exists and reports all flags OFF by
  default — additive, auth-gated, no behaviour change when off.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import PASSWORD, register, sse_events

FACT = ("The Kathmandu valley water authority maintains seventeen reservoirs and the "
        "largest one is the Sundarijal reservoir which supplies the northern districts.")


# ---------------------------------------------------------------------------
# settings / app builders
# ---------------------------------------------------------------------------

def _settings(tmp_path: Path, *, sydney: dict | None = None, v4: bool = False,
              owis: bool = False, v5: dict | None = None):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]}}
    if sydney:
        cfg["sydney"] = sydney
    if v4:
        cfg["v4"] = {"v4_core_v1": True}
    if owis:
        cfg["owis"] = {"owis_v1": True}
    if v5:
        cfg["v5"] = v5
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _app(tmp_path: Path, **kw):
    return create_app(_settings(tmp_path, **kw), frontend_dist=tmp_path / "nodist")


@pytest.fixture
def client(tmp_path):
    """Default app: echo backend, all sydney/v4/owis/v5 flags OFF."""
    with TestClient(_app(tmp_path)) as c:
        yield c


@pytest.fixture
def jobs_client(tmp_path):
    """App with only ``sydney_jobs_v1`` enabled (durable ingest jobs)."""
    with TestClient(_app(tmp_path, sydney={"sydney_jobs_v1": True})) as c:
        yield c


# ---------------------------------------------------------------------------
# shared journey helpers
# ---------------------------------------------------------------------------

def _login(client: TestClient, username: str) -> dict:
    client.cookies.clear()  # avoid duplicate rama_session entries in the jar
    r = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["csrf_token"]
    return body


def _collection(u, name="Journey") -> str:
    r = u.req("POST", "/api/knowledge/collections", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _upload(u, cid: str, filename: str, data: bytes) -> dict:
    r = u.req("POST", f"/api/knowledge/collections/{cid}/documents",
              files={"file": (filename, data)})
    assert r.status_code == 202, r.text
    return r.json()


def _wait_document(u, doc_id: str, want: set[str], timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    doc = {}
    while time.time() < deadline:
        r = u.req("GET", f"/api/knowledge/documents/{doc_id}")
        assert r.status_code == 200, r.text
        doc = r.json()
        if doc.get("status") in want:
            return doc
        time.sleep(0.1)
    raise AssertionError(f"document {doc_id} never reached {want}: {doc}")


def _chat_stream(u, question: str, **extra) -> list[dict]:
    r = u.req("POST", "/api/chat/stream", json={"question": question, **extra})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return sse_events(r.text)


# ---------------------------------------------------------------------------
# Journey 1 — auth lifecycle: register → session → me → logout → re-login
# ---------------------------------------------------------------------------

def test_journey_auth_session_lifecycle(client):
    # unauthenticated probes
    assert client.get("/api/auth/me").json() == {"user": None, "csrf_token": None}
    assert client.get("/api/auth/config").status_code == 200

    u = register(client, "journey_auth")
    assert u.data["username"] == "journey_auth"

    # authenticated /me via the session cookie
    me = u.req("GET", "/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["user_id"] == u.data["user_id"]
    assert me.json()["via"] == "session"

    # v3 session/profile mirrors the same principal
    sess = u.req("GET", "/api/v3/account/session")
    assert sess.status_code == 200 and sess.json()["user"]["user_id"] == u.data["user_id"]
    prof = u.req("GET", "/api/v3/account/profile")
    assert prof.status_code == 200 and prof.json()["username"] == "journey_auth"

    # logout kills the session server-side
    assert u.req("POST", "/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").json()["user"] is None
    # stale cookie no longer authenticates
    assert u.req("GET", "/api/auth/me").json()["user"] is None

    # credentials still work — fresh session, same account
    body = _login(client, "journey_auth")
    cookie = client.cookies.get("rama_session")
    assert cookie
    u2 = type(u)(client, "journey_auth", body["csrf_token"], cookie, body["user"])
    assert u2.req("GET", "/api/auth/me").json()["user"]["user_id"] == u.data["user_id"]


# ---------------------------------------------------------------------------
# Journey 2 — v3 workbench surface: thread → message → messages → threads
# ---------------------------------------------------------------------------

def test_journey_v3_thread_message_roundtrip(client):
    u = register(client, "journey_v3")

    r = u.req("POST", "/api/v3/chat/threads", json={"title": "E2E thread"})
    assert r.status_code == 200, r.text
    thread = r.json()
    cid = thread["conversation_id"]
    assert cid and thread["title"] == "E2E thread"

    # send a message through the real pipeline (echo backend — structure only)
    r = u.req("POST", f"/api/v3/chat/threads/{cid}/messages",
              json={"question": "What is the capital of Nepal?", "save": True})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["run_id"] and isinstance(run["answer"], str) and run["answer"]
    assert "citations" in run and "evidence_spans" in run and "timings" in run

    # message persisted server-side and visible via the messages endpoint
    msgs = u.req("GET", f"/api/v3/chat/threads/{cid}/messages")
    assert msgs.status_code == 200
    roles = [m["role"] for m in msgs.json()]
    assert roles == ["user", "assistant"]
    assert msgs.json()[0]["text"] == "What is the capital of Nepal?"

    # thread list reflects the conversation
    threads = u.req("GET", "/api/v3/chat/threads")
    assert any(t["conversation_id"] == cid for t in threads.json())

    # thread detail carries messages inline
    detail = u.req("GET", f"/api/v3/chat/threads/{cid}")
    assert detail.status_code == 200
    assert len(detail.json()["messages"]) == 2

    # v3 logout + session continuity
    assert u.req("POST", "/api/v3/account/logout").status_code == 200
    assert client.get("/api/v3/account/session").json()["user"] is None


# ---------------------------------------------------------------------------
# Journey 3 — streaming chat: SSE contract → conversation persistence → follow-up
# ---------------------------------------------------------------------------

def test_journey_chat_stream_sse_and_persistence(client):
    u = register(client, "journey_stream")

    events = _chat_stream(u, "Tell me a short fact about Kathmandu.")
    types = [e["type"] for e in events]
    assert types[0] == "start"
    assert "plan" in types and "sources" in types and "done" in types
    assert types[-1] == "saved"

    start = events[0]
    assert start["request_id"]
    done = next(e for e in events if e["type"] == "done")
    assert isinstance(done.get("answer"), str) and done["answer"]
    # evaluation/grounding checks were deliberately removed from the done
    # event (pure overhead); timings remains.
    assert "timings" in done
    saved = events[-1]
    conv_id = saved["conversation_id"]
    assert conv_id

    # conversation persisted with a user+assistant pair
    conv = u.req("GET", f"/api/conversations/{conv_id}")
    assert conv.status_code == 200
    assert [m["role"] for m in conv.json()["messages"]] == ["user", "assistant"]

    # follow-up turn on the same conversation grows the tree
    events2 = _chat_stream(u, "And what about the Bagmati river?",
                           conversation_id=conv_id)
    assert events2[-1]["type"] == "saved"
    assert events2[-1]["conversation_id"] == conv_id
    conv2 = u.req("GET", f"/api/conversations/{conv_id}").json()
    assert len(conv2["messages"]) == 4

    # conversation search finds it
    hits = u.req("GET", "/api/conversations/search", params={"q": "Kathmandu"})
    assert any(c["id"] == conv_id for c in hits.json())

    # rename + delete round-trip
    r = u.req("PATCH", f"/api/conversations/{conv_id}", json={"title": "Renamed"})
    assert r.status_code == 200 and r.json().get("title") == "Renamed"
    assert u.req("DELETE", f"/api/conversations/{conv_id}").status_code == 200
    assert u.req("GET", f"/api/conversations/{conv_id}").status_code == 404


# ---------------------------------------------------------------------------
# Journey 4 — knowledge: collection → upload → ingest → search → cleanup
# ---------------------------------------------------------------------------

def test_journey_knowledge_collection_document_search(client):
    u = register(client, "journey_knowledge")

    cid = _collection(u, "Journey docs")
    assert cid in {c["collection_id"] for c in u.req("GET", "/api/knowledge/collections").json()}

    doc = _upload(u, cid, "reservoirs.txt", FACT.encode())
    doc_id = doc["document_id"]
    # inline ingest path (sydney_jobs_v1 OFF): poll until terminal status
    final = _wait_document(u, doc_id, {"ready", "failed"})
    assert final["status"] == "ready", final

    # search surfaces the uploaded document through the real retriever
    r = u.req("POST", "/api/knowledge/search",
              json={"query": "Sundarijal reservoir northern districts"})
    assert r.status_code == 200
    results = r.json()["results"]
    assert results and results[0]["document_name"] == "reservoirs.txt"

    # document detail + preview endpoints
    d = u.req("GET", f"/api/knowledge/documents/{doc_id}")
    assert d.status_code == 200 and d.json()["status"] == "ready"
    pv = u.req("GET", f"/api/knowledge/documents/{doc_id}/preview")
    assert pv.status_code == 200 and "Sundarijal" in pv.json()["text"]

    # v3 jobs view of the same document (status mirror, flag-independent)
    j = u.req("GET", f"/api/v3/knowledge/jobs/{doc_id}")
    assert j.status_code == 200 and j.json()["status"] == "ready"

    # collection-scoped document list + cleanup
    docs = u.req("GET", f"/api/knowledge/collections/{cid}/documents")
    assert any(d["document_id"] == doc_id for d in docs.json())
    assert u.req("DELETE", f"/api/knowledge/documents/{doc_id}").status_code == 200
    assert u.req("DELETE", f"/api/knowledge/collections/{cid}").status_code == 200


# ---------------------------------------------------------------------------
# Journey 5 — durable jobs: sydney_jobs_v1 ON → queued ingest → job status
# ---------------------------------------------------------------------------

def test_journey_sydney_jobs_durable_ingest(jobs_client):
    u = register(jobs_client, "journey_jobs")  # first user = admin

    cid = _collection(u, "Jobs docs")
    up = _upload(u, cid, "jobdoc.txt", FACT.encode())
    doc_id = up["document_id"]

    # durable path: upload hands off to the job runtime instead of inline ingest
    assert up.get("job_id"), up
    assert up.get("ingest_status") == "queued" or up.get("ingestion") == "queued"

    # admin job-status endpoint lists the runtime (flag ON)
    st = u.req("GET", "/api/sydney/jobs")
    assert st.status_code == 200, st.text
    assert st.json()["enabled"] is True
    job_ids = {j["job_id"] for j in st.json()["jobs"]}
    assert up["job_id"] in job_ids

    # worker pool drives the document to ready; job reaches a terminal state
    final = _wait_document(u, doc_id, {"ready", "failed"})
    assert final["status"] == "ready", final
    st2 = u.req("GET", "/api/sydney/jobs").json()
    job = next(j for j in st2["jobs"] if j["job_id"] == up["job_id"])
    assert job["status"] in {"succeeded", "running"}  # may still be finalizing

    # cleanup
    assert u.req("DELETE", f"/api/knowledge/documents/{doc_id}").status_code == 200
    assert u.req("DELETE", f"/api/knowledge/collections/{cid}").status_code == 200


def test_journey_sydney_jobs_flag_off(client):
    """Flag OFF: /api/sydney/jobs must 404 and uploads stay on the inline path."""
    u = register(client, "journey_jobs_off")
    cid = _collection(u, "Off docs")
    up = _upload(u, cid, "off.txt", b"plain text body for inline ingest")
    assert "job_id" not in up  # no durable job hand-off
    assert _wait_document(u, up["document_id"], {"ready", "failed"})["status"] == "ready"
    # flag gate fires for admin and non-admin alike (surface does not exist)
    assert client.get("/api/sydney/jobs").status_code == 404
    assert u.req("GET", "/api/sydney/jobs").status_code == 404
    u.req("DELETE", f"/api/knowledge/collections/{cid}")


# ---------------------------------------------------------------------------
# Journey 6 — flag-off regression: V4/V5 surfaces absent, v1/v3 unaffected
# ---------------------------------------------------------------------------

V4_OFF_ROUTES = [
    ("GET", "/api/v4/health"),
    ("GET", "/api/v4/missions"),
    ("GET", "/api/v4/events"),
    ("POST", "/api/v4/web/search"),
    ("GET", "/api/v4/web/sources"),
]


def test_journey_v4_flag_off_surfaces_404(client):
    u = register(client, "journey_v4off")
    for method, url in V4_OFF_ROUTES:
        r = u.req(method, url, json={"query": "q"} if method == "POST" else None)
        assert r.status_code == 404, f"{method} {url} -> {r.status_code}: {r.text[:120]}"
    # anon callers also get 404 (flag gate precedes auth on v4 routers)
    for method, url in V4_OFF_ROUTES[:2]:
        r = client.request(method, url, json={} if method == "POST" else None)
        assert r.status_code == 404


def test_journey_v4_flag_off_does_not_break_v3(client):
    """With v4_core_v1 OFF the v3 frontend surface must be unchanged."""
    u = register(client, "journey_v3off")
    assert u.req("GET", "/api/v3/account/session").status_code == 200
    assert u.req("GET", "/api/v3/chat/threads").status_code == 200
    assert u.req("GET", "/api/v3/knowledge/collections").status_code == 200
    assert u.req("GET", "/api/v3/models/status").status_code == 200


def test_journey_v5_flags_surface(client):
    """V5 flag registry is exposed, auth-gated, and all-OFF by default."""
    # anonymous → 401 (require_user)
    assert client.get("/api/v5/flags").status_code == 401

    u = register(client, "journey_v5")
    r = u.req("GET", "/api/v5/flags")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schema_version"] == "v5.contracts/1"
    flags = body["flags"]
    assert flags, "flag registry must not be empty"
    assert all(v["enabled"] is False for v in flags.values())

    one = u.req("GET", "/api/v5/flags/v5.resource_contracts")
    assert one.status_code == 200 and one.json()["enabled"] is False
    assert u.req("GET", "/api/v5/flags/v5.bogus").status_code == 404

    # URN parse + resolve surface: parse works, resolve 404s for unknown URNs
    p = u.req("GET", "/api/v5/urn/parse", params={"urn": "rama://task/abc-1"})
    assert p.status_code == 200 and p.json()["type"] == "task"
    res = u.req("GET", "/api/v5/resources/resolve", params={"urn": "rama://task/abc-1"})
    assert res.status_code == 404  # nothing registered/resolvable yet


def test_journey_v5_flag_on_enables_flag_endpoint(tmp_path):
    """Sanity: enabling a v5 flag in config flips the reported state only."""
    with TestClient(_app(tmp_path, v5={"resource_contracts_v1": True})) as c:
        u = register(c, "journey_v5on")
        flags = u.req("GET", "/api/v5/flags").json()["flags"]
        assert flags["v5.resource_contracts"]["enabled"] is True
        assert flags["v5.resource_contracts"]["source"] == "config"
        # dependents remain off (dependency chain intact)
        assert flags["v5.universal_shell"]["enabled"] is False


# ---------------------------------------------------------------------------
# Journey 7 — multi-user isolation across the whole journey surface
# ---------------------------------------------------------------------------

def test_journey_cross_user_isolation(client):
    alice = register(client, "journey_alice")
    bob = register(client, "journey_bob")

    # alice builds conversation + knowledge; bob must not see either
    cid_col = _collection(alice, "Alice only")
    doc = _upload(alice, cid_col, "secret.txt", FACT.encode())
    _wait_document(alice, doc["document_id"], {"ready", "failed"})
    events = _chat_stream(alice, "private question about reservoirs",
                          collection_ids=[cid_col])
    conv_id = events[-1]["conversation_id"]

    assert bob.req("GET", f"/api/conversations/{conv_id}").status_code == 404
    assert bob.req("GET", f"/api/knowledge/collections/{cid_col}/documents").status_code == 404
    assert bob.req("GET", f"/api/knowledge/documents/{doc['document_id']}").status_code == 404
    assert all(c["collection_id"] != cid_col
               for c in bob.req("GET", "/api/knowledge/collections").json())
    # bob cannot post into alice's conversation
    r = bob.req("POST", "/api/chat/stream",
                json={"question": "hi", "conversation_id": conv_id})
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Journey 8 — live deployment (skipped unless a real server is provided)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not os.environ.get("RAMA_E2E_BASE_URL"),
                    reason="set RAMA_E2E_BASE_URL to run against a live deployment "
                           "(e.g. http://127.0.0.1:8798) with a real model daemon")
def test_journey_live_server_smoke():
    """Minimal live-server journey: auth config → register → chat → logout.

    Requires ``RAMA_E2E_BASE_URL`` and ``RAMA_E2E_USERNAME`` (unique per run).
    Exercises the real model path end-to-end when the daemon is up; the echo
    TestClient journeys above cover structure deterministically.
    """
    httpx = pytest.importorskip("httpx")
    base = os.environ["RAMA_E2E_BASE_URL"].rstrip("/")
    username = os.environ.get("RAMA_E2E_USERNAME", f"e2e_{int(time.time())}")
    password = os.environ.get("RAMA_E2E_PASSWORD", PASSWORD)

    with httpx.Client(base_url=base, timeout=120.0) as c:
        cfg = c.get("/api/auth/config")
        assert cfg.status_code == 200

        r = c.post("/api/auth/register", json={
            "first_name": "E2E", "last_name": "Live", "username": username,
            "email": f"{username}@example.com", "password": password,
            "confirm_password": password})
        if r.status_code == 403:  # registration closed on live deploys
            r = c.post("/api/auth/login",
                       json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        csrf = r.json()["csrf_token"]

        r = c.post("/api/chat/stream",
                   json={"question": "Say hello in one sentence.", "save": True},
                   headers={"X-CSRF-Token": csrf})
        assert r.status_code == 200, r.text
        events = sse_events(r.text)
        types = [e["type"] for e in events]
        assert "done" in types, types

        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        assert c.get("/api/auth/me").json()["user"] is None

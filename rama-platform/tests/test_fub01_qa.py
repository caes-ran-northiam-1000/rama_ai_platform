"""FUB-01 — independent adversarial QA/security verification (Agent G).

Scope: the three FUB-01 journeys against a REAL ``create_app`` +
``TestClient`` (echo model backend — structure/authz only, no model quality):

1. Unauthenticated access to ``/api/chat/stream``, ``/api/knowledge/*`` and
   ``/api/v5/*`` must be rejected (401, or 404 where a flag-gated surface
   legitimately does not exist).
2. Cross-user isolation: user B must not read user A's conversation,
   collection, document — nor any V5-owned resource (claims, context items,
   eng repos, intake sources, shelf notes).
3. Flag-off posture: with every V5 flag off the gated ``/api/v5/*``
   surfaces must 404 while V1/V3/V4 chat + knowledge keep working.
4. API-key scope enforcement: a ``chat``-scoped ``rk_`` key must not reach
   surfaces that require other scopes.

Tests assert the SECURE expected behaviour. Where the build violates it the
test FAILS — each failure is a confirmed defect recorded in
``docs/v5/FUB01_QA_REPORT.md``. Nothing here is mocked: real sqlite stores,
real routers, real auth dependencies.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.shelf_notes import ShelfNoteService

from conftest import PASSWORD, register

# Every Phase-1..8 V5 flag that has a live HTTP surface, switched ON.
# (config_key = flag tail + "_v1" per v5/flags.py FlagSpec.config_key.)
V5_ON = {
    "resource_contracts_v1": True,     # dependency root for several flags
    "universal_shell_v1": True,
    "structured_renderer_v1": True,
    "shelf_notes_v1": True,
    "claim_evidence_v1": True,         # depends_on resource_contracts
    "context_memory_v1": True,         # depends_on resource_contracts
    "eng_workspace_v1": True,
    "source_intake_v1": True,
    "intake_capture_v1": True,
    "intake_import_v1": True,
    "intake_index_v1": True,
    "task_runtime_v2_v1": True,        # depends_on resource_contracts
    "identity_links_v1": True,         # gates GET /api/v5/session
}


def _settings(tmp_path: Path, *, v5: dict | None = None,
              sydney: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]}}
    if sydney:
        cfg["sydney"] = sydney
    if v5:
        cfg["v5"] = v5
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _build(tmp_path: Path, **kw):
    settings = _settings(tmp_path, **kw)
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    return settings, app


@pytest.fixture
def off(tmp_path):
    """All V5 flags OFF (defaults); sydney jobs OFF too."""
    settings, app = _build(tmp_path)
    with TestClient(app) as c:
        yield SimpleNamespace(client=c, settings=settings, app=app)


@pytest.fixture
def on(tmp_path):
    """All V5 HTTP surfaces ON + sydney job runtime (for /api/v5/tasks)."""
    settings, app = _build(tmp_path, v5=dict(V5_ON),
                           sydney={"sydney_jobs_v1": True})
    with TestClient(app) as c:
        yield SimpleNamespace(client=c, settings=settings, app=app)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _anon(env) -> TestClient:
    env.client.cookies.clear()
    return env.client


def _create_key(u, scopes: list[str], name: str = "qa-key") -> str:
    r = u.req("POST", "/api/account/api-keys",
              json={"name": name, "scopes": scopes})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def _bearer(env, raw: str):
    env.client.cookies.clear()
    return {"Authorization": f"Bearer {raw}"}


# gated /api/v5/* endpoints that must 404 while their flag is off
# (flag-registry endpoints /api/v5/flags* are intentionally NOT gated).
V5_GATED_GETS = [
    "/api/v5/shelf/notes",
    "/api/v5/claims",
    "/api/v5/evidence/vocab",
    "/api/v5/evidence-links?evidence_id=x",
    "/api/v5/context/items",
    "/api/v5/context/retrieve",
    "/api/v5/eng/repos",
    "/api/v5/eng/patches",
    "/api/v5/intake/sources",
    "/api/v5/tasks",
    "/api/v5/session",
]


# ===========================================================================
# JOURNEY 1 — unauthenticated access must be rejected
# ===========================================================================

def test_j1_unauth_chat_stream_401(off):
    """guest_chat defaults OFF → anonymous POST /api/chat/stream → 401."""
    r = _anon(off).post("/api/chat/stream",
                        json={"question": "hello", "save": True})
    assert r.status_code == 401, r.text


def test_j1_unauth_conversations_401(off):
    c = _anon(off)
    assert c.get("/api/conversations").status_code == 401
    assert c.get("/api/conversations/search", params={"q": "x"}).status_code == 401


def test_j1_unauth_knowledge_401(off):
    c = _anon(off)
    for method, url, kw in [
        ("GET", "/api/knowledge/collections", {}),
        ("POST", "/api/knowledge/search", {"json": {"query": "x"}}),
        ("GET", "/api/knowledge/documents/does-not-exist", {}),
        ("GET", "/api/v3/knowledge/collections", {}),
        ("GET", "/api/v3/chat/threads", {}),
    ]:
        r = c.request(method, url, **kw)
        assert r.status_code == 401, f"{method} {url} -> {r.status_code}: {r.text[:120]}"


def test_j1_unauth_v5_registry_401(off):
    """The V5 flag/URN/session registry surface is auth-gated even though
    the flag registry itself is not feature-flagged."""
    c = _anon(off)
    for url in ["/api/v5/flags",
                "/api/v5/flags/v5.shelf_notes",
                "/api/v5/urn/parse?urn=rama://task/abc-1",
                "/api/v5/session",
                "/api/v5/resources/resolve?urn=rama://task/abc-1"]:
        r = c.get(url)
        assert r.status_code == 401, f"GET {url} -> {r.status_code}: {r.text[:120]}"


def test_j1_unauth_v5_gated_flag_on_401_or_404(on):
    """With every V5 flag ON, anonymous callers must still be rejected.

    401 is the expected answer; 404 is acceptable only where the router's
    flag gate legitimately precedes auth (documented per-router). No
    anonymous request may ever reach a 2xx/5xx handler."""
    c = _anon(on)
    for url in V5_GATED_GETS:
        r = c.get(url)
        assert r.status_code in (401, 404), \
            f"GET {url} -> {r.status_code}: {r.text[:120]}"
    # writes too
    assert c.post("/api/v5/claims", json={"text": "x"}).status_code in (401, 404)
    assert c.post("/api/v5/context/items",
                  json={"content": "x", "kind": "fact"}).status_code in (401, 404)
    assert c.post("/api/v5/intake/sources",
                  json={"kind": "api", "uri": "https://example.com"}
                  ).status_code in (401, 404)


# ===========================================================================
# JOURNEY 2 — cross-user isolation
# ===========================================================================

def test_j2_cross_user_v1_conversation_knowledge(off):
    alice = register(off.client, "fub_alice")
    bob = register(off.client, "fub_bob")

    # alice: conversation via real stream + knowledge collection/document
    r = alice.req("POST", "/api/chat/stream",
                  json={"question": "private alice question", "save": True})
    assert r.status_code == 200, r.text
    conv_id = None
    for block in r.text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: ") and '"saved"' in line:
                conv_id = json.loads(line[6:]).get("conversation_id")
    assert conv_id

    col = alice.req("POST", "/api/knowledge/collections",
                    json={"name": "alice-private"})
    assert col.status_code == 200, col.text
    cid = col.json()["collection_id"]
    doc = alice.req("POST", f"/api/knowledge/collections/{cid}/documents",
                    files={"file": ("secret.txt", b"alice secret bytes")})
    assert doc.status_code == 202, doc.text
    doc_id = doc.json()["document_id"]

    # v3 thread owned by alice
    th = alice.req("POST", "/api/v3/chat/threads", json={"title": "alice"})
    assert th.status_code == 200, th.text
    thread_id = th.json()["conversation_id"]

    # bob must not see ANY of it
    assert bob.req("GET", f"/api/conversations/{conv_id}").status_code == 404
    assert bob.req("GET", f"/api/v3/chat/threads/{thread_id}").status_code == 404
    assert bob.req("GET", f"/api/knowledge/collections/{cid}/documents").status_code == 404
    assert bob.req("GET", f"/api/knowledge/documents/{doc_id}").status_code == 404
    assert all(c["collection_id"] != cid
               for c in bob.req("GET", "/api/knowledge/collections").json())
    # bob cannot post into alice's conversation
    r = bob.req("POST", "/api/chat/stream",
                json={"question": "hi", "conversation_id": conv_id})
    assert r.status_code == 404
    # cleanup (as alice)
    alice.req("DELETE", f"/api/conversations/{conv_id}")
    alice.req("DELETE", f"/api/knowledge/documents/{doc_id}")
    alice.req("DELETE", f"/api/knowledge/collections/{cid}")


def test_j2_cross_user_v5_claims(on, tmp_path):
    """V5 claim ledger: list is owner-filtered — but per-claim reads and
    MUTATIONS must also be owner-scoped. SECURE expectation: 404/403."""
    alice = register(on.client, "fub_claim_alice")
    bob = register(on.client, "fub_claim_bob")

    r = alice.req("POST", "/api/v5/claims", json={"text": "alice private claim"})
    assert r.status_code in (200, 201), r.text
    claim_id = r.json()["claim"]["claim_id"]

    # list must not leak (this part is correctly owner-filtered)
    bobs = bob.req("GET", "/api/v5/claims").json()["claims"]
    assert all(c["claim_id"] != claim_id for c in bobs)

    # every per-claim surface must deny bob — read AND write. Collect ALL
    # violations so the defect report lists every exposed endpoint.
    violations = []
    for method, url, kw in [
        ("GET", f"/api/v5/claims/{claim_id}", {}),
        ("GET", f"/api/v5/claims/{claim_id}/events", {}),
        ("GET", f"/api/v5/claims/{claim_id}/summary", {}),
        ("GET", f"/api/v5/claims/{claim_id}/links", {}),
        ("POST", f"/api/v5/claims/{claim_id}/status",
         {"json": {"to_status": "supported"}}),   # valid asserted→supported
        ("POST", f"/api/v5/claims/{claim_id}/links",
         {"json": {"evidence_id": "ev1",
                   "evidence_kind": "source_record",
                   "relation": "supports"}}),
    ]:
        r = bob.req(method, url, **kw)
        if r.status_code not in (403, 404):
            violations.append(f"{method} {url} -> {r.status_code}")
            if method == "POST" and url.endswith("/links") and r.status_code == 200:
                link_id = (r.json().get("link") or {}).get("link_id")
                if link_id:
                    r2 = bob.req("DELETE", f"/api/v5/evidence-links/{link_id}",
                                 json={"reason": "cross-user delete probe"})
                    if r2.status_code not in (403, 404):
                        violations.append(
                            f"DELETE /api/v5/evidence-links/{link_id} -> {r2.status_code}")
    # reverse lookup must not leak other users' claims either
    r = bob.req("GET", "/api/v5/evidence-links",
                params={"evidence_id": "ev1"})
    if r.status_code == 200 and any(
            c.get("claim_id") == claim_id for c in r.json().get("claims", [])):
        violations.append("GET /api/v5/evidence-links leaked foreign claim")
    assert not violations, \
        f"DEFECT: cross-user claim access granted: {violations}"


def test_j2_cross_user_v5_context_items(on):
    alice = register(on.client, "fub_ctx_alice")
    bob = register(on.client, "fub_ctx_bob")

    r = alice.req("POST", "/api/v5/context/items",
                  json={"content": "alice secret preference",
                        "kind": "fact", "scope": "user"})
    assert r.status_code == 201, r.text
    item_id = r.json()["item"]["context_id"]

    r = bob.req("GET", f"/api/v5/context/items/{item_id}")
    assert r.status_code in (403, 404), r.text
    assert "alice secret" not in r.text
    ids = {i["context_id"]
           for i in bob.req("GET", "/api/v5/context/items").json()["items"]}
    assert item_id not in ids
    # bob cannot mutate alice's item either
    r = bob.req("PATCH", f"/api/v5/context/items/{item_id}",
                json={"content": "hijacked", "reason": "x"})
    assert r.status_code in (403, 404), r.text
    r = bob.req("DELETE", f"/api/v5/context/items/{item_id}")
    assert r.status_code in (403, 404), r.text


def test_j2_cross_user_v5_eng_repo(on, tmp_path):
    # repo must live under the approved root (<data_root>/projects)
    repo_dir = on.settings.data_root / "projects" / "alice_repo"
    repo_dir.mkdir(parents=True)
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    alice = register(on.client, "fub_eng_alice")
    bob = register(on.client, "fub_eng_bob")

    r = alice.req("POST", "/api/v5/eng/repos",
                  json={"path": str(repo_dir), "name": "alice-repo"})
    assert r.status_code == 201, r.text
    repo = r.json()["repo"]
    repo_id = repo.get("repo_id") or repo["id"]

    r = bob.req("GET", f"/api/v5/eng/repos/{repo_id}")
    assert r.status_code in (403, 404), r.text
    r = bob.req("GET", f"/api/v5/eng/repos/{repo_id}/intel")
    assert r.status_code in (403, 404), r.text
    assert all((x.get("repo_id") or x.get("id")) != repo_id
               for x in bob.req("GET", "/api/v5/eng/repos").json()["items"])


def test_j2_cross_user_v5_intake_source(on):
    alice = register(on.client, "fub_int_alice")
    bob = register(on.client, "fub_int_bob")

    r = alice.req("POST", "/api/v5/intake/sources",
                  json={"kind": "api", "uri": "https://example.com/feed",
                        "name": "alice-feed", "visibility": "private"})
    assert r.status_code == 201, r.text
    sid = r.json()["source_id"]

    for url in [f"/api/v5/intake/sources/{sid}",
                f"/api/v5/intake/sources/{sid}/snapshots"]:
        r = bob.req("GET", url)
        assert r.status_code == 404, f"GET {url} -> {r.status_code}: {r.text[:120]}"
    # write actions must deny too (404 — existence never leaks)
    r = bob.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    assert r.status_code in (403, 404), r.text
    ids = {s["source_id"] for s in bob.req("GET", "/api/v5/intake/sources").json()["sources"]}
    assert sid not in ids


def test_j2_cross_user_v5_shelf_notes(on, tmp_path):
    """Shelf notes are read-only over HTTP; seed one via the service layer
    (same sqlite file the router lazily opens) then probe cross-owner."""
    alice = register(on.client, "fub_shelf_alice")
    bob = register(on.client, "fub_shelf_bob")

    svc = ShelfNoteService(on.settings.data_root / "v5_shelf_notes.sqlite3")
    note = svc.create({"user_id": alice.data["user_id"], "is_admin": False},
                      title="alice note", body="alice shelf secret")
    note_id = note["note_id"] if "note_id" in note else note["id"]

    r = bob.req("GET", f"/api/v5/shelf/notes/{note_id}")
    assert r.status_code in (403, 404), r.text
    assert "alice shelf secret" not in r.text
    r = bob.req("GET", f"/api/v5/shelf/notes/{note_id}/revisions")
    assert r.status_code in (403, 404), r.text
    ids = {n["note_id"] for n in
           bob.req("GET", "/api/v5/shelf/notes").json()["items"]}
    assert note_id not in ids
    # owner can still read their own note (sanity)
    r = alice.req("GET", f"/api/v5/shelf/notes/{note_id}")
    assert r.status_code == 200, r.text


# ===========================================================================
# JOURNEY 3 — flag-off posture
# ===========================================================================

def test_j3_flag_off_gated_surfaces_404(off):
    """Every flag-gated /api/v5/* surface 404s for an authenticated user
    while all V5 flags are off (surface does not exist)."""
    member = register(off.client, "fub_off_member")  # 2nd user → non-admin
    for url in V5_GATED_GETS:
        r = member.req("GET", url)
        assert r.status_code == 404, \
            f"GET {url} -> {r.status_code} (expected 404 flag-off): {r.text[:120]}"
    # writes too
    assert member.req("POST", "/api/v5/claims",
                      json={"text": "x"}).status_code == 404
    assert member.req("POST", "/api/v5/context/items",
                      json={"content": "x", "kind": "fact"}).status_code == 404
    assert member.req("POST", "/api/v5/intake/sources",
                      json={"kind": "api", "uri": "https://example.com"}
                      ).status_code == 404


def test_j3_flag_off_tasks_admin_gets_404_member_does_not_leak(off):
    """/api/v5/tasks is admin-gated; flag-off must still 404 for the admin.

    NOTE: for a non-admin the require_admin dependency resolves BEFORE the
    in-body flag check, so members get 403 (not 404) — the 403-vs-404 split
    leaks that the route exists. Recorded as a low-severity defect; the
    admin assertion below is the security-relevant one."""
    admin = register(off.client, "fub_off_admin")     # first user → admin
    member = register(off.client, "fub_off_member2")
    assert admin.data.get("is_admin") or admin.req("GET", "/api/v5/tasks").status_code != 403
    r = admin.req("GET", "/api/v5/tasks")
    assert r.status_code == 404, r.text
    r_member = member.req("GET", "/api/v5/tasks")
    # SECURE expectation: flag-off surface must not exist for anyone → 404.
    assert r_member.status_code == 404, \
        f"DEFECT: non-admin sees {r_member.status_code} (not 404) on flag-off /api/v5/tasks"


def test_j3_flag_off_anon_never_2xx(off):
    """Anonymous callers get 401 or 404 on every gated V5 surface — never a
    handler response."""
    c = _anon(off)
    for url in V5_GATED_GETS:
        r = c.get(url)
        assert r.status_code in (401, 404), \
            f"GET {url} -> {r.status_code}: {r.text[:120]}"


def test_j3_flag_off_v1_v3_v4_unaffected(off):
    """V5 flags off must not disturb the existing chat/knowledge surface."""
    u = register(off.client, "fub_regression")
    assert u.req("GET", "/api/v3/account/session").status_code == 200
    assert u.req("GET", "/api/v3/chat/threads").status_code == 200
    assert u.req("GET", "/api/v3/knowledge/collections").status_code == 200
    assert u.req("GET", "/api/knowledge/collections").status_code == 200
    r = u.req("POST", "/api/chat/stream", json={"question": "ping", "save": True})
    assert r.status_code == 200 and "text/event-stream" in r.headers["content-type"]
    # v4 flag-off parity spot-check (v4_core_v1 also off in this config)
    assert u.req("GET", "/api/v4/health").status_code == 404
    # the flag registry itself still answers (it is the ops surface)
    assert u.req("GET", "/api/v5/flags").status_code == 200


# ===========================================================================
# JOURNEY 4 — API-key scope enforcement
# ===========================================================================

def test_j4_chat_scoped_key_chat_and_denials(on):
    u = register(on.client, "fub_keyuser")
    raw = _create_key(u, ["chat"], name="chat-only")

    # positive control: chat scope DOES allow the chat surface
    r = on.client.post("/api/chat/stream",
                       json={"question": "key hello", "save": False},
                       headers=_bearer(on, raw))
    assert r.status_code == 200, r.text
    assert "text/event-stream" in r.headers["content-type"]

    # negative control: chat scope must NOT satisfy knowledge scopes
    r = on.client.get("/api/knowledge/collections", headers=_bearer(on, raw))
    assert r.status_code == 403, r.text
    r = on.client.post("/api/knowledge/search", json={"query": "x"},
                       headers=_bearer(on, raw))
    assert r.status_code == 403, r.text

    # intake correctly uses require_scope → chat key denied
    r = on.client.get("/api/v5/intake/sources", headers=_bearer(on, raw))
    assert r.status_code == 403, r.text


def test_j4_chat_scoped_key_v5_scope_bypass(on):
    """V5 surfaces gated only by require_user/require_admin accept ANY valid
    API key regardless of scopes — a 'chat'-scoped key can read AND WRITE
    claims, context items, shelf notes, eng repos.

    SECURE expectation: scope-restricted endpoints must 403 a key lacking
    the relevant scope (the intake router already does this correctly via
    require_scope — see test_j4_chat_scoped_key_chat_and_denials)."""
    u = register(on.client, "fub_keybypass")
    raw = _create_key(u, ["chat"], name="chat-only-2")
    h = _bearer(on, raw)

    # reads that must be scope-denied — collect ALL violations
    violations = []
    for method, url, kw in [
        ("GET", "/api/v5/claims", {}),
        ("GET", "/api/v5/evidence/vocab", {}),
        ("GET", "/api/v5/shelf/notes", {}),
        ("GET", "/api/v5/context/items", {}),
        ("GET", "/api/v5/eng/repos", {}),
        ("GET", "/api/v5/tasks", {}),          # also needs admin scope
        # writes — the serious escalation
        ("POST", "/api/v5/claims", {"json": {"text": "key-written claim"}}),
        ("POST", "/api/v5/context/items",
         {"json": {"content": "key-written", "kind": "fact"}}),
        ("POST", "/api/v5/eng/repos",
         {"json": {"path": "/tmp", "name": "key-repo"}}),
    ]:
        r = on.client.request(method, url, headers=h, **kw)
        if r.status_code != 403:
            violations.append(f"{method} {url} -> {r.status_code}")
    assert not violations, \
        f"DEFECT: chat-scoped API key reached V5 surfaces: {violations}"


def test_j4_non_chat_key_denied_chat(on):
    """Symmetric control: a knowledge-scoped key must NOT chat."""
    u = register(on.client, "fub_keyuser2")
    raw = _create_key(u, ["knowledge:read"], name="knowledge-only")
    r = on.client.post("/api/chat/stream",
                       json={"question": "should fail", "save": False},
                       headers=_bearer(on, raw))
    assert r.status_code == 403, r.text

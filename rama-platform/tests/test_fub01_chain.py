"""FUB-01 / CP-5 — source→evidence→context end-to-end chain tests.

Proves the integrated V5 chain works at API/service level against a REAL
``create_app`` (echo model backend, tmp_path state — same honesty posture as
``test_v5_e2e_journeys.py``; structure asserted, never answer quality):

    intake register → browse/inspect (transient) → capture (snapshot +
    provenance) → import (knowledge document row) → index (parse/chunk/
    embed → ``ready``) → retrieval returns a citation → claim ledger link
    (claim↔evidence) → context item created carrying the evidence ref →
    memory consent gate (``memory_enabled``) respected on the chat seam.

Service-layer-only surfaces (no HTTP router exists for citation-ready
retrieval — ``V5IndexService`` is the WP-15/16/17 adapter) are exercised
directly against ``app.state.index``, per the task contract.

Negative coverage: cross-user denial (404-safe), flag-off 404s on every
V5 surface, and unconfirmed inference invisible to context retrieval.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import User, register, sse_events
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.index_service import V5IndexService

# --------------------------------------------------------------------------
# app builders
# --------------------------------------------------------------------------

#: Every V5 flag the chain touches. claim_evidence + context_memory depend on
#: resource_contracts; the intake actions depend on the source_intake master.
CHAIN_FLAGS = {
    "source_intake_v1": True,
    "intake_capture_v1": True,
    "intake_import_v1": True,
    "intake_index_v1": True,
    "resource_contracts_v1": True,
    "claim_evidence_v1": True,
    "context_memory_v1": True,
}

FACT_TEXT = (
    "The FUB01CHAIN zebra quorum ledger records that the northern reservoir "
    "council ratified the Sundarijal allocation charter on the third of "
    "March, binding all seven districts to the shared water schedule."
)
QUERY = "zebra quorum Sundarijal allocation"


def _settings(tmp_path: Path, v5: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": v5 if v5 is not None else {}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _chain_app(tmp_path: Path):
    """App with the full V5 chain flag set; returns (app, settings)."""
    settings = _settings(tmp_path, CHAIN_FLAGS)
    return create_app(settings, frontend_dist=tmp_path / "nodist"), settings


@pytest.fixture
def chain(tmp_path):
    """(TestClient, app) pair for the flag-on chain app."""
    app, _settings_obj = _chain_app(tmp_path)
    with TestClient(app) as c:
        yield c, app


def _doc_file(tmp_path: Path, name: str = "chain_notes.txt") -> Path:
    """Source document inside data_root (an intake allowed root)."""
    f = tmp_path / "data" / "inbox" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(FACT_TEXT + "\n\nSecond paragraph: provenance notes.\n")
    return f


def _collection(u: User, name: str = "chain-col") -> str:
    r = u.req("POST", "/api/knowledge/collections",
              json={"name": name, "scope": "personal"})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _register_source(u: User, path: Path) -> dict:
    r = u.req("POST", "/api/v5/intake/sources",
              json={"kind": "local_doc", "uri": str(path),
                    "name": path.name, "visibility": "private"})
    assert r.status_code == 201, r.text
    return r.json()


def _run_intake_chain(u: User, path: Path) -> dict:
    """register → capture → import → index. Returns the intake source row
    plus the imported document_id/collection_id."""
    src = _register_source(u, path)
    sid = src["source_id"]

    # transient ops first — they must persist nothing
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/browse")
    assert r.status_code == 200 and r.json()["ok"] is True
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/inspect")
    assert r.status_code == 200 and r.json()["status"] == "complete"
    still = u.req("GET", f"/api/v5/intake/sources/{sid}").json()
    assert still["status"] == "proposed" and still["snapshot_count"] == 0

    r = u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    assert r.status_code == 200, r.text
    cap = r.json()
    assert cap["snapshot"]["version"] == 1
    assert cap["provenance"]["content_hash"] == \
        hashlib.sha256(path.read_bytes()).hexdigest()

    col_id = _collection(u)
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/import",
              json={"collection_id": col_id})
    assert r.status_code == 200, r.text
    doc_id = r.json()["document_id"]

    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    assert r.status_code == 200, r.text
    assert r.json()["ingest"]["status"] == "ready"

    src = u.req("GET", f"/api/v5/intake/sources/{sid}").json()
    assert src["status"] == "indexed"
    doc = u.req("GET", f"/api/knowledge/documents/{doc_id}").json()
    assert doc["status"] == "ready" and doc["chunks"] > 0
    return {"source": src, "source_id": sid, "document_id": doc_id,
            "collection_id": col_id, "snapshot": cap["snapshot"]}


# --------------------------------------------------------------------------
# the chain
# --------------------------------------------------------------------------

def test_source_to_evidence_to_context_chain(chain, tmp_path, monkeypatch):
    client, app = chain
    u = register(client, "chainuser")
    uid = u.data["user_id"]
    doc_path = _doc_file(tmp_path)

    # ---- intake: register → capture → import → index ---------------------
    chain_info = _run_intake_chain(u, doc_path)
    sid, doc_id, col_id = (chain_info["source_id"],
                           chain_info["document_id"],
                           chain_info["collection_id"])

    # ---- retrieval returns a citation (HTTP search + V5 citation adapter) -
    r = u.req("POST", "/api/knowledge/search", json={"query": QUERY})
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert results and results[0]["document_name"] == "chain_notes.txt"

    # V5IndexService has no HTTP router — service-level per task contract.
    svc = V5IndexService(app.state.index)
    recs, info = svc.retrieve_citations(QUERY, uid)
    assert recs, "expected citation-ready records for the indexed document"
    cit = next(r for r in recs if r["document_id"] == doc_id)
    assert cit["cite_id"] and cit["locator"]["document_id"] == doc_id
    assert cit["locator"]["collection_id"] == col_id
    resolved = svc.resolve_citation(cit["cite_id"], user_id=uid)
    assert resolved is not None and resolved["cite_id"] == cit["cite_id"]

    # ---- claim link: claim ↔ evidence ------------------------------------
    r = u.req("POST", "/api/v5/claims", json={
        "text": "The Sundarijal allocation charter binds all seven districts "
                "to the shared water schedule.",
        "claim_type": "fact", "origin": "retrieved_source"})
    assert r.status_code == 200, r.text
    claim = r.json()["claim"]
    assert claim["status"] == "asserted" and claim["domain"] == "research"

    r = u.req("POST", f"/api/v5/claims/{claim['claim_id']}/links", json={
        "evidence_id": cit["cite_id"],
        "evidence_kind": "passage",
        "relation": "supports",
        "support_kind": "direct",
        "locator": cit["locator"],
        "provenance": {"source_id": sid,
                       "snapshot_id": chain_info["snapshot"]["snapshot_id"],
                       "content_hash":
                           chain_info["snapshot"]["content_hash"]},
        "rationale": "Indexed passage states the charter binding."})
    assert r.status_code == 200, r.text
    link = r.json()["link"]
    assert link["evidence_id"] == cit["cite_id"]
    assert link["evidence_domain"] == "research"

    # reverse lookup: which claims cite this evidence
    r = u.req("GET", "/api/v5/evidence-links",
              params={"evidence_id": cit["cite_id"]})
    assert r.status_code == 200, r.text
    assert any(c["claim_id"] == claim["claim_id"]
               for c in r.json()["claims"])

    r = u.req("GET", f"/api/v5/claims/{claim['claim_id']}/summary")
    assert r.json()["summary"]["suggested_status"] == "supported"

    # cross-domain evidence link is refused (research ≠ personal knowledge)
    r = u.req("POST", f"/api/v5/claims/{claim['claim_id']}/links", json={
        "evidence_id": "personal-note-1", "evidence_kind": "manual_note",
        "relation": "supports", "evidence_domain": "personal"})
    assert r.status_code == 400

    # ---- context item carrying the evidence ref ---------------------------
    r = u.req("POST", "/api/v5/context/items", json={
        "content": "User relies on the Sundarijal allocation charter facts "
                   "for Kathmandu water planning.",
        "kind": "fact", "source": "system_observation",
        "source_ref": cit["cite_id"],
        "evidence": [{"type": "citation", "cite_id": cit["cite_id"],
                      "document_id": doc_id, "source_id": sid,
                      "claim_id": claim["claim_id"]}]})
    assert r.status_code == 201, r.text
    item = r.json()["item"]
    # system_observation is a proposal source → proposed, not silently active
    assert item["status"] == "proposed"
    assert item["evidence"][0]["cite_id"] == cit["cite_id"]

    # proposed items are invisible to retrieve until the user confirms
    r = u.req("GET", "/api/v5/context/retrieve")
    assert all(i["context_id"] != item["context_id"]
               for i in r.json()["items"])
    r = u.req("POST", f"/api/v5/context/items/{item['context_id']}/confirm")
    assert r.status_code == 200, r.text
    assert r.json()["item"]["status"] == "active"

    r = u.req("GET", "/api/v5/context/retrieve")
    body = r.json()
    got = next(i for i in body["items"]
               if i["context_id"] == item["context_id"])
    assert got["evidence"][0]["cite_id"] == cit["cite_id"]
    assert got["source_ref"] == cit["cite_id"]

    # ---- memory consent gate ----------------------------------------------
    # memory_enabled defaults OFF → context lines must NOT reach the prompt.
    captured: list[str] = []
    _spy_on_echo_prompt(monkeypatch, captured)

    r = u.req("POST", "/api/chat/stream",
              json={"question": "What do you know about my preferences?"})
    assert r.status_code == 200, r.text
    assert sse_events(r.text)[-1]["type"] == "saved"
    assert not any("Sundarijal allocation charter facts" in sys
                   for sys in captured)

    # opt in → the SAME confirmed context item flows through the real seam
    r = u.req("PATCH", "/api/account/preferences",
              json={"memory_enabled": True})
    assert r.status_code == 200, r.text
    r = u.req("POST", "/api/chat/stream",
              json={"question": "What do you know about my preferences?"})
    assert r.status_code == 200, r.text
    assert any("Sundarijal allocation charter facts" in sys
               for sys in captured)


def _spy_on_echo_prompt(monkeypatch, captured: list[str]):
    """Capture the assembled system prompt the echo backend receives.

    Wraps ``EchoBackend.stream`` so tests can assert what the real chat
    pipeline put into the prompt (memories/context lines included) without
    changing generation behaviour — the wrapper delegates to the original.
    """
    from rama_server.llm.backends import EchoBackend

    orig = EchoBackend.stream

    async def spy(self, messages, params, cancel):
        captured.append("\n".join(m.content for m in messages
                                  if m.role == "system"))
        async for tok in orig(self, messages, params, cancel):
            yield tok

    monkeypatch.setattr(EchoBackend, "stream", spy)


# --------------------------------------------------------------------------
# negatives
# --------------------------------------------------------------------------

def test_cross_user_denial(chain, tmp_path):
    client, app = chain
    alice = register(client, "alice_chain")
    bob = register(client, "bob_chain")
    doc_path = _doc_file(tmp_path, name="alice_doc.txt")
    info = _run_intake_chain(alice, doc_path)
    sid, doc_id, col_id = info["source_id"], info["document_id"], \
        info["collection_id"]

    # intake source: 404 (existence never leaks), reads and writes alike
    assert bob.req("GET", f"/api/v5/intake/sources/{sid}").status_code == 404
    assert bob.req("GET", f"/api/v5/intake/sources/{sid}/snapshots") \
        .status_code == 404
    assert bob.req("POST", f"/api/v5/intake/sources/{sid}/capture") \
        .status_code == 404
    assert bob.req("POST", f"/api/v5/intake/sources/{sid}/import",
                   json={"collection_id": col_id}).status_code == 404
    assert all(s["source_id"] != sid
               for s in bob.req("GET", "/api/v5/intake/sources").json()["sources"])

    # knowledge layer: collection/doc invisible, search scoped out
    assert bob.req("GET",
                   f"/api/knowledge/collections/{col_id}/documents") \
        .status_code == 404
    assert bob.req("GET", f"/api/knowledge/documents/{doc_id}") \
        .status_code == 404
    r = bob.req("POST", "/api/knowledge/search", json={"query": QUERY})
    assert r.status_code == 200 and r.json()["results"] == []

    # citation adapter: bob cannot retrieve or resolve alice's citation
    svc = V5IndexService(app.state.index)
    bob_uid = bob.data["user_id"]
    recs, _ = svc.retrieve_citations(QUERY, bob_uid)
    assert all(r["document_id"] != doc_id for r in recs)
    alice_recs, _ = svc.retrieve_citations(QUERY, alice.data["user_id"])
    cite_id = next(r["cite_id"] for r in alice_recs
                   if r["document_id"] == doc_id)
    assert svc.resolve_citation(cite_id, user_id=bob_uid) is None

    # context item: owner-only
    r = alice.req("POST", "/api/v5/context/items", json={
        "content": "alice private note", "kind": "fact"})
    cid = r.json()["item"]["context_id"]
    assert bob.req("GET", f"/api/v5/context/items/{cid}") \
        .status_code == 404
    assert all(i["context_id"] != cid
               for i in bob.req("GET", "/api/v5/context/retrieve").json()["items"])


def test_flag_off_404s(tmp_path):
    """Default config: every V5 surface in the chain 404s (authenticated)."""
    settings = _settings(tmp_path, {})
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    with TestClient(app) as c:
        u = register(c, "flagsoff")
        assert u.req("GET", "/api/v5/intake/sources").status_code == 404
        assert u.req("POST", "/api/v5/intake/sources",
                     json={"kind": "local_doc", "uri": "/tmp/x"}) \
            .status_code == 404
        for action in ("browse", "inspect", "capture", "import", "index"):
            if action == "import":
                r = u.req("POST", "/api/v5/intake/sources/src_x/import",
                          json={"collection_id": "c1"})
            else:
                r = u.req("POST", f"/api/v5/intake/sources/src_x/{action}")
            assert r.status_code == 404, (action, r.status_code)
        assert u.req("POST", "/api/v5/claims",
                     json={"text": "x"}).status_code == 404
        assert u.req("GET", "/api/v5/claims").status_code == 404
        assert u.req("POST", "/api/v5/claims/c1/links",
                     json={"evidence_id": "e1", "evidence_kind": "passage",
                           "relation": "supports"}).status_code == 404
        assert u.req("GET", "/api/v5/evidence-links",
                     params={"evidence_id": "e1"}).status_code == 404
        assert u.req("GET", "/api/v5/context/items").status_code == 404
        assert u.req("GET", "/api/v5/context/retrieve").status_code == 404
        assert u.req("POST", "/api/v5/context/items",
                     json={"content": "x", "kind": "fact"}) \
            .status_code == 404
        # unauthenticated requests still 401 — auth runs before flag checks
        c.cookies.clear()
        assert c.get("/api/v5/intake/sources").status_code == 401
        assert c.get("/api/v5/context/retrieve").status_code == 401


def test_unconfirmed_inference_invisible_to_retrieve(chain):
    client, _app = chain
    u = register(client, "inferuser")

    # inferred_pattern from a system source → proposed (consent gate)
    r = u.req("POST", "/api/v5/context/items", json={
        "content": "user probably prefers metric units",
        "kind": "inferred_pattern", "confidence": 0.7,
        "source": "system_inference",
        "evidence": [{"ref": "chat:abc", "note": "repeated pattern"}]})
    assert r.status_code == 201, r.text
    item = r.json()["item"]
    assert item["status"] == "proposed"

    # invisible to default retrieve; visible-but-labelled when requested
    r = u.req("GET", "/api/v5/context/retrieve")
    assert all(i["context_id"] != item["context_id"]
               for i in r.json()["items"])
    r = u.req("GET", "/api/v5/context/retrieve",
              params={"include_proposed": "true"})
    body = r.json()
    got = next(i for i in body["items"]
               if i["context_id"] == item["context_id"])
    assert got["status"] == "proposed"
    assert any("UNCONFIRMED INFERENCE" in ln for ln in body["labels"])

    # after user confirmation it is retrievable — still labelled inferred
    u.req("POST", f"/api/v5/context/items/{item['context_id']}/confirm")
    r = u.req("GET", "/api/v5/context/retrieve")
    body = r.json()
    assert any(i["context_id"] == item["context_id"]
               for i in body["items"])
    assert any("inferred pattern" in ln and "not user-stated" in ln
               for ln in body["labels"])

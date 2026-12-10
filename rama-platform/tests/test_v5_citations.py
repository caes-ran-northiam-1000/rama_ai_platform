"""P2-07 — repeatable authorized citation resolution.

``GET /api/v5/citations/{cite_id}`` resolves the stable chunk-id cite_id
minted by ``V5IndexService.retrieve_citations`` to a ResolvedCitation
(source URN, content hash, title, excerpt, locator, resolution_status).

Coverage:
- happy path: resolve AFTER the ingest/request that produced the citation
  has fully ended (pure read against KnowledgeIndex — repeatable);
- deleted document → ``source_unavailable``;
- cross-user personal collection → ``source_unavailable`` (denied ≡
  unavailable, no existence leak — title/URN stay null);
- malformed / ephemeral ``K#`` / URN cite_ids → ``unsupported_reference``;
- unknown-but-wellformed cite_id → ``source_unavailable``;
- flag off → 404; unauthenticated → 401;
- ``?version=N`` pin on an unversioned source → ``version_unavailable``;
- intake-imported doc → ``source_version`` populated; claim-ledger link →
  ``claim_ids`` populated (best-effort enrichment).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import User, register
from rama_server.app import create_app
from rama_server.settings import load_settings

CITE_FLAGS = {"resource_contracts_v1": True, "citations_v1": True}

# Full chain for the enrichment test: intake → import → index, plus the
# claim ledger for claim_ids.
CHAIN_FLAGS = {
    "source_intake_v1": True,
    "intake_capture_v1": True,
    "intake_import_v1": True,
    "intake_index_v1": True,
    "resource_contracts_v1": True,
    "citations_v1": True,
    "claim_evidence_v1": True,
}

DOC_TEXT = ("The citation resolution zebra protocol binds each stable "
            "chunk identifier to exactly one knowledge document.")


def _settings(tmp_path: Path, v5: dict) -> object:
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": v5}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _app(tmp_path: Path, flags: dict):
    settings = _settings(tmp_path, flags)
    return create_app(settings, frontend_dist=tmp_path / "nodist")


@pytest.fixture
def env(tmp_path):
    """(client, app, alice, bob) with citation flags on."""
    app = _app(tmp_path, CITE_FLAGS)
    with TestClient(app) as c:
        alice = register(c, "alice_cite")
        bob = register(c, "bob_cite")
        yield c, app, alice, bob


def _personal_collection(u: User, name: str = "cite-col") -> str:
    r = u.req("POST", "/api/knowledge/collections",
              json={"name": name, "scope": "personal"})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _add_ready_doc(app, collection_id: str, owner: str,
                   name: str = "cite_doc.txt") -> tuple[str, str]:
    """Insert a ready document + one chunk directly into the index.

    Returns (document_id, cite_id == chunk_id ``<doc_id>:0``)."""
    idx = app.state.index
    doc = idx.create_document(collection_id, name, "text", "sha-" + owner,
                              len(DOC_TEXT), owner)
    idx.add_chunks(doc["document_id"], collection_id,
                   [{"text": DOC_TEXT, "page": 2, "heading": "Citations"}],
                   1, None)
    return doc["document_id"], f"{doc['document_id']}:0"


# -------------------------------------------------------------------------
# happy path
# -------------------------------------------------------------------------

def test_resolve_after_request_ended(env):
    """Citation resolves repeatably once the producing request is over."""
    c, app, alice, _bob = env
    col = _personal_collection(alice)
    doc_id, cite_id = _add_ready_doc(app, col, alice.data["user_id"])

    r = alice.req("GET", f"/api/v5/citations/{cite_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["resolved"] is True
    assert body["resolution_status"] == "resolved"
    assert body["citation_id"] == cite_id
    assert body["source_urn"] == f"rama://document/{doc_id}"
    assert body["content_hash"] == "sha-" + alice.data["user_id"]
    assert body["title"] == "cite_doc.txt"
    assert "zebra protocol" in (body["excerpt"] or "")
    assert body["locator"]["document_id"] == doc_id
    assert body["locator"]["page"] == 2
    assert body["locator"]["chunk_id"] == cite_id
    assert body["evidence_id"] == cite_id
    assert body["claim_ids"] == []
    # documents are unversioned at the index layer; not intake-imported
    assert body["source_version"] is None

    # repeatable: identical answer on a second call
    r2 = alice.req("GET", f"/api/v5/citations/{cite_id}")
    assert r2.json()["resolved"] is True


# -------------------------------------------------------------------------
# failure modes — all 200 + resolved=false, never an existence leak
# -------------------------------------------------------------------------

def test_deleted_document_source_unavailable(env):
    c, app, alice, _bob = env
    col = _personal_collection(alice)
    _doc_id, cite_id = _add_ready_doc(app, col, alice.data["user_id"])

    # soft-delete via the lifecycle service (status='deleted')
    from rama_server.v5.index_service import V5IndexService
    svc = V5IndexService(app.state.index)
    svc.transition_document(_doc_id, "deleted", user_id=alice.data["user_id"])

    r = alice.req("GET", f"/api/v5/citations/{cite_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["resolved"] is False
    assert body["resolution_status"] == "source_unavailable"
    assert body["source_urn"] is None and body["title"] is None


def test_purged_document_source_unavailable(env):
    c, app, alice, _bob = env
    col = _personal_collection(alice)
    doc_id, cite_id = _add_ready_doc(app, col, alice.data["user_id"])
    app.state.index.delete_document(doc_id)  # chunks cascade away

    r = alice.req("GET", f"/api/v5/citations/{cite_id}")
    body = r.json()
    assert body["resolved"] is False
    assert body["resolution_status"] == "source_unavailable"


def test_cross_user_is_unavailable_no_leak(env):
    """Bob's personal doc cited by id → alice sees source_unavailable,
    indistinguishable from a deleted/missing source (no title/URN)."""
    c, app, alice, bob = env
    col = _personal_collection(bob, "bob-private")
    _doc_id, cite_id = _add_ready_doc(app, col, bob.data["user_id"],
                                    name="bob_secret.txt")

    r = alice.req("GET", f"/api/v5/citations/{cite_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["resolved"] is False
    assert body["resolution_status"] == "source_unavailable"
    assert body["source_urn"] is None
    assert body["title"] is None
    assert body["excerpt"] is None
    assert "bob_secret" not in r.text


def test_unknown_wellformed_cite_id_source_unavailable(env):
    c, _app_obj, alice, _bob = env
    fake = "0" * 32 + ":0"
    r = alice.req("GET", f"/api/v5/citations/{fake}")
    body = r.json()
    assert body["resolved"] is False
    assert body["resolution_status"] == "source_unavailable"
    assert body["citation_id"] == fake


@pytest.mark.parametrize("bad", ["K1", "K12", "bogus", "not-a-cite",
                                 "{doc}:0", "deadbeef:0", "A" * 32 + ":x"])
def test_invalid_cite_id_unsupported_reference(env, bad):
    c, _app_obj, alice, _bob = env
    r = alice.req("GET", f"/api/v5/citations/{bad}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["resolved"] is False
    assert body["resolution_status"] == "unsupported_reference"
    assert body["source_urn"] is None


# -------------------------------------------------------------------------
# flag + auth gates
# -------------------------------------------------------------------------

def test_flag_off_404(tmp_path):
    app = _app(tmp_path, {})
    with TestClient(app) as c:
        alice = register(c, "alice_noflag")
        r = alice.req("GET", "/api/v5/citations/" + "0" * 32 + ":0")
        assert r.status_code == 404


def test_requires_auth(tmp_path):
    app = _app(tmp_path, CITE_FLAGS)
    with TestClient(app) as c:
        r = c.get("/api/v5/citations/" + "0" * 32 + ":0")
        assert r.status_code == 401


# -------------------------------------------------------------------------
# version pinning
# -------------------------------------------------------------------------

def test_version_pin_unversioned_source(env):
    """?version=N on a doc with no intake snapshot provenance →
    version_unavailable (never a silent latest)."""
    c, app, alice, _bob = env
    col = _personal_collection(alice)
    _doc_id, cite_id = _add_ready_doc(app, col, alice.data["user_id"])

    r = alice.req("GET", f"/api/v5/citations/{cite_id}?version=1")
    body = r.json()
    assert body["resolved"] is False
    assert body["resolution_status"] == "version_unavailable"


# -------------------------------------------------------------------------
# enrichment: intake source_version + claim ledger claim_ids
# -------------------------------------------------------------------------

def _intake_chain_cite(tmp_path) -> tuple[TestClient, User, str]:
    """Run register→capture→import→index for one doc; return (client,
    user, cite_id) for the first chunk of the indexed document."""
    app = _app(tmp_path, CHAIN_FLAGS)
    client = TestClient(app)
    client.__enter__()
    u = register(client, "carol_chain")

    f = tmp_path / "data" / "inbox" / "chain_cite.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(DOC_TEXT + "\n\nprovenance tail.\n")

    r = u.req("POST", "/api/v5/intake/sources",
              json={"kind": "local_doc", "uri": str(f),
                    "name": f.name, "visibility": "private"})
    assert r.status_code == 201, r.text
    sid = r.json()["source_id"]
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    assert r.status_code == 200, r.text
    assert r.json()["snapshot"]["version"] == 1

    r = u.req("POST", "/api/knowledge/collections",
              json={"name": "chain-col", "scope": "personal"})
    col_id = r.json()["collection_id"]
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/import",
              json={"collection_id": col_id})
    assert r.status_code == 200, r.text
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    assert r.status_code == 200, r.text
    assert r.json()["ingest"]["status"] == "ready"

    doc_id = r.json()["document_id"] if "document_id" in r.json() else None
    if doc_id is None:
        src = u.req("GET", f"/api/v5/intake/sources/{sid}").json()
        doc_id = src["document_id"]
    cite_id = f"{doc_id}:0"
    return client, u, cite_id


def test_intake_source_version_and_claim_ids(tmp_path):
    client, u, cite_id = _intake_chain_cite(tmp_path)
    try:
        # resolved + enriched with the intake snapshot version
        r = u.req("GET", f"/api/v5/citations/{cite_id}")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["resolved"] is True
        assert body["source_version"] == 1

        # pinned correct version resolves; wrong version → version_unavailable
        r = u.req("GET", f"/api/v5/citations/{cite_id}?version=1")
        assert r.json()["resolved"] is True
        r = u.req("GET", f"/api/v5/citations/{cite_id}?version=2")
        assert r.json()["resolution_status"] == "version_unavailable"

        # link a research claim to this citation as evidence → claim_ids
        r = u.req("POST", "/api/v5/claims",
                  json={"text": "The citation protocol is repeatable.",
                        "claim_type": "fact"})
        assert r.status_code == 200, r.text
        claim_id = r.json()["claim"]["claim_id"]
        r = u.req("POST", f"/api/v5/claims/{claim_id}/links",
                  json={"evidence_id": cite_id, "evidence_kind": "passage",
                        "relation": "supports"})
        assert r.status_code == 200, r.text

        r = u.req("GET", f"/api/v5/citations/{cite_id}")
        body = r.json()
        assert body["resolved"] is True
        assert claim_id in body["claim_ids"]
    finally:
        client.__exit__(None, None, None)

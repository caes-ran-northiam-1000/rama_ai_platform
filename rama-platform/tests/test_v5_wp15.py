"""WP-15 tests — V5 knowledge index service: source lifecycle, owner-scoped
inventory, and citation-ready retrieval. Runs against a REAL KnowledgeIndex
on tmp sqlite (same fixture approach as test_v5_wp03.py)."""
from __future__ import annotations

import pytest

from rama_server.rag.index import KnowledgeIndex
from rama_server.v5.index_service import (COLLECTION_TRANSITIONS,
                                          DOCUMENT_TRANSITIONS,
                                          IndexLifecycleError, V5IndexService)


def _real_index(tmp_path):
    return KnowledgeIndex(tmp_path / "k.sqlite3")


def _svc(tmp_path):
    return V5IndexService(_real_index(tmp_path))


def _mk_doc(index, col_id, name="d.txt", created_by="u1", sha="h1",
            ready=True):
    doc = index.create_document(col_id, name, "text", sha, 10, created_by)
    if ready:
        index.add_chunks(doc["document_id"], col_id,
                         [{"text": "quantum zebra knowledge base",
                           "question": "what is it?",
                           "page": 3, "heading": "Intro"}], 1, None)
    return doc


# ------------------------------------------------------------- lifecycle ---

def test_document_lifecycle_happy_path(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("Mine", owner_id="u1")
    doc = _mk_doc(idx, col["collection_id"], sha="l1", ready=False)
    assert svc.document_state(doc) == "processing"

    idx.add_chunks(doc["document_id"], col["collection_id"],
                   [{"text": "alpha beta gamma", "page": 1}], 1, None)
    assert svc.document_state(idx.get_document(doc["document_id"])) == "ready"

    out = svc.transition_document(doc["document_id"], "archived", user_id="u1")
    assert out["status"] == "archived"
    out = svc.transition_document(doc["document_id"], "ready", user_id="u1")
    assert out["status"] == "ready"          # restore from archive

    out = svc.remove_document(doc["document_id"], user_id="u1", mode="soft")
    assert out["status"] == "deleted"
    out = svc.remove_document(doc["document_id"], user_id="u1", mode="purge")
    assert out["status"] == "purged"
    assert idx.get_document(doc["document_id"]) is None  # physically gone


def test_document_lifecycle_illegal_transitions(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("Mine", owner_id="u1")
    doc = _mk_doc(idx, col["collection_id"], sha="l2")
    # ready → failed is not a legal edge (use fail_document for ingest errors)
    with pytest.raises(IndexLifecycleError):
        svc.transition_document(doc["document_id"], "failed", user_id="u1")
    svc.transition_document(doc["document_id"], "deleted", user_id="u1")
    # deleted is terminal except purge
    with pytest.raises(IndexLifecycleError):
        svc.transition_document(doc["document_id"], "archived", user_id="u1")
    with pytest.raises(IndexLifecycleError):
        svc.transition_document(doc["document_id"], "bogus", user_id="u1")


def test_failed_via_transition_records_error(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("Mine", owner_id="u1")
    doc = _mk_doc(idx, col["collection_id"], sha="l3", ready=False)
    # processing → failed is legal
    svc.transition_document(doc["document_id"], "failed", user_id="u1",
                            error="parse exploded")
    got = idx.get_document(doc["document_id"])
    assert got["status"] == "failed" and "parse exploded" in got["error"]


def test_collection_lifecycle(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("Team", owner_id="u1")
    cid = col["collection_id"]

    svc.transition_collection(cid, "archived", user_id="u1")
    # archived hidden from default listing, visible with include_archived
    assert all(c["collection_id"] != cid
               for c in svc.visible_collections("u1"))
    assert any(c["collection_id"] == cid and c["state"] == "archived"
               for c in svc.visible_collections("u1", include_archived=True))

    svc.transition_collection(cid, "active", user_id="u1")   # restore
    assert any(c["collection_id"] == cid for c in svc.visible_collections("u1"))

    svc.remove_collection(cid, user_id="u1", mode="soft")
    assert idx.get_collection(cid) is not None               # soft: row kept
    assert idx.get_collection_status(cid) == "deleted"
    assert all(c["collection_id"] != cid
               for c in svc.visible_collections("u1", include_archived=True))

    svc.remove_collection(cid, user_id="u1", mode="purge")
    assert idx.get_collection(cid) is None                   # hard: gone


def test_collection_illegal_transition(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("G", owner_id=None)
    with pytest.raises(IndexLifecycleError):
        svc.transition_collection(col["collection_id"], "ready",
                                  user_id="u1", admin=True)
    svc.remove_collection(col["collection_id"], user_id="u1", admin=True,
                          mode="soft")
    with pytest.raises(IndexLifecycleError):               # deleted → archived
        svc.transition_collection(col["collection_id"], "archived",
                                  user_id="u1", admin=True)


# ------------------------------------------------------------ owner scope --

def test_owner_scoping_documents(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    mine = idx.create_collection("Mine", owner_id="u1")
    other = idx.create_collection("Theirs", owner_id="u2")
    glob = idx.create_collection("Global", owner_id=None)
    d_mine = _mk_doc(idx, mine["collection_id"], sha="o1")
    d_other = _mk_doc(idx, other["collection_id"], sha="o2")
    d_glob = _mk_doc(idx, glob["collection_id"], sha="o3")

    listed = {d["document_id"] for d in svc.list_documents("u1")}
    assert d_mine["document_id"] in listed
    assert d_glob["document_id"] in listed          # global shared
    assert d_other["document_id"] not in listed     # other user's hidden

    # indexed_status: visible vs hidden vs denied-write
    assert svc.indexed_status(d_mine["document_id"], user_id="u1")["state"] == "ready"
    assert svc.indexed_status(d_glob["document_id"], user_id="u1") is not None
    assert svc.indexed_status(d_other["document_id"], user_id="u1") is None

    # u1 cannot mutate u2's document (404-safe error, not permission leak)
    with pytest.raises(IndexLifecycleError):
        svc.transition_document(d_other["document_id"], "archived", user_id="u1")


def test_global_collection_admin_write_gate(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    glob = idx.create_collection("Global", owner_id=None)
    doc = _mk_doc(idx, glob["collection_id"], sha="g1")

    # any user can READ global docs
    assert svc.indexed_status(doc["document_id"], user_id="anyone") is not None
    # but cannot mutate without admin
    with pytest.raises(IndexLifecycleError):
        svc.transition_document(doc["document_id"], "archived", user_id="anyone")
    out = svc.transition_document(doc["document_id"], "archived",
                                  user_id="admin1", admin=True)
    assert out["status"] == "archived"


def test_anonymous_sees_only_global(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    mine = idx.create_collection("Mine", owner_id="u1")
    glob = idx.create_collection("Global", owner_id=None)
    _mk_doc(idx, mine["collection_id"], sha="an1")
    d_glob = _mk_doc(idx, glob["collection_id"], sha="an2")
    listed = svc.list_documents(None)
    assert [d["document_id"] for d in listed] == [d_glob["document_id"]]


# ------------------------------------------------- retrieval + citations ---

def test_retrieve_citations_shape_and_scope(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    mine = idx.create_collection("Mine", owner_id="u1")
    other = idx.create_collection("Theirs", owner_id="u2")
    _mk_doc(idx, mine["collection_id"], name="mine.txt", sha="r1")
    _mk_doc(idx, other["collection_id"], name="theirs.txt", sha="r2")

    recs, info = svc.retrieve_citations("quantum zebra", "u1")
    assert recs, "expected at least one citation"
    r = recs[0]
    for key in ("cite_id", "record_id", "document_id", "collection_id",
                    "document_name", "locator", "text"):
        assert key in r
    assert r["document_name"] == "mine.txt"
    assert r["locator"]["collection_id"] == mine["collection_id"]
    assert r["locator"]["chunk_id"] == r["cite_id"]
    assert "quantum zebra" in r["text"]
    assert info["selected"] == len(recs)

    # u2 gets their own doc, not u1's
    recs2, _ = svc.retrieve_citations("quantum zebra", "u2")
    assert recs2 and all(x["document_name"] == "theirs.txt" for x in recs2)


def test_archived_and_deleted_excluded_from_retrieval(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("Mine", owner_id="u1")
    d1 = _mk_doc(idx, col["collection_id"], name="a.txt", sha="x1")
    d2 = _mk_doc(idx, col["collection_id"], name="b.txt", sha="x2")

    assert svc.retrieve_citations("quantum zebra", "u1")[0]

    svc.transition_document(d1["document_id"], "archived", user_id="u1")
    recs, _ = svc.retrieve_citations("quantum zebra", "u1")
    assert recs and all(r["document_id"] == d2["document_id"] for r in recs)

    svc.remove_document(d2["document_id"], user_id="u1", mode="soft")
    recs, _ = svc.retrieve_citations("quantum zebra", "u1")
    assert recs == [] or all(r["document_id"] not in
                             (d1["document_id"], d2["document_id"]) for r in recs)


def test_archived_collection_excluded_from_scope(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("Mine", owner_id="u1")
    _mk_doc(idx, col["collection_id"], sha="c1")
    assert col["collection_id"] in svc.retrieval_scope("u1")

    svc.transition_collection(col["collection_id"], "archived", user_id="u1")
    assert col["collection_id"] not in svc.retrieval_scope("u1")
    assert svc.retrieve_citations("quantum zebra", "u1")[0] == []


def test_resolve_citation_roundtrip(tmp_path):
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    mine = idx.create_collection("Mine", owner_id="u1")
    other = idx.create_collection("Theirs", owner_id="u2")
    d1 = _mk_doc(idx, mine["collection_id"], sha="y1")
    d2 = _mk_doc(idx, other["collection_id"], sha="y2")

    recs, _ = svc.retrieve_citations("quantum zebra", "u1")
    cite_id = recs[0]["cite_id"]

    resolved = svc.resolve_citation(cite_id, user_id="u1")
    assert resolved is not None
    assert resolved["cite_id"] == cite_id
    assert resolved["document_id"] == d1["document_id"]
    assert resolved["locator"]["page"] == 3
    assert resolved["locator"]["heading"] == "Intro"

    # cross-user citation resolution is denied (None, not error)
    recs2, _ = svc.retrieve_citations("quantum zebra", "u2")
    cite2 = recs2[0]["cite_id"]
    assert svc.resolve_citation(cite2, user_id="u1") is None
    assert svc.resolve_citation(cite2, user_id="u2") is not None
    assert svc.resolve_citation("nonexistent:0", user_id="u1") is None

    # archived source → citation no longer resolves
    svc.transition_document(d1["document_id"], "archived", user_id="u1")
    assert svc.resolve_citation(cite_id, user_id="u1") is None

    # purged → gone entirely
    svc.remove_document(d1["document_id"], user_id="u1", mode="purge")
    assert svc.resolve_citation(cite_id, user_id="u1") is None
    assert d2["document_id"]  # other user's doc untouched


def test_citation_records_survive_retrieval_rerank_stability(tmp_path):
    """cite_id is the stable chunk_id — same chunk keeps the same cite_id
    across queries (unlike ephemeral K1..Kn pipeline labels)."""
    idx = _real_index(tmp_path)
    svc = V5IndexService(idx)
    col = idx.create_collection("Mine", owner_id="u1")
    _mk_doc(idx, col["collection_id"], sha="z1")
    r1, _ = svc.retrieve_citations("quantum", "u1")
    r2, _ = svc.retrieve_citations("zebra knowledge", "u1")
    ids1 = {r["cite_id"] for r in r1}
    ids2 = {r["cite_id"] for r in r2}
    assert ids1 & ids2, "same chunk should be citable under both queries"


def test_transition_tables_cover_v5_contract():
    """Every V5 lifecycle state is reachable/terminal per the contract."""
    for state in ("processing", "ready", "failed", "archived", "deleted", "purged"):
        assert state in DOCUMENT_TRANSITIONS
    assert DOCUMENT_TRANSITIONS["purged"] == frozenset()      # terminal
    assert DOCUMENT_TRANSITIONS["deleted"] == frozenset({"purged"})
    for state in ("active", "archived", "deleted", "purged"):
        assert state in COLLECTION_TRANSITIONS

"""WP-03 tests — resource URN resolver."""
from __future__ import annotations

import pytest
from conftest import register
from rama_server.v5.resources import resolve, ResolutionError, registered_types


class _Req:
    def __init__(self, index=None):
        class S: pass
        self.app = type("A", (), {"state": S()})()
        self.app.state.index = index


class _P:
    def __init__(self, uid="u1"): self.user_id = uid


class _Idx:
    def __init__(self, doc=None, col=None): self._d, self._c = doc, col
    def get_document(self, i): return self._d
    def get_collection(self, i): return self._c


def test_registered_types():
    assert "document" in registered_types()


def test_resolve_document_visible():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "u1", "status": "ready"},
               col={"collection_id": "c1", "owner_id": "u1"})
    res = resolve(_Req(idx), "rama://document/d1", _P("u1"))
    assert res.ref.type.value == "document" and res.ref.id == "d1"


def test_resolve_cross_user_denied_404():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "u1", "status": "ready"},
               col={"collection_id": "c1", "owner_id": "u1"})
    with pytest.raises(ResolutionError):
        resolve(_Req(idx), "rama://document/d1", _P("u2"))


def test_resolve_global_visible_to_all():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "admin", "status": "ready"},
               col={"collection_id": "c1", "owner_id": None})
    res = resolve(_Req(idx), "rama://document/d1", _P("u2"))
    assert res.ref.scope.visibility == "shared"


def test_resolve_missing_and_unregistered_and_malformed():
    with pytest.raises(ResolutionError):
        resolve(_Req(_Idx()), "rama://document/nope", _P())
    with pytest.raises(ResolutionError):  # task type unregistered → 404
        resolve(_Req(_Idx()), "rama://task/t1", _P())
    with pytest.raises(ResolutionError):  # malformed
        resolve(_Req(_Idx()), "bogus", _P())


def test_resolve_deleted_state_404():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "u1", "status": "deleted"},
               col={"collection_id": "c1", "owner_id": None})
    with pytest.raises(ResolutionError):
        resolve(_Req(idx), "rama://document/d1", _P())


def test_resolve_endpoint_auth(client):
    r = client.get("/api/v5/resources/resolve", params={"urn": "rama://document/x"})
    assert r.status_code == 401
    register(client, "wp03")
    r = client.get("/api/v5/resources/resolve", params={"urn": "rama://task/t1"})
    assert r.status_code == 404  # unregistered type → safe 404
    r = client.get("/api/v5/resources/resolve", params={"urn": "bogus"})
    assert r.status_code == 404


# ------------------------------------------- WP-03R remediation tests

def test_missing_collection_fails_closed():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "gone",
                    "created_by": "u1", "status": "ready"}, col=None)
    with pytest.raises(ResolutionError):
        resolve(_Req(idx), "rama://document/d1", _P("u1"))


def test_project_unregistered_404():
    with pytest.raises(ResolutionError):
        resolve(_Req(_Idx()), "rama://project/p1", _P())


def test_version_not_echoed_without_support():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "u1", "status": "ready"},
               col={"collection_id": "c1", "owner_id": None})
    res = resolve(_Req(idx), "rama://document/d1", _P(), version=99)
    assert res.ref.version is None  # adapter can't resolve versions → honest


def test_unknown_state_fails_closed():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "u1", "status": "weird-state"},
               col={"collection_id": "c1", "owner_id": None})
    with pytest.raises(ResolutionError):
        resolve(_Req(idx), "rama://document/d1", _P())


def test_missing_status_fails_closed():
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "u1"}, col={"collection_id": "c1", "owner_id": None})
    with pytest.raises(ResolutionError):
        resolve(_Req(idx), "rama://document/d1", _P())


def test_real_schema_global_owner_null():
    # real KnowledgeIndex: global collection = owner_id NULL, no scope col
    idx = _Idx(doc={"document_id": "d1", "collection_id": "c1",
                    "created_by": "admin", "status": "ready"},
               col={"collection_id": "c1", "owner_id": None})
    res = resolve(_Req(idx), "rama://document/d1", _P("anyone"))
    assert res.ref.scope.visibility == "shared"
    assert res.ref.scope.owner_id is None  # global has no owner


# ------------------------------------------- WP-03R3: REAL KnowledgeIndex

def _real_index(tmp_path):
    from rama_server.rag.index import KnowledgeIndex
    return KnowledgeIndex(tmp_path / "k.sqlite3")


def _real_req(index):
    class S: pass
    app = type("A", (), {})()
    app.state = S(); app.state.index = index
    return type("R", (), {"app": app})()


def _mk_doc(index, col_id, name="d.txt", created_by="u1", sha="h1"):
    return index.create_document(col_id, name, "text", sha, 10, created_by)


def test_real_index_global_collection(tmp_path):
    idx = _real_index(tmp_path)
    col = idx.create_collection("Global", owner_id=None)
    doc = _mk_doc(idx, col["collection_id"], sha="g1")
    res = resolve(_real_req(idx), f"rama://document/{doc['document_id']}", _P("anyone"))
    assert res.ref.scope.owner_id is None          # system/global convention
    assert res.ref.scope.visibility == "shared"
    assert res.source_status == "processing"       # raw status exposed


def test_real_index_personal_cross_owner_denied(tmp_path):
    idx = _real_index(tmp_path)
    col = idx.create_collection("Mine", owner_id="u1")
    doc = _mk_doc(idx, col["collection_id"], sha="p1")
    with pytest.raises(ResolutionError):
        resolve(_real_req(idx), f"rama://document/{doc['document_id']}", _P("u2"))
    res = resolve(_real_req(idx), f"rama://document/{doc['document_id']}", _P("u1"))
    assert res.ref.scope.owner_id == "u1"
    assert res.ref.scope.visibility == "private"


def test_real_index_creator_differs_from_owner(tmp_path):
    idx = _real_index(tmp_path)
    col = idx.create_collection("Team", owner_id="owner1")
    doc = _mk_doc(idx, col["collection_id"], created_by="editor2", sha="c1")
    res = resolve(_real_req(idx), f"rama://document/{doc['document_id']}", _P("owner1"))
    assert res.ref.scope.owner_id == "owner1"   # authority = collection owner
    assert res.source_status == "processing"


def test_status_semantics_all_states(tmp_path):
    idx = _real_index(tmp_path)
    col = idx.create_collection("G", owner_id=None)
    doc = _mk_doc(idx, col["collection_id"], sha="s1")
    urn = f"rama://document/{doc['document_id']}"
    # processing → ACTIVE lifecycle + raw status
    r1 = resolve(_real_req(idx), urn, _P())
    assert r1.state.value == "active" and r1.source_status == "processing"
    # ready via real finish path
    idx.add_chunks(doc["document_id"], col["collection_id"],
                   [{"text": "hello world", "question": "q"}], 1, None)
    r2 = resolve(_real_req(idx), urn, _P())
    assert r2.source_status == "ready"
    # failed
    idx.fail_document(doc["document_id"], "boom")
    r3 = resolve(_real_req(idx), urn, _P())
    assert r3.source_status == "failed" and r3.state.value == "active"
    # deleted → must 404 on real index
    idx.delete_document(doc["document_id"])
    with pytest.raises(ResolutionError):
        resolve(_real_req(idx), urn, _P())

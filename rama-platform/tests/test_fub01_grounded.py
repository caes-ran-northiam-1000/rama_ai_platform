"""FUB-01 — grounded-answer journey: indexed document → hybrid retrieval →
pipeline records → [K#] citations → citation resolves to a real chunk/document.

The chat pipeline assigns ephemeral per-turn cite_ids (K1..Kn). Each cited id
must map back through the ``sources`` event records to a stable ``chunk_id``
that ``KnowledgeIndex.get_chunk`` resolves to a live document row.
"""
import time

from conftest import register, sse_events

FACT = ("The Quillon harbor beacon was relit on 14 March 2019 after a nine-year "
        "outage caused by storm damage to its Fresnel lens array.")
DOC_NAME = "quillon_beacon.txt"


def _collection(u, name="FUB-01"):
    r = u.req("POST", "/api/knowledge/collections", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _upload(u, cid, filename, data):
    r = u.req("POST", f"/api/knowledge/collections/{cid}/documents",
              files={"file": (filename, data)})
    assert r.status_code == 202, r.text
    doc_id = r.json()["document_id"]
    for _ in range(100):
        doc = u.req("GET", f"/api/knowledge/documents/{doc_id}").json()
        if doc["status"] != "processing":
            return doc
        time.sleep(0.1)
    raise AssertionError("ingestion did not finish")


def _chat(u, question, cid):
    r = u.req("POST", "/api/chat/stream",
              json={"question": question, "collection_ids": [cid]})
    assert r.status_code == 200, r.text
    return sse_events(r.text)


def _by_type(events, t):
    return [e for e in events if e["type"] == t]


def test_cited_k_id_resolves_to_real_chunk_and_document(client):
    u = register(client, "fub01")
    cid = _collection(u)
    doc = _upload(u, cid, DOC_NAME, FACT.encode())
    assert doc["status"] == "ready", doc

    events = _chat(u, "When was the Quillon harbor beacon relit and why was it dark?", cid)
    assert _by_type(events, "start") and _by_type(events, "plan")

    sources = _by_type(events, "sources")[0]["records"]
    assert sources, "expected hybrid retrieval to return records"
    by_cite = {r["cite_id"]: r for r in sources}

    done = _by_type(events, "done")[0]
    answer = done["answer"]
    assert done["citations"], "grounded answer must carry at least one [K#] citation"
    assert done["invalid_citations"] == []
    # every citation the answer emitted must be an allowed cite_id from sources
    for cite in done["citations"]:
        assert cite in by_cite
        # the citation text must literally appear in the answer
        assert f"[{cite}]" in answer

    # resolve each cited id through the source record to a real chunk/document
    index = client.app.state.index
    for cite in done["citations"]:
        rec = by_cite[cite]
        # citation record exposes document identity (Lane-2 quick win)
        assert rec["document_id"] == doc["document_id"]
        assert rec["document_name"] == DOC_NAME
        assert rec["collection_id"] == cid
        assert rec.get("chunk_id") or rec.get("record_id")
        chunk = index.get_chunk(rec.get("chunk_id") or rec["record_id"])
        assert chunk is not None, f"cite {cite} does not resolve to a chunk"
        assert chunk["document_id"] == doc["document_id"]
        assert chunk["document_name"] == DOC_NAME
        # the chunk grounding the answer contains the unique fact
        assert "Quillon harbor beacon" in chunk["text"]
        stored = index.get_document(doc["document_id"])
        assert stored is not None and stored["status"] == "ready"

    # persisted conversation keeps resolvable citation metadata
    saved = _by_type(events, "saved")[0]
    conv = u.req("GET", f"/api/conversations/{saved['conversation_id']}").json()
    asst = conv["messages"][-1]
    assert asst["data"]["citations"] == done["citations"]
    persisted_sources = {r["cite_id"]: r for r in asst["data"]["sources"]}
    for cite in done["citations"]:
        assert persisted_sources[cite]["document_id"] == doc["document_id"]


def test_citation_dies_with_document(client):
    """A cite_id is only resolvable while the underlying document is live."""
    u = register(client, "fub01b")
    cid = _collection(u)
    doc = _upload(u, cid, DOC_NAME, FACT.encode())
    assert doc["status"] == "ready", doc

    events = _chat(u, "When was the Quillon harbor beacon relit?", cid)
    sources = _by_type(events, "sources")[0]["records"]
    cite = _by_type(events, "done")[0]["citations"][0]
    rec = next(r for r in sources if r["cite_id"] == cite)
    chunk_id = rec.get("chunk_id") or rec["record_id"]
    index = client.app.state.index
    assert index.get_chunk(chunk_id) is not None

    # delete the document → the same chunk_id no longer resolves
    r = u.req("DELETE", f"/api/knowledge/documents/{doc['document_id']}")
    assert r.status_code == 200, r.text
    assert index.get_chunk(chunk_id) is None
    assert index.get_document(doc["document_id"]) is None


def test_no_match_no_citations(client):
    """Unrelated question: no records → no fabricated [K#] citations."""
    u = register(client, "fub01c")
    cid = _collection(u)
    _upload(u, cid, DOC_NAME, FACT.encode())
    events = _chat(u, "What is the capital of France?", cid)
    sources = _by_type(events, "sources")[0]["records"]
    done = _by_type(events, "done")[0]
    assert sources == []
    assert done["citations"] == []
    assert done["invalid_citations"] == []

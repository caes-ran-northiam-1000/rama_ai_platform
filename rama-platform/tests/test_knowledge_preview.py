"""GET /api/knowledge/documents/{id}/preview — auth, scoping, shape."""

import time

from conftest import register

FACT = ("The Kathmandu valley water authority maintains seventeen reservoirs and the largest one is "
        "the Sundarijal reservoir which supplies the northern districts.")


def _collection(u, name="Mine"):
    r = u.req("POST", "/api/knowledge/collections", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _upload(u, cid, filename, data):
    r = u.req("POST", f"/api/knowledge/collections/{cid}/documents", files={"file": (filename, data)})
    assert r.status_code == 202, r.text
    doc_id = r.json()["document_id"]
    for _ in range(100):
        doc = u.req("GET", f"/api/knowledge/documents/{doc_id}").json()
        if doc["status"] != "processing":
            return doc
        time.sleep(0.1)
    raise AssertionError("ingestion did not finish")


def _seed(client):
    alice = register(client, "alice")
    bob = register(client, "bob")
    cid = _collection(alice)
    doc = _upload(alice, cid, "water.txt", FACT.encode())
    assert doc["status"] == "ready", doc
    return alice, bob, doc["document_id"]


def test_preview_requires_auth(client):
    assert client.get("/api/knowledge/documents/nope/preview").status_code == 401


def test_preview_404_for_unknown_and_foreign_doc(client):
    alice, bob, doc_id = _seed(client)
    assert alice.req("GET", "/api/knowledge/documents/missing/preview").status_code == 404
    # another user's document must not be revealed
    assert bob.req("GET", f"/api/knowledge/documents/{doc_id}/preview").status_code == 404


def test_preview_content_shape(client):
    alice, _bob, doc_id = _seed(client)
    r = alice.req("GET", f"/api/knowledge/documents/{doc_id}/preview")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["document_id"] == doc_id
    assert p["name"] == "water.txt"
    assert p["source"] in ("parsed", "chunks")
    assert FACT[:40] in p["text"]
    assert p["chars"] > 0
    assert p["truncated"] is False
    assert p["chunks"] >= 1
    assert "pages" in p


def test_preview_can_request_full_markdown_text(client):
    alice = register(client, "alice")
    cid = _collection(alice)
    content = ("# Notes\n\n" + "markdown body " * 3000
               + "\n\nMARKDOWN-TAIL-MARKER")
    doc = _upload(alice, cid, "notes.md", content.encode())

    excerpt = alice.req(
        "GET", f"/api/knowledge/documents/{doc['document_id']}/preview")
    assert excerpt.status_code == 200, excerpt.text
    assert excerpt.json()["truncated"] is True

    full = alice.req(
        "GET",
        f"/api/knowledge/documents/{doc['document_id']}/preview?max_chars=100000",
    )
    assert full.status_code == 200, full.text
    result = full.json()
    assert result["truncated"] is False
    assert "MARKDOWN-TAIL-MARKER" in result["text"]


def test_preview_paginates_markdown_past_one_million_characters(client):
    alice = register(client, "alice")
    cid = _collection(alice)
    doc = _upload(alice, cid, "large.md", b"# Large document")
    document_id = doc["document_id"]
    chunks = ["🧠" * 100_000 for _ in range(10)]
    chunks.append("🧠" * 99_970 + "MARKDOWN-TAIL-MARKER")

    with alice.client.app.state.index.connect() as conn:
        conn.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
        conn.executemany(
            "INSERT INTO chunks(chunk_id,document_id,collection_id,ord,text) "
            "VALUES (?,?,?,?,?)",
            [(f"{document_id}:large:{i}", document_id, cid, i, text)
             for i, text in enumerate(chunks)],
        )
        conn.execute("UPDATE documents SET chunks=? WHERE document_id=?",
                     (len(chunks), document_id))

    pages = []
    offset = 0
    while True:
        response = alice.req(
            "GET",
            f"/api/knowledge/documents/{document_id}/preview"
            f"?max_chars=200000&offset_chars={offset}",
        )
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["offset_chars"] == offset
        assert page["next_offset_chars"] == offset + len(page["text"])
        pages.append(page["text"])
        if not page["truncated"]:
            break
        next_offset = page["next_offset_chars"]
        assert next_offset > offset
        offset = next_offset

    full_text = "".join(pages)
    assert len(full_text) > 1_000_000
    assert full_text.endswith("MARKDOWN-TAIL-MARKER")

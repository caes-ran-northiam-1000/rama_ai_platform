import io
import json
import time

import docx
from fpdf import FPDF

from conftest import register, sse_events

FACT = ("The Kathmandu valley water authority maintains seventeen reservoirs and the largest one is "
        "the Sundarijal reservoir which supplies the northern districts.")


def _pdf_bytes(text: str) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


def _pdf_pages_bytes(*pages: str) -> bytes:
    pdf = FPDF()
    pdf.set_font("Helvetica", size=11)
    for text in pages:
        pdf.add_page()
        pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


def _docx_bytes(text: str) -> bytes:
    d = docx.Document()
    d.add_heading("Water report", level=1)
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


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


def test_pdf_and_docx_ingestion_and_search(client):
    u = register(client, "alice")
    cid = _collection(u)
    pdf = _upload(u, cid, "report.pdf", _pdf_bytes(FACT))
    assert pdf["status"] == "ready", pdf
    provenance = json.loads(pdf["meta"])
    assert provenance["provenance_version"] == 1
    assert provenance["source"]["type"] == "user_upload"
    assert provenance["source"]["filename"] == "report.pdf"
    assert provenance["source"]["sha256"] == pdf["sha256"]
    assert provenance["source"]["uploaded_by"] == pdf["created_by"]
    dx = _upload(u, cid, "report.docx", _docx_bytes("Bagmati river cleanup volunteers met on Saturday mornings."))
    assert dx["status"] == "ready", dx
    r = u.req("POST", "/api/knowledge/search", json={"query": "Sundarijal reservoir northern districts"})
    assert r.status_code == 200
    assert r.json()["results"][0]["document_name"] == "report.pdf"
    assert r.json()["results"][0]["page"] == 1


def test_document_page_scope_constrains_search_and_chat(client):
    user = register(client, "page_scoped")
    cid = _collection(user)
    document = _upload(
        user, cid, "two-pages.pdf",
        _pdf_pages_bytes(
            "ALPHA PAGE marker about the first section.",
            "BRAVO PAGE marker about the second section.",
        ),
    )
    document_id = document["document_id"]

    wrong_page = user.req("POST", "/api/knowledge/search", json={
        "query": "BRAVO",
        "document_id": document_id,
        "page": 1,
    })
    assert wrong_page.status_code == 200
    assert wrong_page.json()["results"] == []

    right_page = user.req("POST", "/api/knowledge/search", json={
        "query": "BRAVO",
        "document_id": document_id,
        "page": 2,
    })
    assert right_page.status_code == 200
    assert right_page.json()["results"]
    assert all(result["page"] == 2 for result in right_page.json()["results"])

    wrong_passage = user.req("POST", "/api/knowledge/search", json={
        "query": "BRAVO",
        "document_id": document_id,
        "page": 2,
        "quote": "first section",
    })
    assert wrong_passage.status_code == 200
    assert wrong_passage.json()["results"] == []

    response = user.req("POST", "/api/chat/stream", json={
        "question": "What is stated in this passage about BRAVO?",
        "collection_ids": [cid],
        "document_scope": {"document_id": document_id, "page": 2},
    })
    assert response.status_code == 200, response.text
    sources = next(event for event in sse_events(response.text)
                   if event["type"] == "sources")["records"]
    assert sources
    assert all(source["document_id"] == document_id and source["page"] == 2
               for source in sources)

    other_user = register(client, "page_scoped_other")
    denied = other_user.req("POST", "/api/chat/stream", json={
        "question": "What does this document say?",
        "document_scope": {"document_id": document_id, "page": 2},
    })
    assert denied.status_code == 404


def test_duplicate_and_bad_uploads(client):
    u = register(client, "alice")
    cid = _collection(u)
    _upload(u, cid, "a.txt", FACT.encode())
    dup = u.req("POST", f"/api/knowledge/collections/{cid}/documents", files={"file": ("b.txt", FACT.encode())})
    assert dup.status_code == 409
    assert u.req("POST", f"/api/knowledge/collections/{cid}/documents",
                 files={"file": ("x.exe", b"MZ")}).status_code == 415
    fake = _upload(u, cid, "fake.pdf", b"this is not a pdf at all")
    assert fake["status"] == "failed"


def test_knowledge_isolation_between_users(client):
    alice = register(client, "alice")
    bob = register(client, "bob")
    cid = _collection(alice, "Alice private")
    _upload(alice, cid, "secret.txt", FACT.encode())
    assert bob.req("GET", f"/api/knowledge/collections/{cid}/documents").status_code == 404
    assert bob.req("POST", "/api/knowledge/search", json={"query": "Sundarijal reservoir",
                                                         "collection_ids": [cid]}).status_code == 403
    assert bob.req("POST", "/api/knowledge/search", json={"query": "Sundarijal reservoir"}).json()["results"] == []
    assert all(c["collection_id"] != cid for c in bob.req("GET", "/api/knowledge/collections").json())


def test_global_collection_admin_only(client):
    admin = register(client, "admin")
    bob = register(client, "bob")
    assert bob.req("POST", "/api/knowledge/collections", json={"name": "G", "scope": "global"}).status_code == 403
    r = admin.req("POST", "/api/knowledge/collections", json={"name": "G", "scope": "global"})
    gid = r.json()["collection_id"]
    _upload(admin, gid, "g.txt", FACT.encode())
    assert bob.req("POST", "/api/knowledge/search", json={"query": "Sundarijal reservoir"}).json()["results"]
    assert bob.req("DELETE", f"/api/knowledge/collections/{gid}").status_code == 403


def test_chat_stream_grounded_with_citations_and_persistence(client):
    u = register(client, "alice")
    cid = _collection(u)
    _upload(u, cid, "water.txt", FACT.encode())
    r = u.req("POST", "/api/chat/stream", json={"question": "Which reservoir supplies the northern districts of Kathmandu?",
                                               "collection_ids": [cid]})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    events = sse_events(r.text)
    types = [e["type"] for e in events]
    assert types[0] == "start" and "plan" in types and "sources" in types and "done" in types and types[-1] == "saved"
    sources = next(e for e in events if e["type"] == "sources")["records"]
    assert sources and sources[0]["cite_id"] == "K1"
    done = next(e for e in events if e["type"] == "done")
    assert "K1" in done["citations"]
    conv_id = events[-1]["conversation_id"]
    conv = u.req("GET", f"/api/conversations/{conv_id}").json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    # follow-up continues the same conversation using server-side history
    r2 = u.req("POST", "/api/chat/stream", json={"question": "And how many reservoirs are there?",
                                                "conversation_id": conv_id, "collection_ids": [cid]})
    assert sse_events(r2.text)[-1]["conversation_id"] == conv_id
    assert len(u.req("GET", f"/api/conversations/{conv_id}").json()["messages"]) == 4
    assert u.req("GET", "/api/conversations/search", params={"q": "reservoir"}).json()


def test_saved_generation_profile_keeps_rama_retrieval_and_sources(client):
    """Selecting a saved model changes generation, not the chat's retrieval scope."""
    class _RamaFallback:
        name = "rama-fallback-test"
        is_local = True
        async def stream(self, messages, params, cancel):
            yield "This is the Rama fallback."
        def info(self):
            return {"backend": self.name, "model": "fallback", "loaded": True}
        async def close(self):
            return None

    user = register(client, "profile_chat")
    app = client.app
    collection_id = _collection(user)
    _upload(user, collection_id, "water.txt", FACT.encode())
    fallback = _RamaFallback()
    app.state.models.backend = fallback
    app.state.models._active_signature = "fallback-test-signature"
    profile = app.state.platform.save_profile(
        "Test generation model", "echo", {}, owner_id=user.data["user_id"])

    response = user.req("POST", "/api/chat/stream", json={
        "question": "Which reservoir supplies the northern districts of Kathmandu?",
        "collection_ids": [collection_id],
        "model_profile_id": profile["profile_id"],
    })
    assert response.status_code == 200, response.text
    events = sse_events(response.text)
    source_event = next(event for event in events if event["type"] == "sources")
    done = next(event for event in events if event["type"] == "done")
    assert source_event["records"][0]["cite_id"] == "K1"
    assert "K1" in done["citations"]
    assert done["telemetry"]["engine"] == "echo"
    assert app.state.models.current_backend is fallback
    assert app.state.models.status()["backend"] == "rama-fallback-test"


def test_chat_falls_back_to_rama_default_when_saved_model_cannot_start(
        client, monkeypatch):
    from rama_server.llm.backends import BackendError

    class _RamaFallback:
        name = "rama-fallback-test"
        is_local = True

        async def stream(self, messages, params, cancel):
            yield "Recovered with the configured default model."

        def info(self):
            return {"backend": self.name, "model": "fallback", "loaded": True}

        async def close(self):
            return None

    user = register(client, "profile_warm_fallback")
    app = client.app
    fallback = _RamaFallback()
    app.state.models.backend = fallback
    profile = app.state.platform.save_profile(
        "Unavailable model", "unavailable-test-backend", {},
        owner_id=user.data["user_id"])

    async def fail_warm(_profile_id, _kind, _config):
        raise BackendError("simulated model startup failure")

    monkeypatch.setattr(app.state.models, "warm_profile", fail_warm)
    response = user.req("POST", "/api/chat/stream", json={
        "question": "Answer with the selected saved model.",
        "model_profile_id": profile["profile_id"],
        "use_knowledge": False,
    })
    assert response.status_code == 200, response.text
    events = sse_events(response.text)
    progress = [event for event in events if event["type"] == "model_progress"]
    assert any("using Rama · Default" in event["label"]
               for event in progress)
    tokens = "".join(event.get("text", "") for event in events
                     if event["type"] == "token")
    assert "Recovered with the configured default model." in tokens
    done = next(event for event in events if event["type"] == "done")
    assert not done.get("error")


def test_chat_retries_saved_model_failure_before_first_token(client, monkeypatch):
    class _RamaFallback:
        name = "rama-fallback-test"
        is_local = True

        async def stream(self, messages, params, cancel):
            yield "Recovered before any saved-model output."

        def info(self):
            return {"backend": self.name, "model": "fallback", "loaded": True}

        async def close(self):
            return None

    class _UnavailableSelected:
        async def stream(self, messages, params, cancel):
            raise TimeoutError("simulated provider timeout")
            yield "unreachable"

        async def close(self):
            return None

    user = register(client, "profile_runtime_fallback")
    app = client.app
    fallback = _RamaFallback()
    app.state.models.backend = fallback
    profile = app.state.platform.save_profile(
        "Flaky model", "flaky-test-backend", {},
        owner_id=user.data["user_id"])

    async def warm_profile(profile_id, _kind, _config):
        app.state.models._profile_backends[profile_id] = _UnavailableSelected()
        return {"backend": "flaky-test-backend", "loaded": True}

    monkeypatch.setattr(app.state.models, "warm_profile", warm_profile)
    response = user.req("POST", "/api/chat/stream", json={
        "question": "Answer with the flaky saved model.",
        "model_profile_id": profile["profile_id"],
        "use_knowledge": False,
    })
    assert response.status_code == 200, response.text
    events = sse_events(response.text)
    fallback_events = [event for event in events
                       if event["type"] == "model_progress"
                       and "Rama · Default handled" in event.get("label", "")]
    assert fallback_events
    tokens = "".join(event.get("text", "") for event in events
                     if event["type"] == "token")
    assert "Recovered before any saved-model output." in tokens
    done = next(event for event in events if event["type"] == "done")
    assert not done.get("error")


def test_chat_completion_skips_serial_followup_generation(client, monkeypatch):
    """Optional follow-up chips must not hold the answer's completion event."""
    import rama_server.rag.pipeline as rag_pipeline

    async def forbidden_followup(*_args, **_kwargs):
        raise AssertionError("completion must not call a second model")

    monkeypatch.setattr(rag_pipeline, "follow_up_suggestions", forbidden_followup)
    user = register(client, "fast_completion")
    response = user.req("POST", "/api/chat/stream", json={
        "question": "Give a short definition.", "use_knowledge": False,
    })
    assert response.status_code == 200, response.text
    events = sse_events(response.text)
    done = next(event for event in events if event["type"] == "done")
    assert done["follow_ups"] == []


def test_chat_requires_auth_unless_guest(app_factory):
    from fastapi.testclient import TestClient
    with TestClient(app_factory()) as c:
        assert c.post("/api/chat/stream", json={"question": "hi"}).status_code == 401
    with TestClient(app_factory(guest_chat=True)) as c:
        r = c.post("/api/chat/stream", json={"question": "hello guest mode"})
        assert r.status_code == 200
        assert "saved" not in [e["type"] for e in sse_events(r.text)]


def test_chat_rejects_foreign_conversation(client):
    alice = register(client, "alice")
    r = alice.req("POST", "/api/chat/stream", json={"question": "remember this please"})
    conv_id = sse_events(r.text)[-1]["conversation_id"]
    bob = register(client, "bob")
    assert bob.req("POST", "/api/chat/stream", json={"question": "x", "conversation_id": conv_id}).status_code == 404
    assert bob.req("GET", f"/api/conversations/{conv_id}").status_code == 404


def test_irrelevant_question_gets_no_sources(client):
    u = register(client, "alice")
    cid = _collection(u)
    _upload(u, cid, "water.txt", FACT.encode())
    r = u.req("POST", "/api/chat/stream", json={"question": "What is the best recipe for chocolate brownies today?",
                                               "collection_ids": [cid]})
    sources = next(e for e in sse_events(r.text) if e["type"] == "sources")["records"]
    assert sources == []


def test_legacy_knowledge_store_path_falls_back_to_knowledge_source(tmp_path):
    from rama_server.settings import load_settings
    src = tmp_path / "rama_data_room" / "knowledge_source" / "default"
    src.mkdir(parents=True)
    (tmp_path / "config.json").write_text(
        '{"paths": {"knowledge_store": "rama_data_room/knowledge_store/default"}}', encoding="utf-8")
    s = load_settings(None, str(tmp_path))
    assert s.knowledge_paths == [src.resolve()]

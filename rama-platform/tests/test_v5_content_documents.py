"""Plan 11 RG-00 — canonical content document service + router tests."""
import json

import pytest
from fastapi.testclient import TestClient

from rama_server.v5.content.documents import (
    ContentDocumentService, ContentValidationError, export_document,
    validate_blocks)


def _svc(tmp_path):
    return ContentDocumentService(tmp_path / "docs.sqlite3")


def _block(text="hello", btype="markdown", bid="b1"):
    return {"block_id": bid, "type": btype, "text": text}


# ------------------------------------------------------------- service

def test_create_get_roundtrip(tmp_path):
    svc = _svc(tmp_path)
    doc = svc.create(title="Note", owner_user_id="u1",
                     blocks=validate_blocks([_block("hi there")]))
    assert doc["document_id"].startswith("doc-")
    assert doc["revision"] == 1
    assert doc["scope_type"] == "personal"
    assert doc["blocks"][0]["text"] == "hi there"
    got = svc.get(doc["document_id"])
    assert got["title"] == "Note"
    svc.close()


def test_save_bumps_revision_and_merges_meta(tmp_path):
    svc = _svc(tmp_path)
    doc = svc.create(title="A", owner_user_id="u1",
                     blocks=validate_blocks([_block()]), meta={"k": 1})
    did = doc["document_id"]
    doc2 = svc.save(did, title="B",
                    blocks=validate_blocks([_block("v2", bid="b2")]),
                    meta={"k2": 2})
    assert doc2["revision"] == 2
    assert doc2["title"] == "B"
    assert doc2["meta"] == {"k": 1, "k2": 2}
    assert doc2["blocks"][0]["text"] == "v2"
    # blocks=None keeps existing
    doc3 = svc.save(did, title="C")
    assert doc3["revision"] == 3
    assert doc3["blocks"][0]["text"] == "v2"
    svc.close()


def test_validate_blocks_rejects_bad_input(tmp_path):
    with pytest.raises(ContentValidationError):
        validate_blocks("notalist")
    with pytest.raises(ContentValidationError):
        validate_blocks([{"type": "markdown"} ] * 0 + [None])
    # unknown type degrades to 'unknown', never raises
    out = validate_blocks([{"type": "hologram", "text": "x"}])
    assert out[0].type == "unknown"
    assert out[0].data["_original_type"] == "hologram"


def test_project_scope_requires_scope_user(tmp_path):
    svc = _svc(tmp_path)
    with pytest.raises(ValueError):
        svc.create(title="x", project_id="p1", blocks=[])
    doc = svc.create(title="x", project_id="p1", scope_user_id="owner1",
                     blocks=[])
    assert doc["scope_type"] == "project"
    assert doc["project_id"] == "p1"
    svc.close()


def test_list_authorized_scopes(tmp_path):
    svc = _svc(tmp_path)
    svc.create(title="mine", owner_user_id="u1", blocks=[])
    svc.create(title="theirs", owner_user_id="u2", blocks=[])
    svc.create(title="proj", project_id="p1", scope_user_id="o",
               blocks=[])
    svc.create(title="proj2", project_id="p2", scope_user_id="o",
               blocks=[])
    mine = svc.list_documents(owner_user_id="u1",
                              project_ids=["p1"])["items"]
    titles = {d["title"] for d in mine}
    assert titles == {"mine", "proj"}
    # project_id filter narrows further
    only = svc.list_documents(owner_user_id="u1", project_ids=["p1"],
                              project_id="p1")["items"]
    assert {d["title"] for d in only} == {"proj"}
    svc.close()


# ------------------------------------------------------------- export

def test_export_markdown_html_text():
    doc = {"title": "T", "blocks": [
        {"type": "markdown", "text": "**bold**"},
        {"type": "table", "data": {"columns": ["A", "B"],
                                   "rows": [["1", "2"], ["3", "4"]]}},
        {"type": "code", "text": "print(1)", "data": {"lang": "py"}},
    ]}
    md, mt = export_document(doc, "markdown")
    assert mt.startswith("text/markdown")
    assert b"| A | B |" in md and b"print(1)" in md
    html, ht = export_document(doc, "html")
    assert ht.startswith("text/html")
    assert b"<table>" in html and b"<th>A</th>" in html
    txt, tt = export_document(doc, "text")
    assert tt.startswith("text/plain")
    assert b"print(1)" in txt
    with pytest.raises(ValueError):
        export_document(doc, "rtf")


# ------------------------------------------------------------- router

from conftest import register  # noqa: E402


def _app(tmp_path):
    from rama_server.app import create_app
    from rama_server.settings import load_settings
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "paths": {"users_store": str(tmp_path / "users"),
                  "data_root": str(tmp_path / "data")},
        "model": {"backend": "echo"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1",
                                     "localhost"]},
        "v5": {"content_documents_v1": True,
               "resource_contracts_v1": True}}))
    settings = load_settings(cfg, tmp_path)
    return create_app(settings, load_model=False, import_corpus=False)


def test_router_crud_and_isolation(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        alice = register(c, "docalice")
        r = c.post("/api/v5/documents", headers=alice.h(), json={
            "title": "Alice doc",
            "blocks": [{"type": "markdown", "text": "secret"}]})
        assert r.status_code == 200, r.text
        doc = r.json()
        did = doc["document_id"]
        assert doc["revision"] == 1

        # owner reads + saves
        g = c.get(f"/api/v5/documents/{did}")
        assert g.status_code == 200 and g.json()["title"] == "Alice doc"
        s = c.put(f"/api/v5/documents/{did}", headers=alice.h(), json={
            "title": "Alice doc v2"})
        assert s.status_code == 200 and s.json()["revision"] == 2
        old_revision = c.get(f"/api/v5/documents/{did}/revisions/1")
        assert old_revision.status_code == 200
        assert old_revision.json()["revision"] == 1
        assert old_revision.json()["blocks"][0]["text"] == "secret"

        # export works
        e = c.get(f"/api/v5/documents/{did}/export?format=markdown")
        assert e.status_code == 200
        assert b"Alice doc v2" in e.content

        # list contains it
        listed = c.get("/api/v5/documents")
        assert any(i["document_id"] == did
                   for i in listed.json()["items"])

        # invalid blocks rejected (before second register replaces session)
        bad = c.post("/api/v5/documents", headers=alice.h(), json={
            "title": "bad", "blocks": [None]})
        assert bad.status_code == 422

        # second user: 404 on get/save/export, absent from list
        bob = register(c, "docbob")
        assert c.get(f"/api/v5/documents/{did}").status_code == 404
        assert c.get(f"/api/v5/documents/{did}/revisions/1").status_code == 404
        assert c.put(f"/api/v5/documents/{did}", headers=bob.h(),
                     json={"title": "hijack"}).status_code == 404
        assert c.get(f"/api/v5/documents/{did}/export").status_code == 404
        assert c.delete(f"/api/v5/documents/{did}",
                        headers=bob.h()).status_code == 404
        # alice's session was replaced by bob's register — re-login alice
        # is unnecessary for these assertions; verify list scoping with bob
        l2 = c.get("/api/v5/documents").json()["items"]
        assert not any(i["document_id"] == did for i in l2)
        c.close()


def test_router_flag_off_404(tmp_path):
    from rama_server.v5.flags import kill
    app = _app(tmp_path)
    kill("v5.content_documents")  # runtime kill switch forces OFF
    try:
        with TestClient(app) as c:
            register(c, "doccarol")
            assert c.get("/api/v5/documents").status_code == 404
            c.close()
    finally:
        from rama_server.v5.flags import _KILLED
        _KILLED.pop("v5.content_documents", None)


# ------------------------------------------------------- RG-F transforms

def test_transform_operations(tmp_path):
    from rama_server.v5.content.transform import (
        TransformRequest, apply_transform)
    blocks = [
        {"block_id": "b1", "type": "heading", "text": "T"},
        {"block_id": "b2", "type": "table",
         "data": {"columns": ["A"], "rows": [["1"]]}},
        {"block_id": "b3", "type": "paragraph", "text": "hi"},
    ]
    req = TransformRequest(operation_id="t1", operation="to_text",
                           blocks=tuple(__import__(
                               'rama_server.v5.content.protocol',
                               fromlist=['ContentBlock']).ContentBlock
                               .from_dict(b) for b in blocks))
    res = apply_transform(req)
    assert res.status == "partial" and res.lossy
    assert [b.type for b in res.blocks] == ["paragraph", "paragraph"]
    # lineage recorded
    assert res.blocks[0].provenance["transform_chain"][0]["operation"] == "to_text"
    # ids preserved for surviving blocks
    assert res.blocks[0].block_id == "b1"

    bad = TransformRequest(operation_id="t2", operation="nope",
                           blocks=req.blocks)
    res2 = apply_transform(bad)
    assert res2.status == "unsupported"


def test_transform_endpoint(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        alice = register(c, "tralice")
        r = c.post("/api/v5/documents", headers=alice.h(), json={
            "title": "T", "blocks": [
                {"type": "paragraph", "text": "one"},
                {"type": "table", "data": {"columns": ["A"],
                                           "rows": [["1"]]}},
            ]})
        did = r.json()["document_id"]
        ops = c.get("/api/v5/documents/transforms")
        assert "to_text" in ops.json()["operations"]
        t = c.post(f"/api/v5/documents/{did}/transform",
                   headers=alice.h(),
                   json={"operation": "to_text"})
        assert t.status_code == 200, t.text
        body = t.json()
        assert body["status"] == "partial" and body["lossy"]
        assert body["revision"] == 2
        # original revision preserved — get shows transformed blocks
        g = c.get(f"/api/v5/documents/{did}")
        assert all(b["type"] != "table" for b in g.json()["blocks"])
        # failed transform does not bump revision
        t2 = c.post(f"/api/v5/documents/{did}/transform",
                    headers=alice.h(),
                    json={"operation": "bogus"})
        assert t2.json()["status"] == "unsupported"
        assert c.get(f"/api/v5/documents/{did}").json()["revision"] == 2
        c.close()


# ------------------------------------------------------- RG-H exports

def _rich_doc():
    return {"title": "Export Test", "blocks": [
        {"type": "heading", "text": "Section", "data": {"level": 1}},
        {"type": "paragraph", "text": "Hello world."},
        {"type": "list", "text": "- a\n- b"},
        {"type": "table", "data": {"columns": ["Name", "Val"],
                                   "rows": [["x", "1"], ["y", "2"]]}},
        {"type": "code", "text": "print(1)", "data": {"lang": "py"}},
        {"type": "image", "data": {"src": ""}},
    ]}


def test_export_pdf_docx_xlsx():
    import io
    doc = _rich_doc()
    pdf, mt = export_document(doc, "pdf")
    assert mt == "application/pdf" and pdf[:5] == b"%PDF-"
    docx, dt = export_document(doc, "docx")
    assert "wordprocessingml" in dt and docx[:2] == b"PK"
    xlsx, xt = export_document(doc, "xlsx")
    assert "spreadsheetml" in xt and xlsx[:2] == b"PK"

    # parse back — real structural verification
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(pdf))
    txt = "\n".join(p.extract_text() or "" for p in r.pages)
    assert "Export Test" in txt and "Hello world" in txt

    from docx import Document
    d = Document(io.BytesIO(docx))
    body = "\n".join(p.text for p in d.paragraphs)
    assert "Export Test" in body and "Hello world" in body
    assert any("Section" in (c.text or "") for t in d.tables
               for row in t.rows for c in row.cells) or \
        any("Section" in p.text for p in d.paragraphs)

    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(xlsx))
    assert "Tables" in wb.sheetnames
    tws = wb["Tables"]
    vals = [str(c.value) for row in tws.iter_rows() for c in row
            if c.value is not None]
    assert "Name" in vals and "x" in vals and "y" in vals


def test_export_xlsx_no_tables_still_valid():
    import io
    from openpyxl import load_workbook
    doc = {"title": "Prose only", "blocks": [
        {"type": "paragraph", "text": "Just text."}]}
    data, _ = export_document(doc, "xlsx")
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Document"]
    texts = [str(c.value) for row in ws.iter_rows() for c in row
             if c.value]
    assert "Prose only" in texts and "Just text." in texts


def test_rich_exports_preserve_long_text_wide_tables_and_all_rows():
    import io
    from docx import Document
    from openpyxl import load_workbook
    from pypdf import PdfReader

    marker = "END-OF-REPORT-RETENTION-CHECK"
    long_text = ("Rama export content. " * 900) + marker
    columns = [f"Column {i}" for i in range(10)]
    rows = [[f"row-{i}-value-{j}" for j in range(10)] for i in range(235)]
    rows[-1][-1] = "LAST-CELL-RETENTION-CHECK"
    doc = {"title": "Round Trip", "blocks": [
        {"type": "paragraph", "text": long_text},
        {"type": "table", "data": {"columns": columns, "rows": rows}},
    ]}

    pdf, _ = export_document(doc, "pdf")
    pdf_text = "\n".join(p.extract_text() or ""
                       for p in PdfReader(io.BytesIO(pdf)).pages)
    assert marker in pdf_text
    # PDF text extraction may insert visual line breaks into long cells;
    # compare after normalizing whitespace while retaining all words.
    normalized_pdf = " ".join(pdf_text.split())
    assert "Column 9" in normalized_pdf
    assert "row-234-value-8" in normalized_pdf
    assert "LAST-CELL-RETENTION-CHECK" in "".join(normalized_pdf.split())
    assert len(PdfReader(io.BytesIO(pdf)).pages) > 1

    docx, _ = export_document(doc, "docx")
    parsed_docx = Document(io.BytesIO(docx))
    assert marker in "\n".join(p.text for p in parsed_docx.paragraphs)
    assert len(parsed_docx.tables[0].rows) == 236
    assert parsed_docx.tables[0].rows[-1].cells[-1].text == \
        "LAST-CELL-RETENTION-CHECK"

    xlsx, _ = export_document(doc, "xlsx")
    wb = load_workbook(io.BytesIO(xlsx), read_only=True)
    content = "".join(str(row[0] or "")
                       for row in wb["Document"].iter_rows(values_only=True))
    assert marker in content
    values = {str(c) for row in wb["Tables"].iter_rows(values_only=True)
              for c in row if c is not None}
    assert "Column 9" in values and "row-234-value-8" in values
    assert any("LAST-CELL-RETENTION-CHECK" in value for value in values)


def test_xlsx_splits_excel_oversized_cells_without_loss():
    import io
    from openpyxl import load_workbook
    text = "N" * 33_000 + "FINAL-CHARACTER"
    data, _ = export_document({"title": "Large", "blocks": [
        {"type": "paragraph", "text": text}]}, "xlsx")
    wb = load_workbook(io.BytesIO(data), read_only=True)
    reconstructed = "".join(str(row[0] or "") for row in
                             wb["Document"].iter_rows(values_only=True))
    assert reconstructed == "Large" + text


def test_pdf_preserves_extended_latin_unicode():
    import io
    from pypdf import PdfReader
    data, _ = export_document({"title": "Unicode", "blocks": [
        {"type": "paragraph", "text": "Unicode — € café déjà vu."}]},
        "pdf")
    extracted = "\n".join(page.extract_text() or ""
                           for page in PdfReader(io.BytesIO(data)).pages)
    assert "Unicode — € café déjà vu." in extracted


def test_pdf_embeds_and_shapes_devanagari_content():
    import io
    from pypdf import PdfReader
    data, _ = export_document({"title": "रामा", "blocks": [
        {"type": "paragraph", "text": "नेपाल परीक्षण"},
        {"type": "code", "text": "मोडेल: rama"},
        {"type": "table", "data": {
            "columns": ["नाम", "घटना"],
            "rows": [["उत्तर", "१७"]],
        }},
    ]}, "pdf")
    extracted = "\n".join(page.extract_text() or ""
                           for page in PdfReader(io.BytesIO(data)).pages)
    assert "रामा" in extracted
    assert "नेपाल परीक्षण" in extracted
    assert "मोडेल: rama" in extracted
    assert "नाम घटना" in extracted
    assert "उत्तर १७" in extracted

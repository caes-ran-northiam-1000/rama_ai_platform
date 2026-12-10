"""Plan 11 RG-G — extraction → canonical ContentBlock mapping tests."""
import json

import pytest
from fastapi.testclient import TestClient

from rama_server.v5.content.extract import (
    extraction_warning_block, normalized_document_meta,
    normalized_to_blocks)
from rama_server.v5.parse.models import (
    Block, BlockType, DocumentMeta, ExtractionReport, ExtractionStatus,
    Locator, NormalizedDocument, ParserInfo, ProvenanceRecord)


def _nd(blocks, status=ExtractionStatus.COMPLETE, **prov_kw):
    prov = ProvenanceRecord(
        source_id="src-1", content_hash="ab" * 32,
        sections_hash="cd" * 32, output_hash="ef" * 32,
        parser_name="rama_server.rag.parsers", parser_version="1",
        status=status, filename="doc.md", kind="text",
        media_type=".md", **prov_kw)
    rep = ExtractionReport(
        status=status, parser=ParserInfo(name="p", version="1"),
        block_count=len(blocks))
    return NormalizedDocument(
        source_id="src-1",
        meta=DocumentMeta(title="T", filename="doc.md"),
        blocks=blocks, report=rep, provenance=prov)


def test_heading_paragraph_list_table_code_mapping():
    nd = _nd([
        Block(type=BlockType.HEADING, text="Intro", level=2,
              locator=Locator(page=1, section="s1")),
        Block(type=BlockType.PARAGRAPH, text="Some text.",
              locator=Locator(page=1, section="s1", char_start=0,
                              char_end=9)),
        Block(type=BlockType.LIST_ITEM, text="one", level=1),
        Block(type=BlockType.LIST_ITEM, text="two", level=2),
        Block(type=BlockType.TABLE,
              text="A | B\n---|---\n1 | 2\n3 | 4"),
        Block(type=BlockType.CODE, text="x=1",
              meta={"language": "python"}),
    ])
    blocks = normalized_to_blocks(nd)
    types = [b.type for b in blocks]
    assert types == ["heading", "paragraph", "list", "table", "code"]
    # list run collapsed into markdown list preserving levels
    assert "- one" in blocks[2].text and "  - two" in blocks[2].text
    # structured table data, not flattened text
    assert blocks[3].data["columns"] == ["A", "B"]
    assert blocks[3].data["rows"] == [["1", "2"], ["3", "4"]]
    # code language preserved from section meta
    assert blocks[4].data["lang"] == "python"


def test_provenance_on_every_block():
    nd = _nd([Block(type=BlockType.PARAGRAPH, text="hi",
                    locator=Locator(page=3, section="s2",
                                    char_start=5, char_end=7),
                    meta={"record_id": "r9"})])
    b = normalized_to_blocks(nd)[0]
    p = b.provenance
    assert p["origin"] == "extraction"
    assert p["source_id"] == "src-1"
    assert p["content_hash"] == "ab" * 32
    assert p["output_hash"] == "ef" * 32
    assert p["extraction"]["method"] == "rama_server.rag.parsers"
    assert p["extraction"]["status"] == "complete"
    assert p["locator"] == {"page": 3, "section": "s2",
                            "char_start": 5, "char_end": 7}
    assert p["source_meta"]["record_id"] == "r9"
    # deterministic ids
    assert normalized_to_blocks(nd)[0].block_id == b.block_id


def test_degraded_status_warning_and_meta():
    nd = _nd([Block(type=BlockType.PARAGRAPH, text="partial")],
             status=ExtractionStatus.PARTIAL)
    warn = extraction_warning_block(nd)
    assert warn is not None and warn.type == "warning"
    assert "partial" in warn.text.lower()
    meta = normalized_document_meta(nd)
    assert meta["extraction"]["status"] == "partial"
    assert meta["source_id"] == "src-1"
    # clean extraction → no warning
    assert extraction_warning_block(_nd([])) is None


def test_failed_extraction_empty_blocks():
    nd = _nd([], status=ExtractionStatus.UNSUPPORTED)
    assert normalized_to_blocks(nd) == []
    assert extraction_warning_block(nd) is not None


# ------------------------------------------------------------- endpoint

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
               "resource_contracts_v1": True,
               "source_intake_v1": True,
               "intake_capture_v1": True}}))
    settings = load_settings(cfg, tmp_path)
    return create_app(settings, load_model=False, import_corpus=False)


def test_from_source_endpoint(tmp_path):
    from conftest import register
    app = _app(tmp_path)
    with TestClient(app) as c:
        alice = register(c, "extalice")
        # register + upload a real markdown source through intake
        r = c.post("/api/v5/intake/sources", headers={
            "X-CSRF-Token": alice.csrf,
            "X-Intake-Token": ""}, json={})
        # use the upload endpoint instead — simpler real path
        md = b"# Title\n\nHello **world**.\n\n- a\n- b\n\n| X | Y |\n|---|---|\n| 1 | 2 |\n"
        files = {"file": ("note.md", md, "text/markdown")}
        up = c.post("/api/v5/intake/sources/upload",
                    headers={"X-CSRF-Token": alice.csrf},
                    files=files, data={"name": "note"})
        assert up.status_code in (200, 201), up.text
        sid = up.json()["source"]["source_id"] \
            if "source" in up.json() else up.json()["source_id"]
        # capture the upload so a snapshot exists
        cap = c.post(f"/api/v5/intake/sources/{sid}/capture",
                     headers={"X-CSRF-Token": alice.csrf})
        assert cap.status_code == 200, cap.text

        # from-source → canonical document
        r = c.post("/api/v5/documents/from-source",
                   headers={"X-CSRF-Token": alice.csrf},
                   json={"source_id": sid, "title": "Extracted note"})
        assert r.status_code == 200, r.text
        doc = r.json()
        assert doc["title"] == "Extracted note"
        types = [b["type"] for b in doc["blocks"]]
        assert "heading" in types and "list" in types and "table" in types
        # provenance survived into persisted blocks
        prov = doc["blocks"][0]["provenance"]
        assert prov["origin"] == "extraction"
        assert prov["source_id"] == sid
        assert "content_hash" in prov or "output_hash" in prov
        # document meta carries extraction summary
        assert doc["meta"]["extraction"]["status"] in (
            "complete", "partial", "text_only")

        # reload → same blocks (persistence roundtrip)
        g = c.get(f"/api/v5/documents/{doc['document_id']}")
        assert g.json()["blocks"] == doc["blocks"]

        # second user cannot extract alice's source
        bob = register(c, "extbob")
        r2 = c.post("/api/v5/documents/from-source",
                    headers={"X-CSRF-Token": bob.csrf},
                    json={"source_id": sid})
        assert r2.status_code in (403, 404)
        c.close()

"""WP-14 tests — V5 document normalization, blocks, provenance, safety."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from rama_server.v5.parse import (
    BlockType,
    ExtractionStatus,
    NormalizedDocument,
    ProvenanceStore,
    normalize_file,
    normalize_sections,
    sections_to_blocks,
    try_normalize_file,
)
from rama_server.v5.parse.models import SCHEMA_VERSION


# ---------------------------------------------------------------- fixtures

def _minimal_pdf(text_lines: list[str]) -> bytes:
    """Hand-built single-page PDF with extractable Helvetica text."""
    cmds = ["BT /F1 18 Tf 72 720 Td"]
    first = True
    for line in text_lines:
        esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        cmds.append((" " if first else " 0 -30 Td ") + f"({esc}) Tj")
        first = False
    cmds.append("ET")
    stream = "\n".join(cmds).encode()
    objs = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
        b"/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref))
    return out


MD_DOC = """# Title One

Intro paragraph here.

## Section A

- item one
- item two

| Col A | Col B |
|-------|-------|
| 1     | 2     |

```python
print("hi")
```

Closing paragraph.
"""


# ---------------------------------------------------------------- markdown

def test_markdown_blocks_typed(tmp_path):
    f = tmp_path / "doc.md"
    f.write_text(MD_DOC, encoding="utf-8")
    doc = normalize_file(f)
    assert isinstance(doc, NormalizedDocument)
    assert doc.schema_version == SCHEMA_VERSION
    types = [b.type for b in doc.blocks]
    assert BlockType.HEADING in types
    assert BlockType.LIST_ITEM in types
    assert BlockType.TABLE in types
    assert BlockType.CODE in types
    assert BlockType.PARAGRAPH in types
    headings = [b for b in doc.blocks if b.type == BlockType.HEADING]
    assert headings[0].text == "Title One" and headings[0].level == 1
    assert headings[1].text == "Section A" and headings[1].level == 2
    code = next(b for b in doc.blocks if b.type == BlockType.CODE)
    assert 'print("hi")' in code.text
    table = next(b for b in doc.blocks if b.type == BlockType.TABLE)
    assert "Col A" in table.text and "| 1" in table.text


def test_markdown_locators_and_meta(tmp_path):
    f = tmp_path / "doc.md"
    f.write_text(MD_DOC, encoding="utf-8")
    doc = normalize_file(f)
    for b in doc.blocks:
        assert b.locator.section is not None
        assert b.locator.page is None  # text kind has no pages
    # source identity round-trips into meta + provenance
    assert doc.provenance.source_id == doc.source_id == doc.meta.source_id
    assert doc.meta.filename == "doc.md"


def test_plain_text(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("First paragraph.\n\nSecond paragraph.\n", encoding="utf-8")
    doc = normalize_file(f)
    assert all(b.type == BlockType.PARAGRAPH for b in doc.blocks)
    assert len(doc.blocks) == 2
    assert doc.report.status == ExtractionStatus.COMPLETE


# ---------------------------------------------------------------- binary reuse

def test_pdf_fixture_normalizes(tmp_path):
    f = tmp_path / "paper.pdf"
    f.write_bytes(_minimal_pdf(["Hello Rama PDF", "Second line here"]))
    doc = normalize_file(f)
    assert doc.provenance.kind == "pdf"
    assert doc.provenance.page_count == 1
    texts = " ".join(b.text for b in doc.blocks)
    assert "Hello Rama PDF" in texts and "Second line here" in texts
    # every block carries the page locator
    assert all(b.locator.page == 1 for b in doc.blocks)


def test_docx_fixture_normalizes(tmp_path):
    docx = pytest.importorskip("docx")
    f = tmp_path / "report.docx"
    d = docx.Document()
    d.add_heading("Quarterly Report", level=1)
    d.add_paragraph("Revenue grew.")
    table = d.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Metric"
    table.rows[0].cells[1].text = "Value"
    table.rows[1].cells[0].text = "Revenue"
    table.rows[1].cells[1].text = "42"
    d.save(f)
    doc = normalize_file(f)
    assert doc.provenance.kind == "docx"
    types = [b.type for b in doc.blocks]
    assert BlockType.HEADING in types
    assert BlockType.TABLE in types
    headings = [b for b in doc.blocks if b.type == BlockType.HEADING]
    assert any("Quarterly Report" in b.text for b in headings)


# ---------------------------------------------------------------- adapter

def test_adapter_on_raw_ingest_sections():
    """normalize_sections consumes parse_file-shaped output directly —
    this is the adapter contract for existing ingest results."""
    sections = [
        {"text": "Page one text.\n\nMore on page one.", "page": 1},
        {"text": "Page two text.", "page": 2, "heading": "Appendix"},
    ]
    doc = normalize_sections(sections, filename="scan.pdf", kind="pdf",
                             source_id="src-1", content_hash="abc123")
    assert doc.source_id == "src-1"
    assert doc.provenance.content_hash == "abc123"
    assert doc.provenance.page_count == 2
    assert doc.report.section_count == 2
    pages = {b.locator.page for b in doc.blocks}
    assert pages == {1, 2}
    appendix = [b for b in doc.blocks if b.locator.section == "Appendix"]
    assert appendix and all(b.locator.page == 2 for b in appendix)


def test_adapter_preserves_record_meta():
    sections = [{"text": "Q: What?\nA: This.", "record": True,
                 "record_id": "r1", "question": "What?"}]
    doc = normalize_sections(sections, filename="qa.jsonl", kind="jsonl")
    assert doc.blocks[0].meta["record"] is True
    assert doc.blocks[0].meta["record_id"] == "r1"
    assert doc.blocks[0].meta["question"] == "What?"


def test_sections_to_blocks_direct():
    blocks = sections_to_blocks([{"text": "# H\n\nbody", "page": 3}],
                                kind="text", filename="x.md")
    assert blocks[0].type == BlockType.HEADING
    assert blocks[1].type == BlockType.PARAGRAPH
    assert blocks[0].locator.page == 3


# ---------------------------------------------------------------- provenance

def test_provenance_record_fields(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("hello world", encoding="utf-8")
    doc = normalize_file(f, source_id="src-fixed")
    p = doc.provenance
    assert p.source_id == "src-fixed"
    assert len(p.content_hash) == 64      # sha256 hex of raw input
    assert len(p.output_hash) == 64       # sha256 hex of canonical blocks
    assert p.parser_name == "rama_server.rag.parsers"
    assert p.parser_version
    assert p.status == ExtractionStatus.COMPLETE
    assert p.filename == "a.txt"
    # output hash is deterministic for identical input
    doc2 = normalize_file(f, source_id="src-fixed-2")
    assert doc2.provenance.output_hash == p.output_hash
    assert doc2.provenance.content_hash == p.content_hash


def test_provenance_store_roundtrip(tmp_path):
    store = ProvenanceStore(tmp_path / "v5_parse.sqlite3")
    try:
        f = tmp_path / "b.md"
        f.write_text(MD_DOC, encoding="utf-8")
        doc = normalize_file(f, document_id="doc-1")
        store.record("doc-1", doc.provenance,
                     payload=doc.model_dump(mode="json"))
        row = store.get("doc-1")
        assert row is not None
        assert row["document_id"] == "doc-1"
        assert row["source_id"] == doc.source_id
        assert row["content_hash"] == doc.provenance.content_hash
        assert row["output_hash"] == doc.provenance.output_hash
        assert row["status"] == ExtractionStatus.COMPLETE.value
        assert row["parser_name"] == "rama_server.rag.parsers"
        assert isinstance(row["warnings"], list)
        # full normalized payload persisted
        assert row["payload"]["schema_version"] == SCHEMA_VERSION
        assert len(row["payload"]["blocks"]) == len(doc.blocks)
        # reprocess -> upsert keeps one row, updates payload
        doc.provenance = doc.provenance.model_copy(
            update={"relation": "reprocessed_from"})
        store.record("doc-1", doc.provenance)
        assert store.get("doc-1")["relation"] == "reprocessed_from"
        # lookup by source id / content hash
        assert store.get_by_source_id(doc.source_id)[0]["document_id"] == "doc-1"
        assert store.get_by_content_hash(doc.provenance.content_hash)
    finally:
        store.close()


def test_provenance_store_persists_across_instances(tmp_path):
    db = tmp_path / "v5_parse.sqlite3"
    s1 = ProvenanceStore(db)
    prov = {"source_id": "s", "content_hash": "c" * 64, "output_hash": "o" * 64,
            "parser_name": "p", "parser_version": "1",
            "status": "complete", "warnings": []}
    s1.record("d1", prov)
    s1.close()
    s2 = ProvenanceStore(db)
    try:
        assert s2.get("d1")["content_hash"] == "c" * 64
    finally:
        s2.close()


# ---------------------------------------------------------------- malformed safety

def test_fake_pdf_rejected_safely(tmp_path):
    f = tmp_path / "fake.pdf"
    f.write_text("this is not a pdf", encoding="utf-8")
    doc = try_normalize_file(f)
    assert doc.report.status == ExtractionStatus.FAILED
    assert doc.blocks == []
    assert doc.provenance.status == ExtractionStatus.FAILED
    assert doc.provenance.warnings
    from rama_server.rag.parsers import ParseError
    with pytest.raises(ParseError):
        normalize_file(f)


def test_unsupported_extension_fails_honestly(tmp_path):
    f = tmp_path / "blob.xyz"
    f.write_bytes(b"\x00\x01\x02")
    doc = try_normalize_file(f)
    assert doc.report.status == ExtractionStatus.FAILED
    assert "Unsupported file type" in doc.provenance.warnings[0]


def test_binary_with_text_extension_rejected(tmp_path):
    f = tmp_path / "evil.txt"
    f.write_bytes(b"\x00\x01\x02\x03binary\x00")
    doc = try_normalize_file(f)
    assert doc.report.status == ExtractionStatus.FAILED


def test_empty_sections_text_only(tmp_path):
    doc = normalize_sections([], filename="empty.txt", kind="text")
    assert doc.report.status == ExtractionStatus.TEXT_ONLY
    assert doc.blocks == []
    assert doc.provenance.output_hash  # still a valid hash of []


def test_serialization_roundtrip(tmp_path):
    f = tmp_path / "doc.md"
    f.write_text(MD_DOC, encoding="utf-8")
    doc = normalize_file(f)
    payload = json.loads(doc.model_dump_json())
    again = NormalizedDocument.model_validate(payload)
    assert again.source_id == doc.source_id
    assert len(again.blocks) == len(doc.blocks)
    assert again.provenance.content_hash == doc.provenance.content_hash

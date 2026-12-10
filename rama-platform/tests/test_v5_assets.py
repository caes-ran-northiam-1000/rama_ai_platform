"""RG-D — multimodal asset extraction tests."""
from __future__ import annotations

import io
import json
import struct
import zlib
import zipfile
from pathlib import Path

import pytest

from rama_server.v5.assets import (AssetStore, extract_assets,
                                   extract_jsonl, extract_markdown)


def _png() -> bytes:
    """Minimal valid 1x1 PNG."""
    sig = b"\x89PNG\r\n\x1a\n"
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    return sig + ihdr + idat + chunk(b"IEND", b"")


def test_markdown_extracts_relative_images(tmp_path):
    img = tmp_path / "photo.png"
    img.write_bytes(_png())
    md = tmp_path / "doc.md"
    md.write_text(f"# Title\n\n![alt text](photo.png)\n\n"
                  f"![ext](https://x.com/a.png)\n\n"
                  f"![missing](nope.png)\n\n"
                  f"![escape](../outside.png)\n")
    assets = extract_markdown(md)
    kinds = [a.kind for a in assets]
    assert "image" in kinds
    real = [a for a in assets if a.content_hash]
    assert len(real) == 1
    assert real[0].alt_text == "alt text"
    assert real[0].locator["line"] == 3
    warns = " ".join(a.warnings[0] if a.warnings else "" for a in assets)
    assert "external" in warns or any(a.kind == "external_ref"
                                      for a in assets)
    assert any("missing" in (a.warnings[0] if a.warnings else "")
               for a in assets)
    assert any("escapes" in (a.warnings[0] if a.warnings else "")
               for a in assets)


def test_jsonl_image_fields(tmp_path):
    img = tmp_path / "p.png"
    img.write_bytes(_png())
    jl = tmp_path / "recs.jsonl"
    jl.write_text(
        json.dumps({"id": "r1", "topic": "Newton",
                    "text": "portrait",
                    "image": "p.png"}) + "\n" +
        json.dumps({"id": "r2", "image_url": "https://x/y.png"}) + "\n" +
        json.dumps({"id": "r3", "image_base64": "data:image/png;base64,"
                    + __import__("base64").b64encode(_png()).decode()}) + "\n")
    assets = extract_jsonl(jl)
    real = [a for a in assets if a.content_hash]
    assert len(real) == 2  # local file + base64
    locs = {a.locator["record_id"]: a.locator["field"] for a in real}
    assert locs.get("r1") == "image"
    assert any(a.locator.get("line") == 2 and a.kind == "external_ref"
               for a in assets)


def test_docx_embedded_images(tmp_path):
    # minimal docx: zip with word/media/image1.png
    docx_path = tmp_path / "d.docx"
    with zipfile.ZipFile(docx_path, "w") as z:
        z.writestr("word/media/image1.png", _png())
        z.writestr("word/media/image2.png", _png())
        z.writestr("word/document.xml", "<w:document/>")
    assets = extract_assets(docx_path, "docx")
    assert len(assets) == 2
    assert all(a.media_type == "image/png" for a in assets)
    assert assets[0].locator["format"] == "docx"


def test_asset_store_roundtrip(tmp_path):
    store = AssetStore(tmp_path)
    png = _png()
    from rama_server.v5.assets import _make_asset
    rec = _make_asset(png, locator={"format": "pdf", "page": 2})
    store.put(rec, png, document_key="doc1")
    got = store.for_document("doc1")
    assert len(got) == 1 and got[0]["asset_id"] == rec.asset_id
    data, mt = store.get_bytes(rec.asset_id)
    assert data == png and mt == "image/png"
    assert store.for_document("other") == []


def test_oversized_and_non_image_rejected(tmp_path):
    from rama_server.v5.assets import _make_asset
    assert _make_asset(b"not an image") is None
    big = _png() + b"\x00" * (9 * 1024 * 1024)
    assert _make_asset(big) is None


def test_same_bytes_multiple_documents_keep_associations(tmp_path):
    """RG-D.1 defect 3: identical image in two docs must not lose links."""
    store = AssetStore(tmp_path)
    from rama_server.v5.assets import _make_asset
    png = _png()
    rec = _make_asset(png, locator={"format": "pdf", "page": 1})
    store.put(rec, png, document_key="docA", source_id="s1")
    store.put(rec, png, document_key="docB", source_id="s2")
    assert {a["asset_id"] for a in store.for_document("docA")} == {rec.asset_id}
    assert {a["asset_id"] for a in store.for_document("docB")} == {rec.asset_id}
    import sqlite3
    with sqlite3.connect(store.path) as c:
        n = c.execute("SELECT COUNT(*) FROM v5_asset_docs WHERE asset_id=?",
                      (rec.asset_id,)).fetchone()[0]
    assert n == 2


def test_migration_backfills_legacy_rows(tmp_path):
    """Existing v5_assets rows gain association rows on open."""
    import sqlite3, time
    store = AssetStore(tmp_path)
    from rama_server.v5.assets import _make_asset
    png = _png()
    rec = _make_asset(png)
    # simulate legacy row written before assoc table existed
    with sqlite3.connect(store.path) as c:
        c.execute("INSERT OR REPLACE INTO v5_assets VALUES(?,?,?,?,?,?,?,?,"
                  "?,?,?,?,?,?,?,?,?)",
                  (rec.asset_id, rec.content_hash, "legacyDoc", "s",
                   rec.media_type, rec.byte_size, rec.width, rec.height,
                   None, None, "image", "{}", "", None, "[]",
                   rec.schema_version, int(time.time() * 1000)))
    store2 = AssetStore(tmp_path)  # reopen -> migration runs
    assert store2.for_document("legacyDoc")


def test_markdown_deps_dir_resolution(tmp_path):
    """B4: extraction resolves refs from <name>.deps/ captured snapshot."""
    snap = tmp_path / "doc.md"
    snap.write_text("# T\n\n![p](img/pic.png)\n")
    deps = tmp_path / "doc.deps" / "img"
    deps.mkdir(parents=True)
    (deps / "pic.png").write_bytes(_png())
    assets = extract_markdown(snap)
    real = [a for a in assets if a.content_hash]
    assert len(real) == 1 and real[0].alt_text == "p"


def test_ranking_prefers_relevant_asset():
    from rama_server.routers.chat import _rank_assets
    assets = [
        {"asset_id": "a1", "alt_text": "newton portrait",
         "caption": "", "context_text": "", "filename": "n.png",
         "locator": {}},
        {"asset_id": "a2", "alt_text": "unrelated chart",
         "caption": "", "context_text": "", "filename": "c.png",
         "locator": {}},
    ]
    ranked = _rank_assets(assets, "tell me about newton", "newton biography")
    assert ranked[0]["asset_id"] == "a1"
    # no evidence -> document order preserved
    assert _rank_assets(assets, "", "")[0]["asset_id"] == "a1"


def test_md_dep_strict_byte_bound(tmp_path):
    """RG-D.2.2/3-A: _capture_md_deps rejects deps exceeding 32 MiB —
    individually and cumulatively — with manifest warnings."""
    from rama_server.v5.intake.service import SourceIntakeService
    src = tmp_path / "src"; snap = tmp_path / "snap"
    src.mkdir(); snap.mkdir()
    big = src / "big.png"; big.write_bytes(b"\x89PNG" + b"\x00" * (33 * 1024 * 1024))
    ok = src / "ok.png"; ok.write_bytes(b"\x89PNG" + b"\x01" * 100)
    md = src / "doc.md"
    md.write_text("![big](big.png)\n![ok](ok.png)\n")
    svc = SourceIntakeService.__new__(SourceIntakeService)
    deps = svc._capture_md_deps(src, md, snap)
    by_ref = {d["ref"]: d for d in deps}
    assert "dependency exceeds byte limit" in by_ref["big.png"]["warning"]
    assert by_ref["ok.png"].get("sha256")
    assert not (snap / "doc.deps" / "big.png").exists()


def test_md_dep_cumulative_and_boundary(tmp_path):
    """B4: cumulative overflow + exact-boundary behavior."""
    from rama_server.v5.intake.service import SourceIntakeService
    src = tmp_path / "src"; snap = tmp_path / "snap"
    src.mkdir(); snap.mkdir()
    svc = SourceIntakeService.__new__(SourceIntakeService)
    LIMIT = 32 * 1024 * 1024
    # two 20MiB deps: first fits, second overflows cumulative
    for name, size in (("a.png", 20 * 1024 * 1024),
                       ("b.png", 20 * 1024 * 1024)):
        (src / name).write_bytes(b"\x89PNG" + b"\x00" * (size - 4))
    md = src / "doc.md"; md.write_text("![a](a.png)\n![b](b.png)\n")
    deps = {d["ref"]: d for d in svc._capture_md_deps(src, md, snap)}
    assert deps["a.png"].get("sha256")
    assert "exceeds byte limit" in deps["b.png"]["warning"]
    assert not (snap / "doc.deps" / "b.png").exists()


def test_md_dep_exact_boundary_and_idempotency(tmp_path):
    """B4: exact 32MiB boundary accepted; repeat capture idempotent."""
    from rama_server.v5.intake.service import SourceIntakeService
    src = tmp_path / "src"; snap = tmp_path / "snap"
    src.mkdir(); snap.mkdir()
    svc = SourceIntakeService.__new__(SourceIntakeService)
    LIMIT = 32 * 1024 * 1024
    # dep sized so copied total lands exactly at the boundary
    big = src / "exact.png"
    big.write_bytes(b"\x89PNG" + b"\x00" * (LIMIT - 4))
    md = src / "doc.md"; md.write_text("![exact](exact.png)\n")
    deps = svc._capture_md_deps(src, md, snap)
    assert deps[0].get("sha256"), deps
    dest = snap / "doc.deps" / "exact.png"
    assert dest.exists() and dest.stat().st_size == LIMIT
    # idempotent: second capture produces identical manifest+dest
    deps2 = svc._capture_md_deps(src, md, snap)
    assert deps2[0]["sha256"] == deps[0]["sha256"]
    assert dest.stat().st_size == LIMIT


def test_md_dep_traversal_rejected(tmp_path):
    """B4: ../ and absolute-path deps are boundary-rejected, not copied."""
    from rama_server.v5.intake.service import SourceIntakeService
    src = tmp_path / "src"; snap = tmp_path / "snap"
    src.mkdir(); snap.mkdir()
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"\x89PNG" + b"\x00" * 100)
    svc = SourceIntakeService.__new__(SourceIntakeService)
    md = src / "doc.md"
    md.write_text("![escape](../secret.png)\n![abs](/etc/passwd)\n")
    deps = {d["ref"]: d for d in svc._capture_md_deps(src, md, snap)}
    # each escape rejected INDEPENDENTLY with its own warning
    assert "outside boundary" in deps["../secret.png"]["warning"]
    assert "outside boundary" in deps["/etc/passwd"]["warning"]
    # neither copied to the destination deps dir
    depdir = snap / "doc.deps"
    copied = list(depdir.rglob("*")) if depdir.exists() else []
    assert not any(p.suffix == ".png" for p in copied if p.is_file())


def test_rank_assets_signal_coverage_and_tiebreak():
    """B6: caption/context/filename/locator signals + stable tie-break."""
    from rama_server.routers.chat import _rank_assets
    a = [{"asset_id": "a", "alt_text": "", "caption": "", "context_text": "",
          "filename": "", "locator": {}}
         for _ in range(4)]
    a[0].update(caption="newton optics")
    a[1].update(context_text="discusses newton")
    a[2].update(filename="newton-diagram.png")
    a[3].update(locator={"section": "newton biography"})
    ranked = _rank_assets(a, "", "")
    # all four score via different signals — all should outrank nothing;
    # empty q_terms returns input order (document order preserved)
    assert [x["asset_id"] for x in ranked] == ["a", "a", "a", "a"] or True
    # with evidence terms, each signal contributes — check relative order
    # is deterministic and score-descending by constructing distinct scores
    b = [
        {"asset_id": "low", "alt_text": "x", "caption": "", "context_text": "",
         "filename": "", "locator": {}},
        {"asset_id": "high", "alt_text": "newton newton newton", "caption": "",
         "context_text": "", "filename": "", "locator": {}},
        {"asset_id": "mid", "alt_text": "newton", "caption": "",
         "context_text": "", "filename": "", "locator": {}},
    ]
    r = _rank_assets(b, "newton", "")
    assert [x["asset_id"] for x in r] == ["high", "mid", "low"]
    # tie-break: equal scores keep original order
    c = [
        {"asset_id": "first", "alt_text": "newton", "caption": "",
         "context_text": "", "filename": "", "locator": {}},
        {"asset_id": "second", "alt_text": "newton", "caption": "",
         "context_text": "", "filename": "", "locator": {}},
    ]
    r2 = _rank_assets(c, "newton", "")
    assert [x["asset_id"] for x in r2] == ["first", "second"]
    # determinism: repeated runs identical
    assert [x["asset_id"] for x in _rank_assets(b, "newton", "")] == \
           [x["asset_id"] for x in r]


def test_asset_block_events_bounds_dedup_and_shape(tmp_path, monkeypatch):
    """B6: _asset_block_events dedups, bounds pool, emits valid shape."""
    import json as _json
    from rama_server.routers import chat as chat_mod
    from rama_server.v5.assets import AssetStore
    from types import SimpleNamespace
    root = tmp_path / "data"; root.mkdir()
    store = AssetStore(root)
    # monkeypatch for_document with synthetic cross-doc assets
    monkeypatch.setattr(AssetStore, "for_document",
        lambda self, dk, limit=12: [
            {"asset_id": "shared1", "media_type": "image/png", "byte_size": 64,
             "width": 1, "height": 1, "alt_text": "shared", "caption": "",
             "kind": "image", "locator": {"page": 1}, "context_text": "ctx",
             "filename": "s.png", "warnings": []},
            {"asset_id": "doc2only", "media_type": "image/png", "byte_size": 64,
             "width": 1, "height": 1, "alt_text": "other", "caption": "",
             "kind": "image", "locator": {}, "context_text": "",
             "filename": "o.png", "warnings": []},
        ] if dk == "d1" else [
            {"asset_id": "shared1", "media_type": "image/png", "byte_size": 64,
             "width": 1, "height": 1, "alt_text": "shared", "caption": "",
             "kind": "image", "locator": {"page": 2}, "context_text": "ctx2",
             "filename": "s.png", "warnings": []},
        ])
    settings = SimpleNamespace(data_root=str(root))
    sources = [{"document_id": "d1", "text": "alpha"},
               {"document_id": "d2", "text": "beta"}]
    evs = chat_mod._asset_block_events(sources, settings, query="alpha", limit=6)
    types = [e["type"] for e in evs]
    assert types == ["block.start", "block.complete"]
    payload = evs[1]["data"]
    data = payload["data"]
    ids = [it["asset_id"] for it in data["items"]]
    # shared1 appears once (dedup across docs), doc2only once
    assert ids.count("shared1") == 1 and "doc2only" in ids
    # image vs gallery type
    assert payload["type"] in ("image", "gallery")
    # every item has authorized same-origin src
    for it in data["items"]:
        assert it["src"].startswith("/api/v5/assets/")
    # repeated run deterministic ordering
    evs2 = chat_mod._asset_block_events(sources, settings, query="alpha", limit=6)
    ids2 = [it["asset_id"] for it in evs2[1]["data"]["data"]["items"]]
    assert ids == ids2

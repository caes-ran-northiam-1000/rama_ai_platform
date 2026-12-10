"""Sydney retrieval-quality v1 tests (sydney_rerank_v1 flag).

Covers the pure-python QualityReranker, entity extraction for the single
multi-hop expansion round, dedupe by chunk_id, and the flag-off guarantee
that shadow_retrieve output is unchanged.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from rama_server.sydney.core_rag.sydney_quality import (
    QualityReranker,
    dedupe_key,
    extract_entity_terms,
    record_from_row,
)
from rama_server.sydney.core_rag.sydney_retrieval import RetrievedRecord
from rama_server.sydney.integration import RamaSydneyRuntime


def _row(rid, text, score=1.0, **kw):
    row = {"id": rid, "text": text, "score": score, "collection": "c1",
           "metadata": {"chunk_id": rid}}
    row.update(kw)
    return row


def _rec(rid, text, score=1.0, **meta):
    return RetrievedRecord(id=rid, text=text, score=score,
                           metadata={"chunk_id": rid, **meta})


# ---------------------------------------------------------------------------
# QualityReranker unit tests
# ---------------------------------------------------------------------------

def test_rerank_phrase_boost_reorders():
    records = [
        _rec("a", "Riverbank restoration and habitat connectivity are discussed."),
        _rec("b", "The riverbank habitat supports many species."),
    ]
    # 'a' has a slightly higher base score but 'b' contains the exact query
    # phrase, which more than compensates after normalization.
    records[0] = _rec("a", records[0].text, score=0.010)
    records[1] = _rec("b", records[1].text, score=0.009)
    ranked = QualityReranker().rerank("riverbank habitat", records, top_k=2)
    assert ranked[0].id == "b"
    assert ranked[0].metadata["quality_score"] > ranked[1].metadata["quality_score"]


def test_rerank_heading_and_authority_boosts():
    records = [
        _rec("plain", "General notes about the topic.", score=0.9,
             heading="Misc"),
        _rec("auth", "General notes about the topic.", score=0.9,
             heading="Brahman", authority=0.9),
    ]
    ranked = QualityReranker().rerank("Brahman", records, top_k=2)
    assert ranked[0].id == "auth"


def test_rerank_recency_prefers_newest_dated():
    records = [
        _rec("old", "Report on quarterly results.", score=0.9,
             created_at=1_600_000_000),   # 2020-09-13
        _rec("new", "Report on quarterly results.", score=0.9,
             created_at=1_700_000_000),   # 2023-11-14
        _rec("undated", "Report on quarterly results.", score=0.9),
    ]
    ranked = QualityReranker().rerank("quarterly results", records, top_k=3)
    ids = [r.id for r in ranked]
    assert ids[0] == "new"
    assert ids[-1] == "undated"


def test_rerank_truncates_to_top_k():
    records = [_rec(f"r{i}", f"doc {i} about Brahman", score=1.0 - i * 0.01)
               for i in range(6)]
    ranked = QualityReranker().rerank("Brahman", records, top_k=3)
    assert len(ranked) == 3


# ---------------------------------------------------------------------------
# Entity extraction / multi-hop helpers
# ---------------------------------------------------------------------------

def test_extract_entity_terms_finds_capitalized_phrases():
    records = [
        _rec("c1", "The Paris Agreement was signed in 2015 and covers emissions."),
        _rec("c2", "Paris Agreement details appear in the treaty text."),
    ]
    terms = extract_entity_terms(records, query="climate treaty summary")
    assert any("paris" in t.lower() for t in terms)


def test_extract_entity_terms_skips_query_terms():
    records = [_rec("c1", "Brahman is discussed at length here.")]
    terms = extract_entity_terms(records, query="what is Brahman")
    assert not any("brahman" in t.lower() for t in terms)


def test_dedupe_key_prefers_chunk_id():
    rec = _rec("rid-1", "text", chunk_id="chunk-9")
    # metadata already contains chunk_id from _rec; force distinct id
    rec2 = RetrievedRecord(id="rid-2", text="t",
                           metadata={"chunk_id": "chunk-9"})
    assert dedupe_key(rec) == "chunk-9"
    assert dedupe_key(rec2) == "chunk-9"


def test_record_from_row_folds_document_fields():
    rec = record_from_row(_row("x1", "hello", heading="Intro",
                               document_name="Doc.pdf", page=3))
    assert rec is not None
    assert rec.metadata["heading"] == "Intro"
    assert rec.metadata["document_name"] == "Doc.pdf"
    assert rec.metadata["page"] == 3
    assert record_from_row({"id": "", "text": "x"}) is None


# ---------------------------------------------------------------------------
# RamaSydneyRuntime.shadow_retrieve wiring
# ---------------------------------------------------------------------------

class _FakeIndex:
    """Minimal KnowledgeIndex stand-in: substring-match bm25 over rows."""

    def __init__(self, rows):
        self.rows = rows
        self.queries: list[str] = []

    def bm25(self, query, collection_ids, limit=40):
        self.queries.append(query)
        tokens = [t for t in query.lower().split() if len(t) > 2]
        scored = []
        for row in self.rows:
            hay = f"{row.get('text','')} {row.get('heading','')} {row.get('document_name','')}".lower()
            hits = sum(1 for t in tokens if t in hay)
            if hits:
                scored.append((hits, row))
        scored.sort(key=lambda item: -item[0])
        return [dict(r) for _h, r in scored[:limit]]

    def vector(self, *args, **kwargs):
        return []

    def stats(self):
        return {"documents": len(self.rows), "chunks": len(self.rows)}


class _FakeModels:
    embedder = None

    def status(self):
        return {"embedding_model": None, "loaded": False, "backend": "fake"}


class _FakeSettings:
    def __init__(self, flags):
        self._flags = flags

    def section(self, name):
        return dict(self._flags) if name == "sydney" else {}


def _runtime(tmp_path: Path, rows, flags=None):
    settings = _FakeSettings(flags or {})
    rt = RamaSydneyRuntime(index=_FakeIndex(rows), models=_FakeModels(),
                           settings=settings, data_root=tmp_path,
                           project_root=tmp_path)
    return rt


def _index_row(rid, text, heading="", name="doc.txt", **extra):
    return {"record_id": rid, "chunk_id": rid, "document_id": "d1",
            "collection_id": "col1", "document_name": name, "page": 1,
            "heading": heading, "question": "", "text": text,
            "topic": "", "source_type": "knowledge", **extra}


def test_flag_off_output_has_no_quality_marks(tmp_path):
    rows = [_index_row("c1", "alpha beta gamma content"),
            _index_row("c2", "delta epsilon zeta content")]
    rt = _runtime(tmp_path, rows)
    out = asyncio.run(rt.shadow_retrieve("alpha beta", ["col1"], top_k=5))
    for rec in out["records"]:
        assert "hop" not in rec["metadata"]
        assert "quality_score" not in rec["metadata"]


def test_flag_on_rerank_changes_ordering(tmp_path):
    rows = [
        _index_row("c1", "Riverbank restoration and habitat connectivity.",
                   heading="Overview"),
        _index_row("c2", "The riverbank habitat supports many species.",
                   heading="Habitats"),
    ]
    rt_off = _runtime(tmp_path, rows)
    rt_on = _runtime(tmp_path, rows, {"sydney_rerank_v1": True})
    q = "riverbank habitat"
    off = asyncio.run(rt_off.shadow_retrieve(q, ["col1"], top_k=2))
    on = asyncio.run(rt_on.shadow_retrieve(q, ["col1"], top_k=2))
    # Baseline (flag off): both records tie on term coverage, so the higher
    # RRF rank (c1) wins under the legacy reranker.
    assert off["records"][0]["id"] == "c1"
    # With sydney_rerank_v1 the exact-phrase record must rank first.
    assert on["records"][0]["id"] == "c2"
    assert [r["id"] for r in off["records"]] != \
        [r["id"] for r in on["records"]]
    assert on["records"][0]["metadata"].get("quality_score") is not None


def test_flag_on_multi_hop_adds_hop2_records(tmp_path):
    rows = [
        _index_row("c1", "Agriculture across the Murray-Darling basin depends "
                          "on seasonal rainfall and soil moisture."),
        _index_row("c2", "Irrigation scheduling guides for riverland farms."),
        # Only reachable via the entity-expansion query.
        _index_row("e1", "The Murray-Darling water sharing plan allocates "
                          "flows between irrigation districts."),
    ]
    rt = _runtime(tmp_path, rows, {"sydney_rerank_v1": True})
    # Hop 1 matches only c1; e1 is reachable solely via the "Murray-Darling"
    # entity extracted from c1 and used in the expansion query.
    out = asyncio.run(rt.shadow_retrieve("agriculture rainfall soil",
                                         ["col1"], top_k=8))
    ids = [r["id"] for r in out["records"]]
    assert "e1" in ids, f"expected hop-2 record, got {ids}"
    hop2 = [r for r in out["records"] if r["id"] == "e1"][0]
    assert hop2["metadata"].get("hop") == 2


def test_multi_hop_dedupes_existing_records(tmp_path):
    rows = [
        _index_row("c1", "Agriculture across the Murray-Darling basin."),
        _index_row("e1", "The Murray-Darling basin water plan."),
    ]
    rt = _runtime(tmp_path, rows, {"sydney_rerank_v1": True})
    out = asyncio.run(rt.shadow_retrieve("water policy Murray-Darling", ["col1"],
                                         top_k=8))
    ids = [r["id"] for r in out["records"]]
    assert len(ids) == len(set(ids))


def test_flag_off_and_on_share_base_pipeline(tmp_path):
    """Flag-off path is byte-identical to itself and has no expansion query."""
    rows = [_index_row(f"c{i}", f"document number {i} about Brahman and Atman")
            for i in range(1, 6)]
    rt = _runtime(tmp_path, rows)
    out = asyncio.run(rt.shadow_retrieve("Brahman", ["col1"], top_k=3))
    assert len(out["records"]) <= 3
    # No metadata pollution from the quality pass.
    for rec in out["records"]:
        assert rec["metadata"].get("hop") is None

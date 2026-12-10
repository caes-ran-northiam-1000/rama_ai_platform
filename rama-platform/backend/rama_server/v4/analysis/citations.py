"""Citation analytics — evidence/citation metrics for workspaces.

Two data sources are combined (both opened read-only):

- ``knowledge.sqlite3`` — document names/ids used to resolve cited sources.
- ``sydney_projects.sqlite3`` — ``sydney_project_canvas`` rows whose JSON
  ``data`` holds canvas items; ``type == "claim"`` items carry ``evidence``
  link lists of ``{document_id, chunk_id, note, created_at}`` (see
  ``sydney.workspace.canvas.service``).

Metrics produced:

- ``most_cited_sources``     — evidence links grouped by document_id.
- ``uncited_claims``         — claim items with zero evidence links.
- ``evidence_coverage``      — per-workspace share of claims with ≥1 link.
- ``contradiction_density``  — bounded heuristic: cross-document chunk
  pairs with lexical overlap plus negation/polarity opposition, detected
  via the shared ``ConflictDetector``; reported per 1 000 chunks.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any
from collections.abc import Iterable

from ...sydney.core_rag.sydney_conflicts import ConflictDetector
from ...sydney.core_rag.sydney_retrieval import RetrievedRecord
from .corpus import _default_data_file, _epoch_to_iso, _ro_connect

DEFAULT_PROJECTS_DB = _default_data_file("sydney_projects.sqlite3")

# Bounds keep analytics cheap on large workspaces.
_MAX_CLAIMS_PER_CANVAS = 5_000
_MAX_CHUNKS_PER_DOC = 40
_MAX_DOCS_PER_COLLECTION = 60
_MAX_CONTRADICTION_PAIRS = 500

_NEGATION_RE = re.compile(
    r"\b(not|no|never|none|cannot|can't|won't|don't|isn't|aren't|wasn't|"
    r"weren't|without|except|unless|neither|nor|deny|denies|denied|"
    r"reject|rejects|rejected|fail|fails|failed|lack|lacks|lacked)\b",
    re.IGNORECASE)
_POSITIVE_RE = re.compile(
    r"\b(good|great|excellent|success|successful|increase|increased|"
    r"improve|improved|support|supports|effective|positive|yes|true)\b",
    re.IGNORECASE)
_NEGATIVE_RE = re.compile(
    r"\b(bad|poor|fail|failed|failure|decrease|decreased|worse|negative|"
    r"harm|harms|blocked|risk|risks|no|not|never)\b",
    re.IGNORECASE)
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{2,}")
_STOPWORDS = frozenset(
    ["the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "was", "were", "be", "been", "for", "on", "with", "as", "at", "by", "from", "that", "this", "it", "its", "into", "over", "under", "between", "during", "before", "after", "not", "no", "yes", "can", "could", "should", "would", "will", "shall", "may", "might", "must", "do", "does", "did", "have", "has", "had", "i", "you", "he", "she", "we", "they", "them", "his", "her", "their", "our", "your", "my", "me", "what", "which", "who", "whom", "when", "where", "why", "how"]
)


def _polarity(text: str) -> int:
    pos = len(_POSITIVE_RE.findall(text))
    neg = len(_NEGATIVE_RE.findall(text))
    return 1 if pos > neg else (-1 if neg > pos else 0)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') "
        "AND name = ?", (name,)).fetchone()
    return row is not None


class CitationAnalytics:
    """Citation/evidence metrics across Sydney workspaces.

    Parameters
    ----------
    knowledge_db_path:
        Path to ``knowledge.sqlite3`` (read-only).
    projects_db_path:
        Path to ``sydney_projects.sqlite3`` (read-only). Missing file or
        missing ``sydney_project_canvas`` table yields empty workspace
        metrics rather than an error.
    """

    def __init__(self,
                 knowledge_db_path: str | Path | None = None,
                 projects_db_path: str | Path | None = None) -> None:
        self.knowledge_db_path = Path(
            knowledge_db_path) if knowledge_db_path else None
        self.projects_db_path = Path(
            projects_db_path) if projects_db_path else DEFAULT_PROJECTS_DB
        if self.knowledge_db_path is None:
            from .corpus import DEFAULT_KNOWLEDGE_DB
            self.knowledge_db_path = DEFAULT_KNOWLEDGE_DB

    # -- canvas loading ----------------------------------------------------

    def _iter_canvases(self) -> Iterable[dict[str, Any]]:
        """Yield ``{project_id, user_id, items}`` for each canvas row."""
        path = self.projects_db_path
        if path is None or not path.exists():
            return
        with _ro_connect(path) as conn:
            if not _has_table(conn, "sydney_project_canvas"):
                return
            for row in conn.execute(
                    "SELECT project_id, user_id, data, updated_at "
                    "FROM sydney_project_canvas"):
                try:
                    doc = json.loads(row["data"] or "{}")
                except (TypeError, json.JSONDecodeError):
                    doc = {}
                items = doc.get("items")
                yield {
                    "project_id": row["project_id"],
                    "user_id": row["user_id"],
                    "updated_at": row["updated_at"],
                    "items": items if isinstance(items, list) else [],
                }

    @staticmethod
    def _claims(items: list[Any]) -> list[dict[str, Any]]:
        return [i for i in items
                if isinstance(i, dict) and i.get("type") == "claim"]

    @staticmethod
    def _evidence_links(claim: dict[str, Any]) -> list[dict[str, Any]]:
        links = claim.get("evidence")
        return links if isinstance(links, list) else []

    # -- workspace-level metrics -------------------------------------------

    def workspace_metrics(self) -> list[dict[str, Any]]:
        """Per-project citation/evidence coverage summary."""
        out = []
        for canvas in self._iter_canvases():
            claims = self._claims(canvas["items"])
            cited = [c for c in claims if self._evidence_links(c)]
            total_links = sum(len(self._evidence_links(c)) for c in claims)
            out.append({
                "project_id": canvas["project_id"],
                "user_id": canvas["user_id"],
                "claims": len(claims),
                "cited_claims": len(cited),
                "uncited_claims": len(claims) - len(cited),
                "evidence_links": total_links,
                "evidence_coverage": (len(cited) / len(claims))
                                      if claims else None,
                "items_total": len(canvas["items"]),
                "updated_at": canvas["updated_at"],
            })
        out.sort(key=lambda w: (-(w["evidence_links"] or 0),
                                w["project_id"]))
        return out

    def uncited_claims(self, project_id: str | None = None,
                       limit: int = 100) -> dict[str, Any]:
        """Claim items lacking evidence links, optionally per project."""
        limit = max(1, min(int(limit), 1000))
        results: list[dict[str, Any]] = []
        for canvas in self._iter_canvases():
            if project_id is not None and canvas["project_id"] != project_id:
                continue
            for claim in self._claims(canvas["items"]):
                if self._evidence_links(claim):
                    continue
                if len(results) >= limit:
                    break
                results.append({
                    "project_id": canvas["project_id"],
                    "claim_id": claim.get("id"),
                    "text": str(claim.get("text") or "")[:500],
                    "created_at": claim.get("created_at"),
                    "updated_at": claim.get("updated_at"),
                })
            if len(results) >= limit:
                break
        return {"uncited_claims": results, "count": len(results),
                "project_id": project_id, "limit": limit}

    # -- most-cited sources --------------------------------------------------

    def most_cited_sources(self, limit: int = 25,
                           project_id: str | None = None
                           ) -> dict[str, Any]:
        """Documents ranked by incoming evidence links.

        ``document_name`` is resolved from the knowledge index when the
        cited ``document_id`` matches a ``documents.document_id``; project
        document ids that live only in the projects DB are returned with a
        ``None`` name (resolution is best-effort).
        """
        limit = max(1, min(int(limit), 500))
        counter: Counter[str] = Counter()
        chunk_counter: Counter[str] = Counter()
        names: dict[str, str] = {}
        for canvas in self._iter_canvases():
            if project_id is not None and canvas["project_id"] != project_id:
                continue
            for claim in self._claims(canvas["items"]):
                for link in self._evidence_links(claim):
                    if not isinstance(link, dict):
                        continue
                    doc_id = link.get("document_id")
                    if doc_id:
                        counter[str(doc_id)] += 1
                    chunk_id = link.get("chunk_id")
                    if chunk_id:
                        chunk_counter[str(chunk_id)] += 1
        for doc_id in list(counter)[:2000]:
            name = self._document_name(doc_id)
            if name:
                names[doc_id] = name
        sources = [{
            "document_id": doc_id,
            "name": names.get(doc_id),
            "citation_count": count,
        } for doc_id, count in counter.most_common(limit)]
        return {"sources": sources, "total_links": sum(counter.values()),
                "unique_documents": len(counter),
                "project_id": project_id}

    def _document_name(self, document_id: str) -> str | None:
        if self.knowledge_db_path is None or not self.knowledge_db_path.exists():
            return None
        try:
            with _ro_connect(self.knowledge_db_path) as conn:
                if not _has_table(conn, "documents"):
                    return None
                row = conn.execute(
                    "SELECT name FROM documents WHERE document_id = ?",
                    (document_id,)).fetchone()
                return row["name"] if row else None
        except sqlite3.Error:
            return None

    # -- contradiction density ------------------------------------------------

    def contradiction_density(self, collection_id: str | None = None,
                              max_docs: int = _MAX_DOCS_PER_COLLECTION,
                              max_chunks_per_doc: int = _MAX_CHUNKS_PER_DOC
                              ) -> dict[str, Any]:
        """Heuristic cross-document contradiction candidates per 1 000 chunks.

        Samples up to ``max_docs`` documents in a collection (or across the
        whole index when ``collection_id`` is None), pulls up to
        ``max_chunks_per_doc`` chunk texts each, and runs the shared
        ``ConflictDetector`` for candidate pairs. Pairs are then filtered
        to cross-document pairs whose texts show negation XOR or opposing
        polarity — the same review-aid semantics as the Sydney intel
        endpoint. This is a *candidate* metric for human review, not proof
        of contradiction.
        """
        max_docs = max(1, min(int(max_docs), 500))
        max_chunks_per_doc = max(1, min(int(max_chunks_per_doc), 200))
        records: list[RetrievedRecord] = []
        record_doc: dict[str, str] = {}
        record_text: dict[str, str] = {}
        total_chunks = 0
        db = self.knowledge_db_path
        if db is None or not db.exists():
            return {"pairs": 0, "chunks_sampled": 0, "density_per_1000": 0.0,
                    "collection_id": collection_id}
        with _ro_connect(db) as conn:
            if not _has_table(conn, "chunks"):
                return {"pairs": 0, "chunks_sampled": 0, "density_per_1000": 0.0,
                        "collection_id": collection_id}
            total_chunks = int(conn.execute(
                "SELECT COUNT(*) FROM chunks").fetchone()[0] or 0)
            sql = ("SELECT DISTINCT document_id FROM chunks")
            params: list[Any] = []
            if collection_id is not None:
                sql += " WHERE collection_id = ?"
                params.append(collection_id)
            sql += " ORDER BY document_id LIMIT ?"
            params.append(max_docs)
            doc_ids = [r["document_id"] for r in conn.execute(sql, params)]
            for doc_id in doc_ids:
                for i, r in enumerate(conn.execute(
                        "SELECT chunk_id, text FROM chunks "
                        "WHERE document_id = ? ORDER BY ord LIMIT ?",
                        (doc_id, max_chunks_per_doc))):
                    rid = f"{doc_id}:{r['chunk_id'] or i}"
                    records.append(RetrievedRecord(id=rid, text=r["text"]))
                    record_doc[rid] = doc_id
                    record_text[rid] = r["text"] or ""
        detector = ConflictDetector(min_overlap_tokens=6, max_pairs=2000)
        candidates = detector.detect(records)
        pair_count = 0
        seen: set[tuple[str, str, str, str]] = set()
        for cand in candidates:
            doc_a = record_doc.get(cand.source_a)
            doc_b = record_doc.get(cand.source_b)
            if not doc_a or not doc_b or doc_a == doc_b:
                continue
            key = tuple(sorted((doc_a, doc_b, cand.source_a, cand.source_b)))
            if key in seen:
                continue
            text_a = record_text.get(cand.source_a, "")
            text_b = record_text.get(cand.source_b, "")
            neg_xor = bool(
                _NEGATION_RE.search(text_a)) != bool(_NEGATION_RE.search(text_b))
            oppose = (_polarity(text_a) != 0 and _polarity(text_b) != 0
                      and _polarity(text_a) != _polarity(text_b))
            if not (neg_xor or oppose):
                continue
            seen.add(key)
            pair_count += 1
            if pair_count >= _MAX_CONTRADICTION_PAIRS:
                break
        sampled = len(records)
        density = (pair_count / sampled * 1000.0) if sampled else 0.0
        return {
            "pairs": pair_count,
            "chunks_sampled": sampled,
            "total_chunks": total_chunks,
            "documents_sampled": len(doc_ids),
            "density_per_1000": round(density, 4),
            "collection_id": collection_id,
            "method": "heuristic",
            "note": "Candidate disagreements for human review; lexical "
                    "overlap plus negation/polarity markers does not prove "
                    "either document is wrong.",
        }

    # -- aggregate ---------------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        """Dashboard payload across all workspaces."""
        workspaces = self.workspace_metrics()
        claims = sum(w["claims"] for w in workspaces)
        links = sum(w["evidence_links"] for w in workspaces)
        cited = sum(w["cited_claims"] for w in workspaces)
        return {
            "workspaces": len(workspaces),
            "claims": claims,
            "cited_claims": cited,
            "uncited_claims": claims - cited,
            "evidence_links": links,
            "evidence_coverage": (cited / claims) if claims else None,
            "most_cited_sources": self.most_cited_sources(limit=10),
            "contradiction_density": self.contradiction_density(),
            "generated_at": _epoch_to_iso(time.time()),
        }


__all__ = ["CitationAnalytics", "DEFAULT_PROJECTS_DB"]

"""AnalysisService — API-ready facade over the v4 analysis package.

Read-only by default: every method opens knowledge/projects DBs with
``mode=ro`` and ``PRAGMA query_only``. The only writable path is the
explicit ``save_analysis`` / ``run_saved`` / ``delete_analysis`` group,
which touches the separate ``v4_analysis.sqlite3`` store.

Method naming mirrors likely REST surface::

    GET  /api/v4/analysis/templates
    GET  /api/v4/analysis/corpus/summary
    POST /api/v4/analysis/query            {template, params}
    GET/POST/PATCH/DELETE /api/v4/analysis/saved[/{id}]
    GET  /api/v4/analysis/export?template=..&format=json|csv
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .citations import CitationAnalytics, DEFAULT_PROJECTS_DB
from .corpus import CorpusAnalytics, DEFAULT_KNOWLEDGE_DB
from .export import export_csv, export_json
from .queries import (
    AnalysisQueryRunner,
    InvalidParamsError,
    SavedAnalysis,
    SavedAnalysisStore,
    UnknownTemplateError,
)


class AnalysisService:
    """Facade wiring corpus/citation analytics, query runner, and export."""

    def __init__(self,
                 knowledge_db_path: str | Path | None = None,
                 projects_db_path: str | Path | None = None,
                 analysis_db_path: str | Path | None = None,
                 cache_ttl: float = 300.0,
                 enable_store: bool = True) -> None:
        kdb = Path(knowledge_db_path) if knowledge_db_path else (
            DEFAULT_KNOWLEDGE_DB if DEFAULT_KNOWLEDGE_DB.exists()
            else None)
        self.corpus = CorpusAnalytics(kdb)
        self.citations = CitationAnalytics(
            knowledge_db_path=kdb,
            projects_db_path=projects_db_path or DEFAULT_PROJECTS_DB)
        store = (SavedAnalysisStore(analysis_db_path)
                 if enable_store else None)
        self.queries = AnalysisQueryRunner(
            corpus_db_path=kdb,
            projects_db_path=projects_db_path or DEFAULT_PROJECTS_DB,
            cache_ttl=cache_ttl,
            store=store)

    # -- templates ---------------------------------------------------------

    def list_templates(self) -> dict[str, Any]:
        return {"templates": self.queries.templates(),
                "generated_at": time.time()}

    # -- corpus endpoints ----------------------------------------------------

    def corpus_overview(self) -> dict[str, Any]:
        return self.corpus.overview()

    def corpus_summary(self) -> dict[str, Any]:
        return self.corpus.summary()

    def corpus_collections(self) -> dict[str, Any]:
        return {"collections": self.corpus.collections()}

    def corpus_documents(self, collection_id: str | None = None,
                         limit: int = 100) -> dict[str, Any]:
        return {"documents": self.corpus.document_stats(
            collection_id=collection_id, limit=limit)}

    def corpus_embedding_coverage(self) -> dict[str, Any]:
        return self.corpus.embedding_coverage()

    def corpus_status_distribution(self,
                                   collection_id: str | None = None
                                   ) -> dict[str, Any]:
        return self.corpus.status_distribution(collection_id=collection_id)

    def corpus_top_terms(self, limit: int = 25,
                         collection_id: str | None = None) -> dict[str, Any]:
        return self.corpus.top_terms(limit=limit,
                                     collection_id=collection_id)

    def corpus_growth(self, bucket: str = "day",
                      collection_id: str | None = None) -> dict[str, Any]:
        return self.corpus.growth(bucket=bucket,
                                  collection_id=collection_id)

    # -- citation endpoints ----------------------------------------------------

    def citation_summary(self) -> dict[str, Any]:
        return self.citations.summary()

    def citation_workspace_metrics(self) -> dict[str, Any]:
        return {"workspaces": self.citations.workspace_metrics()}

    def citation_uncited_claims(self, project_id: str | None = None,
                                limit: int = 100) -> dict[str, Any]:
        return self.citations.uncited_claims(project_id=project_id,
                                             limit=limit)

    def citation_most_cited_sources(self, limit: int = 25,
                                    project_id: str | None = None
                                    ) -> dict[str, Any]:
        return self.citations.most_cited_sources(limit=limit,
                                                 project_id=project_id)

    def citation_contradiction_density(
            self, collection_id: str | None = None, max_docs: int = 60,
            max_chunks_per_doc: int = 40) -> dict[str, Any]:
        return self.citations.contradiction_density(
            collection_id=collection_id, max_docs=max_docs,
            max_chunks_per_doc=max_chunks_per_doc)

    # -- generic query runner ------------------------------------------------------

    def run_query(self, template: str,
                  params: dict[str, Any] | None = None,
                  use_cache: bool = True) -> dict[str, Any]:
        """Execute a registered template; raises UnknownTemplateError /
        InvalidParamsError on bad input (map to HTTP 404/422)."""
        return self.queries.run(template, params, use_cache=use_cache)

    # -- saved analyses --------------------------------------------------------------

    def list_saved(self, owner_id: str | None = None) -> dict[str, Any]:
        if self.queries.store is None:
            return {"saved": []}
        return {"saved": [a.as_dict()
                          for a in self.queries.store.list(owner_id)]}

    def get_saved(self, analysis_id: str) -> dict[str, Any] | None:
        if self.queries.store is None:
            return None
        saved = self.queries.store.get(analysis_id)
        return saved.as_dict() if saved else None

    def save_analysis(self, name: str, template: str,
                      params: dict[str, Any] | None = None,
                      owner_id: str | None = None) -> dict[str, Any]:
        saved = self.queries.save_analysis(name, template, params, owner_id)
        return saved.as_dict()

    def run_saved(self, analysis_id: str,
                  use_cache: bool = True) -> dict[str, Any]:
        return self.queries.run_saved(analysis_id, use_cache=use_cache)

    def delete_saved(self, analysis_id: str) -> bool:
        if self.queries.store is None:
            return False
        return self.queries.store.delete(analysis_id)

    # -- export ---------------------------------------------------------------------

    def export(self, template: str,
               params: dict[str, Any] | None = None,
               fmt: str = "json",
               rows_key: str | None = None) -> tuple[str, str]:
        """Run *template* and serialize as ``(content, media_type)``.

        ``fmt`` ∈ {"json", "csv"}. CSV requires a tabular section — use
        ``rows_key`` (e.g. ``"result.documents"``) when ambiguous.
        """
        fmt = fmt.lower()
        if fmt not in ("json", "csv"):
            raise InvalidParamsError("fmt must be 'json' or 'csv'")
        payload = self.run_query(template, params)
        if fmt == "json":
            return export_json(payload), "application/json"
        return export_csv(payload, rows_key=rows_key), "text/csv"


__all__ = ["AnalysisService"]

"""Data analysis studio (v4) — read-only analytics over Rama data stores.

Submodules:

- :mod:`corpus`     — :class:`CorpusAnalytics` over ``knowledge.sqlite3``
                      (collections / documents / chunks statistics).
- :mod:`citations`  — :class:`CitationAnalytics` over Sydney workspace
                      canvas data plus the knowledge index.
- :mod:`queries`    — :class:`SavedAnalysis` + :class:`AnalysisQueryRunner`:
                      parameterized analytic queries over fixed SQL
                      templates (never raw user SQL) with cached results.
- :mod:`export`     — JSON/CSV export helpers for analytic results.
- :mod:`service`    — :class:`AnalysisService`: the API-ready facade that
                      wires the above together.
"""
from __future__ import annotations

from .corpus import CorpusAnalytics
from .citations import CitationAnalytics
from .queries import AnalysisQueryRunner, SavedAnalysis, SavedAnalysisStore
from .export import export_csv, export_json
from .service import AnalysisService

__all__ = [
    "CorpusAnalytics",
    "CitationAnalytics",
    "AnalysisQueryRunner",
    "SavedAnalysis",
    "SavedAnalysisStore",
    "AnalysisService",
    "export_csv",
    "export_json",
]

"""v4 deep-research engine.

Implements the OWIS 15-stage research pipeline
(``docs/v4/packages/openweb_owis/05_RESEARCH_PIPELINE``) with modes
``quick | deep | exact | historical``, bounded LLM synthesis, citation
markers, claim extraction into ``v4_claims`` and durable resumable runs
persisted to ``data/v4_research.sqlite3``.

Job contract: ``v4.research_run`` — see :mod:`.jobs`.
"""
from __future__ import annotations

from .jobs import JOB_KIND, default_store_path, make_handler, make_handlers
from .pipeline import (
    DEFAULT_FETCH_LIMITS,
    MODES,
    ResearchDenied,
    ResearchPipeline,
    ResearchRequest,
    ResearchRunResult,
)
from .stages import (
    STAGES,
    PipelineAbort,
    ResearchState,
    StageEngine,
    StageRecord,
    StageStatus,
)
from .store import ResearchRunStore
from . import synthesis as synthesis  # noqa: F401  (submodule surface)

__all__ = [
    "JOB_KIND",
    "MODES",
    "STAGES",
    "DEFAULT_FETCH_LIMITS",
    "PipelineAbort",
    "ResearchDenied",
    "ResearchPipeline",
    "ResearchRequest",
    "ResearchRunResult",
    "ResearchRunStore",
    "ResearchState",
    "StageEngine",
    "StageRecord",
    "StageStatus",
    "default_store_path",
    "make_handler",
    "make_handlers",
    "synthesis",
]

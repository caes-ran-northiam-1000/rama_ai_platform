"""Reproducibility records (v4) — see ``record.py`` / ``replay.py`` / ``integrate.py``.

Implements ``docs/v4/packages/master_v4/07_INTELLIGENCE_AND_AGENTS/
REPRODUCIBILITY.md``: capture enough run context (question/scope/plan,
source versions, queries, retrieval + embedder + reranker versions,
model/provider/runtime + parameters, agent definitions + prompt/template
versions, tools, outputs + hashes, timings, policy decisions and human
interventions) to understand or rerun a research operation — while
distinguishing exact replay, repeat-with-updated-sources and independent
validation, and never promising determinism.
"""
from .record import ReproRecord, ReproStore, ReproService, default_db_path
from .replay import (
    REPLAY_EXACT,
    REPLAY_REPEAT_UPDATED,
    REPLAY_INDEPENDENT,
    compare_records,
    exact_replay_report,
    repeat_updated_report,
    independent_validation_checklist,
    diff_records,
)
from .integrate import (
    PipelineCapture,
    capture_pipeline_run,
    capture_done_event,
    capture_agent_run,
    capture_sydney_job,
)

__all__ = [
    "ReproRecord",
    "ReproStore",
    "ReproService",
    "default_db_path",
    "REPLAY_EXACT",
    "REPLAY_REPEAT_UPDATED",
    "REPLAY_INDEPENDENT",
    "compare_records",
    "exact_replay_report",
    "repeat_updated_report",
    "independent_validation_checklist",
    "diff_records",
    "PipelineCapture",
    "capture_pipeline_run",
    "capture_done_event",
    "capture_agent_run",
    "capture_sydney_job",
]

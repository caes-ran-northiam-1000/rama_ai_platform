"""Temporal knowledge v1 — bitemporal facts + OWIS freshness (Rama v4).

Spec: ``docs/v4/packages/master_v4/05_DATA_AND_KNOWLEDGE/
TEMPORAL_KNOWLEDGE_AND_DEPENDENCIES.md`` (time dimensions, "what did we
know at T") and ``docs/v4/packages/openweb_owis/05_RESEARCH_PIPELINE/
FRESHNESS_AND_CACHE_POLICY.md`` (per-class TTLs, stale labels, cache keys).

Modules:

- ``model``     — ``TemporalRecord`` bitemporal dataclass + interval helpers
- ``service``   — ``TemporalStore`` (sqlite ``data/v4_temporal.sqlite3``,
                  supersede-only corrections, revision log, ``as_of``)
- ``freshness`` — ``FreshnessService`` (OWIS data-class TTLs, stale labels,
                  provider+query+filters+locale+scope cache keys)
- ``extract``   — temporal-expression extraction → candidate facts
"""

from .model import (TemporalRecord, contains, parse_ts, utcnow)
from .service import TemporalStore
from .freshness import (DATA_CLASSES, DEFAULT_TTLS, FreshnessPolicy,
                        FreshnessService, FreshnessVerdict)
from .extract import (CandidateFact, TemporalExpression,
                      candidate_to_record_kwargs,
                      extract_candidate_facts, extract_temporal_expressions)

__all__ = [
    "TemporalRecord", "contains", "parse_ts", "utcnow",
    "TemporalStore",
    "DATA_CLASSES", "DEFAULT_TTLS", "FreshnessPolicy", "FreshnessService",
    "FreshnessVerdict",
    "CandidateFact", "TemporalExpression", "candidate_to_record_kwargs",
    "extract_candidate_facts", "extract_temporal_expressions",
]

"""V4 evidence ledger + provenance depth.

Owned surface: ``rama_server.v4.evidence`` — distinct from
``rama_server.v4.owis.evidence`` (OWIS claim<->source links).

- ``ledger`` — append-only, hash-chained evidence entries
  (``data/v4_evidence.sqlite3``).
- ``provenance`` — ``ProvenanceEnvelope`` attached to all v4 artifacts.
- ``versions`` — ``SourceVersionTracker`` snapshots + OWIS rights split.
- ``bridge`` — projects Sydney citation reports and OWIS evidence links
  into the ledger.
"""
from .bridge import EvidenceBridge
from .ledger import (
    ENTRY_TYPES,
    GENESIS_HASH,
    OBJECT_TYPES,
    REVIEW_STATUSES,
    EvidenceLedgerService,
    compute_entry_hash,
)
from .provenance import (
    ENVELOPE_VERSION,
    ProvenanceEnvelope,
    verify_envelope,
)
from .versions import (
    RIGHTS_USES,
    SourceVersionTracker,
)

__all__ = [
    "ENVELOPE_VERSION",
    "ENTRY_TYPES",
    "EvidenceBridge",
    "EvidenceLedgerService",
    "GENESIS_HASH",
    "OBJECT_TYPES",
    "ProvenanceEnvelope",
    "REVIEW_STATUSES",
    "RIGHTS_USES",
    "SourceVersionTracker",
    "compute_entry_hash",
    "verify_envelope",
]

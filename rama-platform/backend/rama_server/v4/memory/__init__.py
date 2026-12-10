"""Scoped memory model for Rama v4.

Implements the master-v4 functional spec (section 16) and the
``05_DATA_AND_KNOWLEDGE/MEMORY_ATLAS_OPEN_QUESTIONS.md`` memory-scope rules:

- scopes: ``personal | project | org | session``
- every item carries source/provenance, owner, workspace binding, expiry,
  review status and version history
- lifecycle: inspect / correct / approve / expire / export / delete
- untrusted model output (``inferred``/``imported``) never becomes durable
  memory silently — it lands as ``review_status='pending'`` until approved.

Storage is a self-contained SQLite file (default ``data/v4_memory.sqlite3``
next to the service's data root) so ``platform_db.py`` and the legacy
account store stay untouched. Existing personal memories in the legacy
account store are reachable read-through via :class:`LegacyMemoryBridge`
without copying data destructively.
"""

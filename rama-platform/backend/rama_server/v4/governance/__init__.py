"""v4 governance/admin slice — audit, retention, DLP, policy decisions.

Implements the admin/governance requirements of
``docs/v4/packages/master_v4/11_SECURITY_PRIVACY_GOVERNANCE``
(AUTHORIZATION_RETENTION_COPYRIGHT.md, THREAT_MODEL.md) and
``docs/v4/packages/additional_resources/04_SECURITY_AND_PRIVACY``
(PRIVACY_DATA_CLASSIFICATION.md, THREAT_CATALOGUE_AND_CONTROLS.md,
SECURE_DEVELOPMENT_CHECKLIST.md).

Modules
-------
- ``audit`` — :class:`AuditService`: unified read-only query/export over
  ``v4_domain_events`` + ``activity_log`` + policy decisions.
- ``retention`` — :class:`RetentionService`: per-class retention policies,
  legal holds, sweep engine; job kind ``v4.retention_sweep``.
- ``dlp`` — :class:`DataLossPrevention`: secret/PII scanners with
  allow/redact/block policy for outbound payloads (provider queries,
  exports, logs, prompts).
- ``policy_decisions`` — :class:`PolicyDecisionLog`: durable store for OWIS
  ``WebPolicy`` and agent tool decisions (``data/v4_gov.sqlite3``).
- ``admin_api`` — :class:`GovernanceAdmin`: service methods shaped for the
  admin router (overview, health, recent denials, provider audit summary).

All governance-owned tables live in ``data/v4_gov.sqlite3``; sweeps and
audits read the conventional stores under ``settings.data_root``
(``platform.sqlite3``, ``v4.sqlite3``, ``v4_memory.sqlite3``,
``sydney_projects.sqlite3``) via :func:`_common.default_store_paths`.
"""
from ._common import (
    GOV_DB_NAME,
    GovernanceError,
    default_store_paths,
)
from .audit import AuditService
from .dlp import (
    ACTION_ALLOW,
    ACTION_BLOCK,
    ACTION_REDACT,
    DataLossPrevention,
    DlpDecision,
    DlpFinding,
    DlpPolicy,
)
from .policy_decisions import PolicyDecisionLog
from .retention import JOB_KIND as RETENTION_SWEEP_JOB_KIND
from .retention import DATA_CLASSES as RETENTION_DATA_CLASSES
from .retention import RetentionService
from .admin_api import GovernanceAdmin

__all__ = [
    "AuditService",
    "DataLossPrevention",
    "DlpDecision",
    "DlpFinding",
    "DlpPolicy",
    "GovernanceAdmin",
    "GovernanceError",
    "GOV_DB_NAME",
    "PolicyDecisionLog",
    "RETENTION_DATA_CLASSES",
    "RETENTION_SWEEP_JOB_KIND",
    "RetentionService",
    "ACTION_ALLOW",
    "ACTION_BLOCK",
    "ACTION_REDACT",
    "default_store_paths",
]

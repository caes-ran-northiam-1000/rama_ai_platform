"""Domain pack loader/registry — Rama v4 learning environments.

Domain packs extend the curriculum builder with subject-specific vocabulary,
source profiles, module templates and evaluation hints without changing the
platform foundation. Manifest schema follows
``docs/v4/packages/additional_resources/08_DEVELOPER_ASSETS/
DOMAIN_PACK_MANIFEST_TEMPLATE.yaml`` and the framework rules in
``06_RESEARCH_DOMAIN_PACKS/DOMAIN_PACK_FRAMEWORK.md``:

- packs are versioned, declare ``compatibility.rama_api`` and a
  ``security`` block (``network_policy`` / ``execution_profile``);
- a pack may not override platform security policy — manifests requesting
  ``network_policy: allow`` or a non-isolated execution profile are rejected;
- the *learning* extension block (``learning.collection_filters``,
  ``learning.module_templates``, ``learning.eval_hints``) is what the
  curriculum service consumes.

Three built-in packs mirror the blueprints in
``06_RESEARCH_DOMAIN_PACKS/DOMAIN_BLUEPRINT_*.md``:
``science_and_engineering``, ``humanities_and_social_science`` and
``learning_and_organizational_knowledge``.

Storage: ``lp_packs`` table in the shared ``data/v4_learning.sqlite3``.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from collections.abc import Mapping, Sequence

from ._common import (LearningService, actor_id, dumps, loads, new_id, utcnow)

MODULE_TEMPLATE_TYPES = frozenset({"read", "doc", "exercise", "checkpoint"})
ALLOWED_NETWORK_POLICIES = frozenset({"deny_by_default", "deny", "none"})
ALLOWED_EXECUTION_PROFILES = frozenset({"isolated", "sandboxed", "none"})
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{1,120}$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+([\-+][0-9A-Za-z.\-]+)?$")

DDL = """
CREATE TABLE IF NOT EXISTS lp_packs (
    pack_id TEXT PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    version TEXT NOT NULL,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    manifest_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    builtin INTEGER NOT NULL DEFAULT 0,
    registered_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lp_packs_enabled ON lp_packs(enabled);
"""


class DomainPackError(Exception):
    """Base error for the domain-pack slice."""


class PackValidationError(DomainPackError, ValueError):
    """Manifest failed schema/security validation."""

    def __init__(self, errors: Sequence[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


class PackNotFoundError(DomainPackError, LookupError):
    pass


class DomainPackService(LearningService):
    """Validate, register and resolve learning domain packs."""

    DDL = DDL

    # ------------------------------------------------------------ validation
    @staticmethod
    def validate_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
        """Validate + normalize a pack manifest. Returns the normalized dict.

        Raises :class:`PackValidationError` with *all* problems collected.
        """
        errors: list[str] = []
        if not isinstance(manifest, Mapping):
            raise PackValidationError(["manifest must be a mapping"])

        pid = str(manifest.get("id") or "").strip()
        if not _ID_RE.match(pid):
            errors.append("id must be a dotted/lowercase slug "
                          "(e.g. 'domain.science')")
        version = str(manifest.get("version") or "").strip()
        if not _SEMVER_RE.match(version):
            errors.append("version must be semver (e.g. '1.0.0')")
        display = str(manifest.get("display_name") or "").strip()
        if not display:
            errors.append("display_name is required")

        compat = manifest.get("compatibility") or {}
        if not isinstance(compat, Mapping) or not str(
                compat.get("rama_api") or "").strip():
            errors.append("compatibility.rama_api is required")

        security = manifest.get("security") or {}
        if not isinstance(security, Mapping):
            errors.append("security block is required")
        else:
            net = str(security.get("network_policy") or "deny_by_default")
            if net not in ALLOWED_NETWORK_POLICIES:
                errors.append(
                    f"security.network_policy {net!r} not allowed; packs "
                    f"cannot override platform security "
                    f"(allowed: {sorted(ALLOWED_NETWORK_POLICIES)})")
            prof = str(security.get("execution_profile") or "isolated")
            if prof not in ALLOWED_EXECUTION_PROFILES:
                errors.append(
                    f"security.execution_profile {prof!r} not allowed "
                    f"(allowed: {sorted(ALLOWED_EXECUTION_PROFILES)})")

        permissions = manifest.get("permissions") or {}
        requested = permissions.get("requested") if isinstance(
            permissions, Mapping) else None
        if requested is not None and not isinstance(requested, list):
            errors.append("permissions.requested must be a list")

        learning = manifest.get("learning") or {}
        if learning and not isinstance(learning, Mapping):
            errors.append("learning must be a mapping")
        elif isinstance(learning, Mapping):
            templates = learning.get("module_templates") or {}
            if isinstance(templates, Mapping):
                for key in templates:
                    if key not in MODULE_TEMPLATE_TYPES:
                        errors.append(
                            f"learning.module_templates key {key!r} is not "
                            f"a module type {sorted(MODULE_TEMPLATE_TYPES)}")
            filters = learning.get("collection_filters")
            if filters is not None and not isinstance(filters, Mapping):
                errors.append("learning.collection_filters must be a mapping")

        if errors:
            raise PackValidationError(errors)

        normalized = dict(manifest)
        normalized["id"] = pid
        normalized["version"] = version
        normalized["display_name"] = display
        normalized.setdefault("description", "")
        normalized["compatibility"] = dict(compat)
        normalized["security"] = dict(security)
        normalized["permissions"] = dict(permissions) if isinstance(
            permissions, Mapping) else {}
        normalized["learning"] = dict(learning) if isinstance(
            learning, Mapping) else {}
        return normalized

    # ------------------------------------------------------------ registration
    def register(self, actor: Mapping[str, Any],
                 manifest: Mapping[str, Any], *,
                 enabled: bool = True) -> dict[str, Any]:
        """Validate + upsert a pack manifest into the shared catalog."""
        uid = actor_id(actor)
        norm = self.validate_manifest(manifest)
        now = utcnow()
        pack_row_id = new_id("pack")
        with self._lock, self.connect() as conn:
            existing = conn.execute(
                "SELECT pack_id FROM lp_packs WHERE id=?",
                (norm["id"],)).fetchone()
            if existing:
                pack_row_id = existing["pack_id"]
                conn.execute(
                    "UPDATE lp_packs SET version=?, display_name=?,"
                    " description=?, manifest_json=?, enabled=?,"
                    " registered_by=?, updated_at=? WHERE pack_id=?",
                    (norm["version"], norm["display_name"],
                     str(norm.get("description") or "")[:2000],
                     dumps(norm), int(enabled), uid, now, pack_row_id))
            else:
                conn.execute(
                    "INSERT INTO lp_packs (pack_id, id, version,"
                    " display_name, description, manifest_json, enabled,"
                    " builtin, registered_by, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (pack_row_id, norm["id"], norm["version"],
                     norm["display_name"],
                     str(norm.get("description") or "")[:2000],
                     dumps(norm), int(enabled), 0, uid, now, now))
        return self.get_pack(actor, norm["id"])

    @staticmethod
    def load_manifest_file(path: str | Path) -> dict[str, Any]:
        """Load a manifest from ``.json``, ``.yaml`` or ``.yml``."""
        p = Path(path)
        text = p.read_text(encoding="utf-8")
        if p.suffix.lower() in (".yaml", ".yml"):
            try:
                import yaml  # type: ignore
            except ImportError as exc:  # pragma: no cover
                raise DomainPackError(
                    "PyYAML is required to load .yaml manifests") from exc
            data = yaml.safe_load(text)
        else:
            data = json.loads(text)
        if not isinstance(data, Mapping):
            raise PackValidationError(["manifest file must contain a mapping"])
        return dict(data)

    # ----------------------------------------------------------------- reads
    def get_pack(self, actor: Mapping[str, Any], pack_ref: str) -> dict[str, Any]:
        """Fetch one pack by manifest ``id`` or internal ``pack_id``."""
        actor_id(actor)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lp_packs WHERE id=? OR pack_id=?",
                (pack_ref, pack_ref)).fetchone()
            if row is None:
                raise PackNotFoundError(f"Domain pack {pack_ref} not found.")
        return self._pack_to_dict(row)

    def list_packs(self, actor: Mapping[str, Any], *,
                   include_disabled: bool = False) -> list[dict[str, Any]]:
        actor_id(actor)
        sql = "SELECT * FROM lp_packs"
        if not include_disabled:
            sql += " WHERE enabled=1"
        sql += " ORDER BY builtin DESC, display_name"
        with self.connect() as conn:
            return [self._pack_to_dict(r)
                    for r in conn.execute(sql).fetchall()]

    def set_enabled(self, actor: Mapping[str, Any], pack_ref: str,
                    enabled: bool) -> dict[str, Any]:
        """Enable/disable a pack. Packs can be disabled without corrupting
        canonical data (framework governance rule)."""
        uid = actor_id(actor)
        role = (actor or {}).get("role")
        if role not in ("owner", "admin"):
            raise DomainPackError("Only owner/admin actors may toggle packs.")
        now = utcnow()
        with self._lock, self.connect() as conn:
            row = conn.execute(
                "SELECT pack_id FROM lp_packs WHERE id=? OR pack_id=?",
                (pack_ref, pack_ref)).fetchone()
            if row is None:
                raise PackNotFoundError(f"Domain pack {pack_ref} not found.")
            conn.execute("UPDATE lp_packs SET enabled=?, updated_at=?"
                         " WHERE pack_id=?",
                         (int(enabled), now, row["pack_id"]))
        return self.get_pack(actor, pack_ref)

    # --------------------------------------------------------------- resolve
    def resolve(self, actor: Mapping[str, Any], pack_ref: str,
                collection_ids: Sequence[str] | None = None,
                knowledge: Any | None = None) -> dict[str, Any]:
        """Resolve a pack against concrete collections.

        Returns ``{pack, collection_filters, module_templates, eval_hints,
        matched_collections}`` where ``matched_collections`` are the
        collections (visible to the actor via ``knowledge``) whose
        name/description match the pack's ``collection_filters`` keywords.
        """
        pack = self.get_pack(actor, pack_ref)
        learning = pack.get("learning") or {}
        filters = learning.get("collection_filters") or {}
        matched: list[dict] = []
        if knowledge is not None and collection_ids:
            try:
                visible = {c.get("collection_id"): c for c in
                           knowledge.visible_collections(actor_id(actor)) or []}
            except TypeError:
                visible = {c.get("collection_id"): c for c in
                           knowledge.visible_collections() or []}
            keywords = [str(k).casefold() for k in
                        (filters.get("keywords") or
                         filters.get("names") or [])]
            wanted = set(collection_ids)
            for cid in collection_ids:
                col = visible.get(cid)
                if col is None:
                    continue
                hay = " ".join(str(col.get(k) or "") for k in
                               ("name", "description")).casefold()
                if not keywords or any(k in hay for k in keywords):
                    matched.append(col)
        return {
            "pack": {k: pack[k] for k in
                     ("pack_id", "id", "version", "display_name",
                      "description")},
            "collection_filters": filters,
            "module_templates": learning.get("module_templates") or {},
            "eval_hints": learning.get("eval_hints") or {},
            "matched_collections": matched,
        }

    # -------------------------------------------------------------- builtins
    def ensure_builtins(self, actor: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Register the three blueprint-derived packs if absent."""
        actor_id(actor)
        return [self.register(actor, spec)
                for spec in builtin_pack_specs()]

    # ------------------------------------------------------------ serializers
    @staticmethod
    def _pack_to_dict(row) -> dict[str, Any]:
        d = dict(row)
        d["manifest"] = loads(d.pop("manifest_json", "{}"), {})
        d["enabled"] = bool(d.get("enabled"))
        d["builtin"] = bool(d.get("builtin"))
        return d


# --------------------------------------------------------------------------
# Built-in packs (mirroring 06_RESEARCH_DOMAIN_PACKS blueprints)
# --------------------------------------------------------------------------

def _learning_block(filters_kw, templates, eval_hints) -> dict[str, Any]:
    return {
        "collection_filters": {"keywords": filters_kw},
        "module_templates": templates,
        "eval_hints": eval_hints,
    }


def builtin_pack_specs() -> list[dict[str, Any]]:
    """Manifests for the three research-domain blueprints."""
    base_security = {
        "network_policy": "deny_by_default",
        "execution_profile": "isolated",
    }
    return [
        {
            "id": "domain.science_engineering",
            "version": "1.0.0",
            "display_name": "Science & Engineering",
            "description": "Blueprint: science and engineering — units, "
                           "uncertainty, experimental design, reproducibility.",
            "compatibility": {"rama_api": ">=4.0 <5.0", "schema_version": 1},
            "permissions": {"requested": [], "optional": []},
            "ontology": {"vocabularies": ["physical_quantity", "unit",
                                          "method", "uncertainty"]},
            "source_profiles": ["paper", "dataset", "lab_protocol",
                                "specification"],
            "workflows": ["hypothesis", "experiment", "analysis",
                          "replication"],
            "agents": [], "tools": [],
            "evaluation": {"datasets": [], "rubrics": [
                "method_rigor", "unit_correctness", "uncertainty_awareness"]},
            "security": base_security,
            "learning": _learning_block(
                ["science", "engineering", "math", "physics", "chemistry",
                 "biology", "experiment", "method"],
                {
                    "read": "Frame the research question, variables, units "
                            "and measurement method before reading sources.",
                    "doc": "Extract claims with units, conditions and "
                           "uncertainty statements.",
                    "exercise": "Design a minimal experiment or computation "
                                "that would test the topic's central claim.",
                    "checkpoint": "Checkpoint: state hypothesis, method, "
                                  "expected evidence and limitation.",
                },
                {"rubric": ["method_rigor", "unit_correctness",
                            "uncertainty_awareness"],
                 "difficulty": "advanced",
                 "checkpoint_style": "structured"}),
        },
        {
            "id": "domain.humanities_social_science",
            "version": "1.0.0",
            "display_name": "Humanities & Social Science",
            "description": "Blueprint: humanities and social science — "
                           "interpretation, context, argument and evidence "
                           "quality.",
            "compatibility": {"rama_api": ">=4.0 <5.0", "schema_version": 1},
            "permissions": {"requested": [], "optional": []},
            "ontology": {"vocabularies": ["argument", "context",
                                          "interpretation", "evidence_grade"]},
            "source_profiles": ["article", "book_chapter", "archive",
                                "interview", "dataset"],
            "workflows": ["question", "context", "analysis",
                          "synthesis"],
            "agents": [], "tools": [],
            "evaluation": {"datasets": [], "rubrics": [
                "argument_clarity", "context_awareness",
                "evidence_grading"]},
            "security": base_security,
            "learning": _learning_block(
                ["humanities", "social", "history", "philosophy", "sociology",
                 "argument", "theory"],
                {
                    "read": "Identify the author's argument, context and "
                            "evidence before accepting claims.",
                    "doc": "Note interpretive claims separately from "
                           "empirical ones; record context.",
                    "exercise": "Summarize the strongest counter-argument "
                                "to the topic's central claim.",
                    "checkpoint": "Checkpoint: state claim, evidence type, "
                                  "context and limitation.",
                },
                {"rubric": ["argument_clarity", "context_awareness",
                            "evidence_grading"],
                 "difficulty": "intermediate",
                 "checkpoint_style": "reflective"}),
        },
        {
            "id": "domain.learning_organizational",
            "version": "1.0.0",
            "display_name": "Learning & Organizational Knowledge",
            "description": "Blueprint: learning and organizational "
                           "knowledge — practice, reflection, knowledge "
                           "sharing and continuous improvement.",
            "compatibility": {"rama_api": ">=4.0 <5.0", "schema_version": 1},
            "permissions": {"requested": [], "optional": []},
            "ontology": {"vocabularies": ["practice", "reflection",
                                          "lesson", "knowledge_loop"]},
            "source_profiles": ["case_study", "playbook", "postmortem",
                                "training_material"],
            "workflows": ["learn", "practice", "reflect", "share"],
            "agents": [], "tools": [],
            "evaluation": {"datasets": [], "rubrics": [
                "application", "reflection_depth", "transfer"]},
            "security": base_security,
            "learning": _learning_block(
                ["learning", "organizational", "practice", "training",
                 "knowledge", "onboarding", "retrospective"],
                {
                    "read": "Connect the material to a concrete work "
                            "situation before reading sources.",
                    "doc": "Capture actionable practices and the context "
                           "where they apply.",
                    "exercise": "Apply the topic to a scenario from your "
                                "own work; note what would change.",
                    "checkpoint": "Checkpoint: describe one practice you "
                                  "will adopt and how you will review it.",
                },
                {"rubric": ["application", "reflection_depth", "transfer"],
                 "difficulty": "foundational",
                 "checkpoint_style": "applied"}),
        },
    ]

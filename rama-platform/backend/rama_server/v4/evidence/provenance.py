"""ProvenanceEnvelope — standard provenance attached to v4 artifacts.

Implements the reproducibility direction from
``docs/v4/packages/master_v4/07_INTELLIGENCE_AND_AGENTS/REPRODUCIBILITY.md``:
every v4 artifact (report, dataset slice, model output, export) carries enough
metadata to understand or rerun the operation that produced it — captured
source versions, the transform steps applied, the actor, timestamps, policy
decision ids and content hashes.

The envelope is a plain JSON-serializable dict so it can be embedded in API
responses, export artifacts and stored alongside payloads. ``envelope_hash``
is a SHA-256 over the canonical body (everything except the hash itself) so
``verify`` can detect post-hoc tampering of the recorded provenance.

This module is stdlib-only and has no dependency on the other evidence
submodules.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Mapping

from ._common import canonical_json, sha256_hex, utcnow_iso

ENVELOPE_VERSION = "v4.provenance/1"

_HASH_EXCLUDED = {"envelope_hash"}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    # pydantic v2 / dataclass / object with model_dump
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except TypeError:
            return dump()
    if hasattr(value, "__dataclass_fields__"):
        import dataclasses
        return dataclasses.asdict(value)
    return {"repr": repr(value)}


@dataclass
class ProvenanceEnvelope:
    """Provenance record for one v4 artifact.

    Fields
    ------
    artifact_type / artifact_id:
        What the envelope describes (e.g. ``"research_report"``,
        ``"dataset_slice"``, ``"model_output"``).
    source_version_ids:
        Stable ids of captured source versions the artifact derives from
        (``v4_source_versions.id`` / ledger ``source_version`` object ids).
    transform_steps:
        Ordered list of ``{"name", "version", "params", "actor",
        "started_at", "finished_at"}`` dicts describing each transform —
        retrieval, extraction, rerank, model call, human edit, etc.
    actor:
        ``{"type": "user|agent|service|system", "id": ...}`` or a free-form
        mapping describing who/what produced the artifact.
    timestamps:
        ``{"created_at", "started_at", "finished_at", ...}`` ISO-8601 strings.
        ``created_at`` is auto-filled on construction.
    policy_decision_ids:
        Ids of policy decisions (OWIS ``PolicyDecision`` / approval records)
        that gated the producing operations.
    content_hashes:
        ``{name: "sha256:..."}`` hashes of inputs/outputs — e.g.
        ``{"input": ..., "output": ...}`` or per-source-version hashes.
    """

    artifact_type: str | None = None
    artifact_id: str | None = None
    source_version_ids: list[str] = field(default_factory=list)
    transform_steps: list[dict[str, Any]] = field(default_factory=list)
    actor: dict[str, Any] = field(default_factory=dict)
    timestamps: dict[str, str] = field(default_factory=dict)
    policy_decision_ids: list[str] = field(default_factory=list)
    content_hashes: dict[str, str] = field(default_factory=dict)
    envelope_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    envelope_version: str = ENVELOPE_VERSION
    envelope_hash: str | None = None

    # -- construction ---------------------------------------------------------

    @classmethod
    def create(
        cls,
        *,
        artifact_type: str | None = None,
        artifact_id: str | None = None,
        source_version_ids: Any = None,
        transform_steps: Any = None,
        actor: Any = None,
        timestamps: Mapping[str, Any] | None = None,
        policy_decision_ids: Any = None,
        content_hashes: Mapping[str, Any] | None = None,
    ) -> ProvenanceEnvelope:
        env = cls(
            artifact_type=artifact_type,
            artifact_id=artifact_id,
            source_version_ids=[str(v) for v in _as_list(source_version_ids)],
            transform_steps=[_as_dict(s) for s in _as_list(transform_steps)],
            actor=_as_dict(actor),
            timestamps={str(k): str(v) for k, v in dict(timestamps or {}).items()},
            policy_decision_ids=[str(v) for v in _as_list(policy_decision_ids)],
            content_hashes={
                str(k): str(v) for k, v in dict(content_hashes or {}).items()
            },
        )
        env.timestamps.setdefault("created_at", utcnow_iso())
        env.finalize()
        return env

    # -- hashing / verification -------------------------------------------------

    def body(self) -> dict[str, Any]:
        """Canonical hashed body: everything except ``envelope_hash``."""
        data = self.to_dict()
        data.pop("envelope_hash", None)
        return data

    def compute_hash(self) -> str:
        return sha256_hex(canonical_json(self.body()))

    def finalize(self) -> ProvenanceEnvelope:
        """(Re)compute ``envelope_hash`` over the current body."""
        self.envelope_hash = self.compute_hash()
        return self

    def verify(self) -> dict[str, Any]:
        """Check structural integrity and the recorded envelope hash.

        Returns ``{"ok", "reasons"}`` — ``reasons`` lists every problem found
        (missing required collections, hash mismatch, bad version).
        """
        reasons: list[str] = []
        if self.envelope_version != ENVELOPE_VERSION:
            reasons.append(f"unsupported envelope_version: {self.envelope_version}")
        if not self.timestamps.get("created_at"):
            reasons.append("timestamps.created_at is required")
        if not isinstance(self.source_version_ids, list):
            reasons.append("source_version_ids must be a list")
        if not isinstance(self.transform_steps, list):
            reasons.append("transform_steps must be a list")
        if not isinstance(self.policy_decision_ids, list):
            reasons.append("policy_decision_ids must be a list")
        if not isinstance(self.content_hashes, dict):
            reasons.append("content_hashes must be a dict")
        if self.envelope_hash is None:
            reasons.append("envelope_hash is missing")
        elif self.envelope_hash != self.compute_hash():
            reasons.append("envelope_hash mismatch (provenance was modified)")
        return {"ok": not reasons, "reasons": reasons}

    # -- serialization ------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "envelope_version": self.envelope_version,
            "envelope_id": self.envelope_id,
            "artifact_type": self.artifact_type,
            "artifact_id": self.artifact_id,
            "source_version_ids": list(self.source_version_ids),
            "transform_steps": [dict(s) for s in self.transform_steps],
            "actor": dict(self.actor),
            "timestamps": dict(self.timestamps),
            "policy_decision_ids": list(self.policy_decision_ids),
            "content_hashes": dict(self.content_hashes),
            "envelope_hash": self.envelope_hash,
        }

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict(), ensure_ascii=False,
                          sort_keys=True, default=str)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ProvenanceEnvelope:
        if not isinstance(data, Mapping):
            raise TypeError("ProvenanceEnvelope.from_dict expects a mapping")
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        kwargs = {k: v for k, v in data.items() if k in known}
        env = cls(**kwargs)
        # tolerate snake/lower variants callers may emit
        env.source_version_ids = _as_list(env.source_version_ids)
        env.transform_steps = [_as_dict(s) for s in _as_list(env.transform_steps)]
        env.policy_decision_ids = _as_list(env.policy_decision_ids)
        env.content_hashes = dict(env.content_hashes or {})
        env.timestamps = dict(env.timestamps or {})
        env.actor = _as_dict(env.actor)
        return env

    @classmethod
    def from_json(cls, raw: str) -> ProvenanceEnvelope:
        import json
        return cls.from_dict(json.loads(raw))

    # -- artifact embedding ---------------------------------------------------------

    def attach(self, artifact: Mapping[str, Any]) -> dict[str, Any]:
        """Return ``artifact`` with this envelope embedded under
        ``"provenance"`` (canonical key used across v4 surfaces)."""
        merged = dict(artifact)
        merged["provenance"] = self.to_dict()
        return merged

    @classmethod
    def extract(cls, artifact: Mapping[str, Any]) -> ProvenanceEnvelope | None:
        """Pull a ``ProvenanceEnvelope`` back out of an artifact dict."""
        data = artifact.get("provenance")
        if data is None:
            return None
        return cls.from_dict(data)


def verify_envelope(data: Mapping[str, Any] | ProvenanceEnvelope | str) -> dict[str, Any]:
    """Convenience verifier accepting an envelope dict, dataclass or JSON str."""
    if isinstance(data, ProvenanceEnvelope):
        env = data
    elif isinstance(data, str):
        env = ProvenanceEnvelope.from_json(data)
    else:
        env = ProvenanceEnvelope.from_dict(data)
    return env.verify()

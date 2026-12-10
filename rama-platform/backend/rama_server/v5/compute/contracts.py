"""V5 computation contracts — typed job spec, result artifact, provenance.

Boundary contracts (pydantic, version-tolerant ``schema_version``) for the
WP-21 data-computation foundations. A ``ComputationJob`` describes *what* to
compute; the executor produces a ``ComputeResult`` whose
``ProvenanceManifest`` makes every output traceable to input bytes, params,
code version and environment — per Phase-6 blueprint P6-WP03/P6-WP07.

These are contracts, not storage models: persistence/artifact lifecycle is
deferred to a later WP (P6-WP09).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

SCHEMA_VERSION = "v5.compute/1"
EXECUTOR_VERSION = "v5.compute.executor/1.0.0"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def canonical_json(value: Any) -> str:
    """Deterministic JSON for hashing — sorted keys, tight separators."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      default=str, ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ enums

class ComputeOp(str, Enum):
    """Allowlisted v1 operations. Anything not in this enum is rejected at
    contract validation — the executor has no generic 'run code' op."""
    DESCRIBE = "describe"          # schema inference + column profiles
    AGGREGATE = "aggregate"        # group-by + summary metrics
    CORRELATE = "correlate"        # pearson / spearman on numeric columns


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"


# ------------------------------------------------------------------ inputs

class InputRef(BaseModel):
    """A declared computation input.

    ``uri`` is resolved by the executor's input policy. v1 supports local
    filesystem paths, ``file://`` URIs, and ``rama://dataset/<id>`` URNs
    resolved through the dataset registry (``datasets.DatasetRegistry``)
    when one is configured on the executor; other ``rama://`` forms and
    remote schemes are rejected.
    """
    uri: str = Field(min_length=1, max_length=2048)
    name: str | None = Field(default=None, max_length=256)
    # Optional integrity pin: sha256 of the raw input bytes. When present the
    # executor verifies it before computing and fails closed on mismatch.
    expected_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @field_validator("uri")
    @classmethod
    def _uri_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("input uri must not be blank")
        return v.strip()


# ------------------------------------------------------------- transformation

class TransformationSpec(BaseModel):
    """Typed, reviewable operation description — never raw code.

    ``op`` selects an allowlisted executor operation; ``args`` carries only
    the parameters that op declares (validated again by the op itself).
    """
    op: ComputeOp
    args: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _args_is_object(self) -> "TransformationSpec":
        if not isinstance(self.args, dict):
            raise ValueError("transformation_spec.args must be an object")
        return self


# --------------------------------------------------------------------- job

class ComputeEnv(BaseModel):
    """Environment declaration carried on the job (informational + echoed
    into the provenance manifest). The executor fills authoritative values at
    run time; submitted values are recorded for audit, not trusted."""
    python_version: str | None = None
    platform: str | None = None
    executor_version: str = EXECUTOR_VERSION
    extra: dict[str, Any] = Field(default_factory=dict)


class ComputationJob(BaseModel):
    """The computation job contract: inputs + typed transformation + params +
    code identity + environment + lifecycle status."""
    schema_version: str = SCHEMA_VERSION
    job_id: str = Field(min_length=1, max_length=128)
    owner_id: str | None = None
    input_refs: list[InputRef] = Field(min_length=1, max_length=16)
    transformation_spec: TransformationSpec
    params: dict[str, Any] = Field(default_factory=dict)
    code_hash: str = Field(min_length=64, max_length=64,
                           pattern=r"^[0-9a-f]{64}$")
    env: ComputeEnv = Field(default_factory=ComputeEnv)
    status: JobStatus = JobStatus.QUEUED
    created_at: datetime = Field(default_factory=_utcnow)

    @model_validator(mode="after")
    def _params_is_object(self) -> "ComputationJob":
        if not isinstance(self.params, dict):
            raise ValueError("params must be an object")
        return self


def compute_code_hash(transformation_spec: TransformationSpec,
                      params: dict[str, Any] | None = None) -> str:
    """Content hash identifying *what code/spec* will run.

    Covers the executor version, the operation and its args, plus job params
    — so two jobs with identical inputs but different specs never share a
    provenance claim. This is a spec hash, not a bitwise-reproducibility
    guarantee (P6-WP07 requires honest classification, which the manifest's
    ``reproducibility`` field provides).
    """
    payload = {
        "executor_version": EXECUTOR_VERSION,
        "op": transformation_spec.op.value,
        "args": transformation_spec.args,
        "params": params or {},
    }
    return sha256_text(canonical_json(payload))


# -------------------------------------------------------------- provenance

class InputProvenance(BaseModel):
    """Per-input audit record: what bytes were actually consumed."""
    uri: str
    resolved_path: str
    sha256: str
    size_bytes: int
    row_count: int | None = None
    format: str | None = None
    # Set when the input resolved through the dataset registry —
    # the registry dataset id (content-hash derived) for audit.
    dataset_id: str | None = None


class ProvenanceManifest(BaseModel):
    """Execution manifest — the audit spine for every computed artifact.

    Records enough to answer: which input bytes, which spec/params, which
    code version, which environment produced this output.
    """
    schema_version: str = SCHEMA_VERSION
    job_id: str
    status: JobStatus
    code_hash: str
    executor_version: str = EXECUTOR_VERSION
    transformation_spec: TransformationSpec
    params: dict[str, Any] = Field(default_factory=dict)
    inputs: list[InputProvenance] = Field(default_factory=list)
    env: dict[str, Any] = Field(default_factory=dict)
    # Honest reproducibility classification (P6-WP07): v1 executor is
    # deterministic for fixed input bytes + spec + library versions, but we
    # do NOT claim bitwise reproducibility across environments.
    reproducibility: str = "deterministic-given-env"
    created_at: datetime = Field(default_factory=_utcnow)


# ----------------------------------------------------------------- result

class ComputeResult(BaseModel):
    """Result artifact contract. ``output`` is the op's JSON-able payload;
    ``manifest`` carries full provenance. ``error`` is set iff status is
    FAILED/REJECTED — a failed run still emits a manifest so rejections are
    auditable."""
    schema_version: str = SCHEMA_VERSION
    result_id: str
    job_id: str
    # Principal user_id that submitted the job (mirrors
    # ``ComputationJob.owner_id``); ``None`` for legacy/direct-service
    # artifacts. Routers use it for owner-scoped fetch (404 for
    # non-owners).
    owner_id: str | None = None
    status: JobStatus
    output: dict[str, Any] | None = None
    manifest: ProvenanceManifest
    error: dict[str, Any] | None = None
    duration_ms: float = 0.0
    created_at: datetime = Field(default_factory=_utcnow)

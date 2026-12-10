"""Safe computation executor v1 + synchronous compute service.

SANDBOX BOUNDARY (explicit, per P6-WP04 threat model):
- Ops are a closed allowlist (``ops.OPS``) of pure functions over in-memory
  tables. There is NO eval/exec, NO dynamic import of user code, NO shell,
  NO network, NO writes outside the result store.
- Inputs resolve only to local filesystem paths (or ``file://`` URIs)
  under caller-declared ``allowed_roots``, plus ``rama://dataset/<id>``
  URNs resolved through an optional ``DatasetRegistry`` (owner-scoped,
  content-addressed — see ``datasets.py``). Other ``rama://`` forms and
  remote schemes are rejected. Symlinks are resolved before the
  root check (``Path.resolve()``) so ``allowed/../etc`` escapes fail
  closed.
- All reads are bounded (``io.MAX_*`` caps); oversized/malformed inputs are
  clean rejections, never crashes.
- Execution is synchronous in-process. This is deliberate for v1: the
  allowlisted ops are CPU/memory-bounded pure functions, so the isolation
  requirement is satisfied by *capability removal*, not process isolation.
  Arbitrary-code jobs MUST go through Phase-5 durable workers with real
  isolation — this executor must never grow an escape hatch.

Job-runtime note: the Sydney ``JobStore``/``SydneyJobRuntime`` is designed
for durable queued jobs; wiring compute jobs into it is deferred to P6-WP04
proper. ``ComputeService.submit`` is synchronous and returns the artifact —
callers needing durability can persist the returned ``ComputeResult``.
"""
from __future__ import annotations

import logging
import platform
import re
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import numpy as np

from . import io as cio
from .. import events as v5_events
from .contracts import (
    ComputeEnv,
    ComputeResult,
    ComputationJob,
    InputProvenance,
    InputRef,
    JobStatus,
    ProvenanceManifest,
    TransformationSpec,
    compute_code_hash,
)
from .ops import get_op

log = logging.getLogger("rama.v5.compute")


class ComputeError(Exception):
    """Structured computation failure — always carries a stable ``code``."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "detail": self.detail}


# ------------------------------------------------------------ input policy

def resolve_input_uri(uri: str, allowed_roots: list[Path]) -> Path:
    """Map an input URI to a safe local Path, or raise ComputeError.

    Accepted: bare absolute paths, ``file://`` URIs. Everything else —
    including ``rama://`` URNs (no dataset registry yet) and any remote
    scheme — is rejected explicitly.
    """
    parsed = urlparse(uri)
    if parsed.scheme in ("", "file"):
        raw = unquote(parsed.path) if parsed.scheme == "file" else uri
        path = Path(raw).expanduser()
        if not path.is_absolute():
            raise ComputeError("INPUT_UNSAFE",
                               f"relative input path rejected: {uri!r}")
    else:
        raise ComputeError(
            "INPUT_UNSAFE",
            f"scheme {parsed.scheme!r} not supported in v1 "
            f"(local paths and file:// only; rama:// dataset URNs pending "
            f"a dataset registry)")

    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ComputeError("INPUT_NOT_FOUND", f"{uri!r}: {exc}") from exc
    for root in allowed_roots:
        try:
            root_r = root.resolve()
        except OSError:
            continue
        if resolved == root_r or root_r in resolved.parents:
            return resolved
    raise ComputeError(
        "INPUT_UNSAFE",
        f"{resolved} is outside allowed roots {[str(r) for r in allowed_roots]}")


def _environment() -> dict[str, Any]:
    """Authoritative runtime environment recorded into the manifest."""
    return {
        "python": sys.version.split()[0],
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "numpy": np.__version__,
        "executor_version": "v5.compute.executor/1.0.0",
    }


# ---------------------------------------------------------------- executor

@dataclass
class LoadedInput:
    table: cio.Table
    provenance: InputProvenance


class SafeTabularExecutor:
    """Executes allowlisted ops over bounded tabular inputs.

    ``allowed_roots`` is mandatory and non-empty — an executor with no roots
    cannot read anything (fail closed).

    ``dataset_resolver`` is an optional ``(dataset_id, owner_id) -> Path |
    None`` callable (typically ``DatasetRegistry.resolve`` bound to an
    owner). When absent, ``rama://dataset/<id>`` inputs are rejected like
    every other ``rama://`` URN.
    """

    _DATASET_URN_RE = re.compile(r"^rama://dataset/([A-Za-z0-9_-]{1,128})$")

    def __init__(self, allowed_roots: list[str | Path],
                 dataset_resolver: Any = None):
        roots = [Path(r).expanduser() for r in allowed_roots]
        if not roots:
            raise ComputeError("CONFIG_ERROR",
                               "SafeTabularExecutor requires >=1 allowed root")
        self.allowed_roots = roots
        self._dataset_resolver = dataset_resolver

    # -- inputs ---------------------------------------------------------

    def _dataset_path(self, uri: str, owner_id: str | None) -> Path:
        """Resolve ``rama://dataset/<id>`` via the configured registry.

        Owner-scoped: the resolver only returns paths for datasets the
        job's ``owner_id`` owns — foreign ids surface as
        ``DATASET_NOT_FOUND`` (a FAILED result, same convention as other
        input-policy failures), never as a distinguishable error.
        """
        if self._dataset_resolver is None:
            raise ComputeError(
                "INPUT_UNSAFE",
                f"{uri!r}: rama:// dataset URNs require a dataset registry")
        m = self._DATASET_URN_RE.match(uri.strip())
        if m is None:
            raise ComputeError(
                "INPUT_UNSAFE",
                f"{uri!r}: unsupported dataset URN "
                f"(expected rama://dataset/<id>)")
        dataset_id = m.group(1)
        try:
            resolved = self._dataset_resolver(dataset_id, owner_id)
        except Exception as exc:  # resolver must fail closed, not crash
            log.warning("dataset resolve failed for %s", dataset_id,
                        exc_info=True)
            resolved = None
        if resolved is None:
            raise ComputeError(
                "DATASET_NOT_FOUND",
                f"dataset {dataset_id!r} not found")
        return Path(resolved)

    def _load_input(self, ref: Any,
                    owner_id: str | None = None) -> LoadedInput:
        uri = ref.uri.strip()
        dataset_id: str | None = None
        if urlparse(uri).scheme == "rama":
            path = self._dataset_path(uri, owner_id)
            m = self._DATASET_URN_RE.match(uri)
            dataset_id = m.group(1) if m else None
        else:
            path = resolve_input_uri(uri, self.allowed_roots)
        digest = cio.sha256_file(path)
        if ref.expected_sha256 and digest != ref.expected_sha256:
            raise ComputeError(
                "HASH_MISMATCH",
                f"input {ref.uri!r} sha256 {digest} != expected "
                f"{ref.expected_sha256}")
        try:
            table = cio.load_table(path)
        except cio.InputError as exc:
            raise ComputeError(exc.code, exc.detail) from exc
        prov = InputProvenance(
            uri=ref.uri,
            resolved_path=str(path),
            sha256=digest,
            size_bytes=path.stat().st_size,
            row_count=table.row_count,
            format=table.source_format,
            dataset_id=dataset_id,
        )
        return LoadedInput(table=table, provenance=prov)

    # -- job ------------------------------------------------------------

    def execute(self, job: ComputationJob) -> ComputeResult:
        """Run one job end-to-end. Always returns a ComputeResult — failures
        are FAILED/REJECTED results with a provenance manifest, not raises
        (contract violations before execution raise ComputeError instead)."""
        started = time.perf_counter()
        job_id = job.job_id

        # Contract-level validation: code_hash must match the declared spec —
        # a job cannot claim provenance for code it doesn't describe.
        expected_hash = compute_code_hash(job.transformation_spec, job.params)
        if job.code_hash != expected_hash:
            raise ComputeError(
                "CODE_HASH_MISMATCH",
                f"job {job_id} code_hash does not match its "
                f"transformation_spec+params")

        result_id = f"cmp_{uuid.uuid4().hex[:16]}"
        inputs: list[InputProvenance] = []
        try:
            loaded = [self._load_input(ref, owner_id=job.owner_id)
                      for ref in job.input_refs]
            inputs = [li.provenance for li in loaded]
            tables = [li.table for li in loaded]

            op_fn = get_op(job.transformation_spec.op.value)
            output = op_fn(tables, job.transformation_spec.args,
                           job.params)
            status = JobStatus.SUCCEEDED
            error = None
        except ComputeError as exc:
            output, status, error = None, JobStatus.FAILED, exc.to_dict()
        except cio.InputError as exc:
            # ops raise InputError for arg/column violations — same stable
            # code surface as input problems, still a clean FAILED result.
            output, status = None, JobStatus.FAILED
            error = {"code": exc.code, "detail": exc.detail}
        except Exception as exc:  # defensive: ops must not crash the service
            log.exception("compute job %s crashed", job_id)
            output, status = None, JobStatus.FAILED
            error = {"code": "INTERNAL_ERROR", "detail": str(exc)[:500]}

        manifest = ProvenanceManifest(
            job_id=job_id,
            status=status,
            code_hash=job.code_hash,
            transformation_spec=job.transformation_spec,
            params=job.params,
            inputs=inputs,
            env=_environment(),
        )
        return ComputeResult(
            result_id=result_id,
            job_id=job_id,
            owner_id=job.owner_id,
            status=status,
            output=output,
            manifest=manifest,
            error=error,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )


# ----------------------------------------------------------------- service

class ComputeService:
    """Synchronous compute service: submit job → execute → persist artifact.

    Artifacts are written as ``<result_id>.json`` (ComputeResult incl.
    manifest) plus ``<result_id>.manifest.json`` (standalone provenance) under
    ``results_dir``. Writes are atomic (tmp + replace). No code is ever
    stored or re-executed from artifacts — import/re-run is a later WP and
    must re-validate the spec through this same executor.
    """

    def __init__(self, results_dir: str | Path,
                 allowed_roots: list[str | Path],
                 event_target: Any = None,
                 datasets: Any = None):
        self.results_dir = Path(results_dir)
        self.results_dir.mkdir(parents=True, exist_ok=True)
        # Optional DatasetRegistry — when present, ``rama://dataset/<id>``
        # inputs resolve owner-scoped through it; absent → fail closed.
        resolver = None
        if datasets is not None:
            resolver = lambda ds_id, owner: datasets.resolve(owner, ds_id)
        self.executor = SafeTabularExecutor(
            allowed_roots, dataset_resolver=resolver)
        # Optional v4_domain_events target (PlatformDB / sqlite path /
        # connection) for ``v5.compute_run.*`` lifecycle events. ``None``
        # disables emission — direct/unit constructions stay silent.
        self._event_target = event_target

    def _emit(self, event_type: str, job: ComputationJob,
              result: ComputeResult | None = None,
              error: dict[str, Any] | None = None) -> None:
        """Best-effort ``v5.compute_run.*`` domain event; never raises."""
        if self._event_target is None:
            return
        owner = (job.owner_id or "").strip()
        actor = (v5_events.user_actor(owner) if owner
                 else v5_events.service_actor("v5.compute"))
        payload: dict[str, Any] = {
            "op": job.transformation_spec.op.value
                  if hasattr(job.transformation_spec.op, "value")
                  else str(job.transformation_spec.op),
            "input_count": len(job.input_refs),
        }
        if result is not None:
            payload["result_id"] = result.result_id
            payload["status"] = (result.status.value
                                 if hasattr(result.status, "value")
                                 else str(result.status))
            payload["duration_ms"] = result.duration_ms
        if error:
            payload["error"] = error
        v5_events.emit_event(
            self._event_target,
            event_type=event_type,
            object_type="v5_compute_run",
            object_id=job.job_id,
            actor=actor,
            payload=payload,
            correlation_id=job.job_id,
        )

    def submit(self, job: ComputationJob) -> ComputeResult:
        self._emit("v5.compute_run.submitted", job)
        try:
            result = self.executor.execute(job)
        except Exception as exc:
            self._emit("v5.compute_run.failed", job,
                       error={"code": getattr(exc, "code", "INTERNAL_ERROR"),
                              "detail": str(exc)[:300]})
            raise
        self._persist(result)
        status_value = (result.status.value if hasattr(result.status, "value")
                        else str(result.status))
        self._emit(
            "v5.compute_run.succeeded" if status_value == "succeeded"
            else "v5.compute_run.failed",
            job, result=result,
            error=result.error if status_value != "succeeded" else None)
        return result

    def _persist(self, result: ComputeResult) -> Path:
        path = self.results_dir / f"{result.result_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(path)
        mpath = self.results_dir / f"{result.result_id}.manifest.json"
        mtmp = mpath.with_suffix(".tmp")
        mtmp.write_text(
            result.manifest.model_dump_json(indent=2), encoding="utf-8")
        mtmp.replace(mpath)
        return path

    def load_result(self, result_id: str) -> ComputeResult | None:
        """Load a persisted artifact by result_id (no re-execution)."""
        if not result_id or "/" in result_id or ".." in result_id:
            return None
        path = self.results_dir / f"{result_id}.json"
        if not path.is_file():
            return None
        try:
            return ComputeResult.model_validate_json(path.read_text())
        except Exception:
            log.warning("corrupt compute artifact %s", path)
            return None


def build_job(job_id: str, input_uris: list[str],
              op: str, args: dict[str, Any] | None = None,
              params: dict[str, Any] | None = None,
              owner_id: str | None = None,
              expected_sha256: list[str | None] | None = None,
              env: ComputeEnv | None = None) -> ComputationJob:
    """Convenience constructor: derives ``code_hash`` from the spec so callers
    cannot forge a mismatched hash (the executor re-verifies anyway)."""
    spec = TransformationSpec(op=op, args=args or {})
    refs = []
    for i, uri in enumerate(input_uris):
        refs.append(InputRef(
            uri=uri,
            expected_sha256=(expected_sha256[i]
                             if expected_sha256 and i < len(expected_sha256)
                             else None)))
    return ComputationJob(
        job_id=job_id,
        owner_id=owner_id,
        input_refs=refs,
        transformation_spec=spec,
        params=params or {},
        code_hash=compute_code_hash(spec, params or {}),
        env=env or ComputeEnv(),
    )

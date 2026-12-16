"""V5 data-compute HTTP surface — ``/api/v5/compute/*``.

Thin adapter over ``rama_server.v5.compute.ComputeService`` (synchronous,
artifact-persisting — see ``v5/compute/executor.py`` for the sandbox
boundary). Additive, flag-gated (``v5.data_compute`` → 404 while off),
auth-required.

Endpoints:
  GET  /api/v5/compute/ops          op catalog (allowlist + arg shapes)
  POST /api/v5/compute/run          submit a computation job → ComputeResult
  GET  /api/v5/compute/runs/{id}    fetch a persisted result artifact

Run/result semantics: the executor is synchronous — ``submit`` returns the
``ComputeResult`` (status SUCCEEDED or FAILED with a provenance manifest)
immediately AND persists ``<data_root>/v5_compute/<result_id>.json`` +
``<result_id>.manifest.json``. There is no job queue in v1; ``runs/{id}``
reads back the persisted artifact without re-execution.

Durable jobs (Part-3 adoption): when the Sydney job runtime is available
(``app.state.sydney.jobs`` — present only while ``sydney_jobs_v1`` is on)
``POST /run`` instead enqueues a ``v5.compute_run`` job via the lazy
``_ensure``-style handler registration in ``v5.compute.jobs`` and returns
the queued job row; the worker thread runs the same ``ComputeService``
path and the artifact still lands under ``v5_compute/``. With the runtime
absent the endpoint keeps the synchronous response — flag-off behavior is
unchanged.

Auth/scope: mounted with ``require_rw_scope("knowledge:read",
"knowledge:write")`` — safe methods need ``knowledge:read``, POST needs
``knowledge:write`` (API keys; session users unaffected). Flags gate
availability only, never authz.

Path confinement: inputs resolve only under ``allowed_roots`` — always
``<data_root>/projects`` plus ``config.json → "v5" → "compute" →
"allowed_roots"`` (relative entries resolve against project_root), same
convention as ``v5_eng._eng_allowed_roots``. Escapes fail closed inside
the executor (FAILED result, ``INPUT_UNSAFE``) — never a 500.

Result visibility: ``result_id`` remains a 128-bit random token, but
fetches are now owner-scoped — ``ComputeResult.owner_id`` (recorded from
the submitting principal at ``submit``) must match the caller, or the
caller must be an admin; non-owners get 404 (existence is not
disclosed), matching the codebase's not-found convention. Artifacts
persisted before owner stamping (``owner_id`` null) keep the legacy
capability-token behavior. Compute jobs carry no project linkage today,
so there is no project-member bypass — owner-or-admin only.

Datasets: ``POST/GET /api/v5/compute/datasets*`` manage an owner-scoped
registry (``v5/compute/datasets.py``) of named CSV/TSV/JSONL datasets.
Registered datasets are usable as ``rama://dataset/<id>`` compute
inputs; dataset ids are content-hash derived (version == sha256) and
invisible to other principals.
"""
from __future__ import annotations

from ..data_paths import layout_path
import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile,
)
from pydantic import BaseModel, Field

from ..security import Principal, require_user
from ..v5.compute import (
    SCHEMA_VERSION,
    ComputeError,
    ComputeOp,
    ComputeService,
    InputError,
    InputRef,
    build_job,
    resolve_input_uri,
)
from ..v5.compute import io as cio
from ..v5.compute.datasets import DatasetRegistry
from ..v5.compute.ops import OPS
from ..v5.flags import v5_flag_enabled

router = APIRouter(prefix="/api/v5/compute", tags=["v5-compute"])

COMPUTE_FLAG = "v5.data_compute"

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ helpers

def require_compute(request: Request) -> None:
    """404 while the flag is off — the surface does not exist."""
    if not v5_flag_enabled(request.app.state.settings, COMPUTE_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")


def _compute_allowed_roots(request: Request) -> list[Path]:
    """Input confinement roots — mirrors ``v5_eng._eng_allowed_roots``.

    Always includes ``<data_root>/projects``; additional roots come from
    ``config.json → "v5" → "compute" → "allowed_roots"`` (relative entries
    resolve against ``settings.project_root``).
    """
    settings = request.app.state.settings
    roots = [Path(settings.data_root) / "projects"]
    compute_cfg = settings.section("v5").get("compute")
    extra = compute_cfg.get("allowed_roots") if isinstance(compute_cfg, dict) else None
    for entry in extra or []:
        p = Path(str(entry)).expanduser()
        roots.append(p if p.is_absolute()
                     else Path(settings.project_root) / p)
    return roots


def dataset_registry(request: Request) -> DatasetRegistry:
    """Per-app DatasetRegistry under ``<data_root>/v5_datasets``."""
    reg = getattr(request.app.state, "v5_dataset_registry", None)
    if reg is None:
        settings = request.app.state.settings
        reg = DatasetRegistry(layout_path(settings.data_root, "v5/datasets", "v5_datasets"))
        request.app.state.v5_dataset_registry = reg
    return reg


def compute_service(request: Request) -> ComputeService:
    """Per-app ComputeService over ``<data_root>/v5_compute`` artifacts.

    ``event_target`` routes ``v5.compute_run.*`` lifecycle events into the
    platform ``v4_domain_events`` table (picked up by ``/api/v5/activity``);
    ``None`` platform → emission is skipped, never fatal. The dataset
    registry enables ``rama://dataset/<id>`` inputs (owner-scoped).
    """
    svc = getattr(request.app.state, "v5_compute_service", None)
    if svc is None:
        settings = request.app.state.settings
        svc = ComputeService(
            results_dir=Path(settings.data_root) / "v5_compute",
            allowed_roots=_compute_allowed_roots(request),
            event_target=getattr(request.app.state, "platform", None),
            datasets=dataset_registry(request))
        request.app.state.v5_compute_service = svc
    return svc


def _dump(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _jobs_runtime(request: Request) -> Any | None:
    """Sydney job runtime when available (``sydney_jobs_v1`` flag-gated).

    ``app.state.sydney.jobs`` is ``None`` while the flag is off, so a
    ``None`` return here IS the sync-fallback signal — callers keep the
    in-request path. Mirrors ``routers/v4_research.py::_jobs_runtime``.
    """
    sydney = getattr(request.app.state, "sydney", None)
    if sydney is None:
        return None
    try:
        return getattr(sydney, "jobs", None)
    except Exception:  # noqa: BLE001 - runtime build must not break POST
        log.warning("v5.compute: sydney job runtime unavailable",
                    exc_info=True)
        return None


def _enqueue_compute(request: Request, job: Any) -> dict[str, Any] | None:
    """Lazily register ``v5.compute_run`` and enqueue ``job``.

    Returns the enqueued job row, or ``None`` when the Sydney job runtime
    is unavailable (caller falls back to synchronous ``submit``). The
    handler is registered per-runtime (idempotent — ``register_handler``
    overwrites the same kind) and closed over a fresh-service factory so
    the worker thread builds its own ``ComputeService``.
    """
    jobs = _jobs_runtime(request)
    if jobs is None:
        return None
    from ..v5.compute import jobs as compute_jobs
    settings = request.app.state.settings
    # Resolve everything request-scoped NOW — the factory runs later on a
    # worker thread where the Request object is gone.
    results_dir = Path(settings.data_root) / "v5_compute"
    allowed_roots = _compute_allowed_roots(request)
    datasets = DatasetRegistry(layout_path(settings.data_root, "v5/datasets", "v5_datasets"))
    # Resolve the event target NOW — the factory runs on a worker thread
    # where the Request object is gone. PlatformDB.connect() is safe to
    # call from worker threads (fresh connection per emit).
    event_target = getattr(request.app.state, "platform", None)

    def _service_factory() -> ComputeService:
        return ComputeService(results_dir=results_dir,
                              allowed_roots=allowed_roots,
                              event_target=event_target,
                              datasets=datasets)

    handler = jobs.handlers.get(compute_jobs.COMPUTE_JOB_KIND)
    if handler is None:
        handler = compute_jobs.make_handler(_service_factory)
    compute_jobs.register_handler(jobs, handler)
    return compute_jobs.enqueue_compute(jobs, job)


# ------------------------------------------------------------- op catalog

# Human/machine-readable catalog metadata. The *executable* allowlist is
# ``v5.compute.ops.OPS`` — this table only describes it for clients; keep
# the two in sync when adding ops (the service re-validates anyway).
OP_CATALOG: dict[str, dict[str, Any]] = {
    "describe": {
        "summary": "Schema inference + per-column profiles "
                   "(type, nulls, min/max/mean/std, distinct).",
        "inputs": {"min": 1, "max": 16},
        "args": {},
    },
    "aggregate": {
        "summary": "Group-by + summary metrics over a single table.",
        "inputs": {"min": 1, "max": 1},
        "args": {
            "group_by": "non-empty list of column names (required)",
            "metrics": "{column: [count|sum|mean|min|max|std|distinct]}",
        },
    },
    "correlate": {
        "summary": "Pearson/Spearman correlation over numeric column pairs.",
        "inputs": {"min": 1, "max": 1},
        "args": {
            "pairs": "optional [[col_a, col_b], ...]; default = all "
                     "numeric pairs (capped)",
            "method": "pearson | spearman (default pearson)",
            "columns": "optional restriction set for auto-pairing",
        },
    },
}


@router.get("/ops")
def list_ops(request: Request,
             p: Principal = Depends(require_user)) -> dict:
    require_compute(request)
    ops = []
    for name in sorted(OPS):
        meta = OP_CATALOG.get(name, {})
        ops.append({
            "name": name,
            "summary": meta.get("summary", ""),
            "inputs": meta.get("inputs", {}),
            "args": meta.get("args", {}),
        })
    return {"ops": ops, "schema_version": SCHEMA_VERSION}


# -------------------------------------------------------------------- run

class ComputeRunIn(BaseModel):
    """Job submission body. ``op`` is constrained to the ComputeOp
    allowlist by the contract enum — anything else is a 422."""
    op: ComputeOp
    inputs: list[InputRef] = Field(min_length=1, max_length=16)
    args: dict[str, Any] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)


@router.post("/run")
def run_compute(body: ComputeRunIn, request: Request,
                p: Principal = Depends(require_user)) -> dict:
    require_compute(request)
    job = build_job(
        job_id=f"job_{uuid.uuid4().hex[:16]}",
        input_uris=[ref.uri for ref in body.inputs],
        op=body.op.value,
        args=body.args,
        params=body.params,
        owner_id=p.user_id,
        expected_sha256=[ref.expected_sha256 for ref in body.inputs])
    # Durable path: sydney_jobs_v1 on → enqueue v5.compute_run on the
    # SydneyJobRuntime (idempotency key v5.compute_run:<job_id>); the worker
    # runs the same ComputeService.submit and persists the same artifact.
    enqueued = _enqueue_compute(request, job)
    if enqueued is not None:
        return {"job": _dump(job), "sydney_job": enqueued,
                "queued": True, "schema_version": SCHEMA_VERSION}
    try:
        result = compute_service(request).submit(job)
    except ComputeError as exc:
        # Contract-level rejections (hash mismatch, config) — input-policy
        # failures inside execute() already surface as FAILED results.
        raise HTTPException(status_code=400,
                            detail=exc.to_dict()) from None
    return {"result": _dump(result), "schema_version": SCHEMA_VERSION}


# ------------------------------------------------------------------- runs

@router.get("/runs/{result_id}")
def get_run(result_id: str, request: Request,
            p: Principal = Depends(require_user)) -> dict:
    """Fetch a persisted ComputeResult artifact (incl. provenance
    manifest). No re-execution.

    Owner-scoped: ``result.owner_id`` must equal the caller's user_id
    (admins bypass); foreign or missing results → 404 so existence is
    never disclosed. Pre-stamping artifacts (``owner_id`` null) remain
    fetchable by any ``knowledge:read`` holder — legacy capability-token
    posture, documented in the module docstring."""
    require_compute(request)
    result = compute_service(request).load_result(result_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Not found.")
    if (result.owner_id and result.owner_id != p.user_id
            and not p.is_admin):
        raise HTTPException(status_code=404, detail="Not found.")
    return {"result": _dump(result), "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------- datasets

class DatasetLocalIn(BaseModel):
    """Register an existing local file (must resolve under the compute
    ``allowed_roots`` — same confinement as run inputs)."""
    name: str | None = Field(default=None, max_length=256)
    path: str = Field(min_length=1, max_length=2048)


def _dataset_out(record: dict) -> dict:
    return {"dataset": record, "schema_version": SCHEMA_VERSION}


@router.post("/datasets", status_code=201)
async def register_dataset_upload(request: Request,
                                  file: UploadFile = File(...),
                                  name: str | None = Form(default=None),
                                  p: Principal = Depends(require_user)) -> dict:
    """Multipart upload → owner-scoped dataset (CSV/TSV/JSONL only).

    Bytes are staged under the registry root, validated through the
    shared bounded loader (``io.MAX_*`` caps → 400 on violation), then
    stored content-addressed. ``dataset_id`` is sha256-derived — the
    content hash IS the version.
    """
    require_compute(request)
    reg = dataset_registry(request)
    suffix = Path(file.filename or "").suffix.lower()
    stage_dir = reg.root / "staging"
    stage_dir.mkdir(parents=True, exist_ok=True)
    tmp = stage_dir / f"{uuid.uuid4().hex}{suffix}"
    size = 0
    try:
        with tmp.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > cio.MAX_FILE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"upload exceeds {cio.MAX_FILE_BYTES} byte cap")
                out.write(chunk)
        try:
            record = reg.register(tmp, name=name or file.filename,
                                  owner_id=p.user_id)
        except InputError as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": exc.code, "detail": exc.detail}) from None
        return _dataset_out(record)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


@router.post("/datasets/local", status_code=201)
def register_dataset_local(body: DatasetLocalIn, request: Request,
                           p: Principal = Depends(require_user)) -> dict:
    """Register a file already on disk — resolved under the compute
    ``allowed_roots`` exactly like a run input (escapes → 400)."""
    require_compute(request)
    reg = dataset_registry(request)
    try:
        path = resolve_input_uri(body.path, compute_service(request)
                                 .executor.allowed_roots)
    except ComputeError as exc:
        raise HTTPException(status_code=400,
                            detail=exc.to_dict()) from None
    try:
        record = reg.register(path, name=body.name, owner_id=p.user_id)
    except InputError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": exc.code, "detail": exc.detail}) from None
    return _dataset_out(record)


@router.get("/datasets")
def list_datasets(request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    """List the caller's datasets (owner-scoped — no shared listing)."""
    require_compute(request)
    recs = dataset_registry(request).list(p.user_id)
    return {"datasets": recs, "schema_version": SCHEMA_VERSION}


@router.get("/datasets/{dataset_id}")
def describe_dataset(dataset_id: str, request: Request,
                     p: Principal = Depends(require_user)) -> dict:
    """Describe one dataset — owner only; foreign/missing → 404."""
    require_compute(request)
    rec = dataset_registry(request).get(p.user_id, dataset_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return _dataset_out(rec)


@router.get("/datasets/{dataset_id}/preview")
def preview_dataset(dataset_id: str, request: Request,
                    limit: int = Query(default=25, ge=1, le=100),
                    p: Principal = Depends(require_user)) -> dict:
    """Return a bounded owner-scoped table preview and column validation."""
    require_compute(request)
    registry = dataset_registry(request)
    record = registry.get(p.user_id, dataset_id)
    path = registry.resolve(p.user_id, dataset_id)
    if record is None or path is None:
        raise HTTPException(status_code=404, detail="Not found.")
    try:
        table = cio.load_table(path)
    except cio.InputError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "detail": exc.detail},
        ) from None

    columns = []
    for index, name in enumerate(table.columns):
        non_empty = 0
        numeric = 0
        for row in table.rows:
            cell = row[index].strip()
            if not cell:
                continue
            non_empty += 1
            try:
                float(cell)
                numeric += 1
            except ValueError:
                pass
        columns.append({
            "name": name,
            "type": "number" if non_empty and numeric / non_empty >= 0.9 else "text",
            "non_empty": non_empty,
            "empty": table.row_count - non_empty,
        })
    return {
        "dataset_id": dataset_id,
        "name": record.get("name"),
        "sha256": record.get("sha256"),
        "format": table.source_format,
        "row_count": table.row_count,
        "columns": columns,
        "rows": [dict(zip(table.columns, row, strict=True))
                 for row in table.rows[:limit]],
        "sample_limit": limit,
        "truncated": table.row_count > limit,
        "truncated_cells": table.truncated_cells,
    }

"""V5 eng HTTP surface — repo intelligence + gated patch proposals.

Additive, flag-gated (``v5.eng_workspace`` → 404 while off), auth-required.

Policy posture (Phase-7 principle): the API *proposes and records*; the
policy gate lives in ``PatchStore.apply`` which refuses to run ``git
apply`` without a valid v4 approval bound to the exact patch payload.
Nothing here auto-applies.
"""
from __future__ import annotations

from ..data_paths import store_path
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_scope
from ..v5.flags import v5_flag_enabled
from ..v4.http import approval_service, scope_principal, v4_tenant
from ..v4.missions._common import (
    ApprovalNotFoundError, ApprovalStateError, ForbiddenError as V4Forbidden,
)
from ..v5.eng import patches as eng_patches
from ..v5.eng import repo_intel
from ..v5.eng import test_runner as eng_test_runner

log = logging.getLogger("rama.v5.eng.router")

router = APIRouter(tags=["v5-eng"])

ENG_FLAG = "v5.eng_workspace"
ISO_FLAG = "v5.eng_isolated_exec"

# Eng surfaces (repo intel, patch proposals, git apply, approvals) are
# admin-tier: API keys need the 'admin' scope. Session users are unaffected —
# require_scope only constrains api_key principals.
eng_dep = require_scope("admin")


# ------------------------------------------------------------------ helpers

def require_eng(request: Request) -> None:
    """404 while the eng flag is off — the surface does not exist."""
    if not v5_flag_enabled(request.app.state.settings, ENG_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")


def _eng_allowed_roots(request: Request) -> list[Path]:
    """Approved repo roots for ``register_repo``.

    Always includes ``<data_root>/projects``; additional roots come from
    ``config.json → "v5" → "eng" → "allowed_roots"`` (relative entries
    resolve against ``settings.project_root``). With neither configured,
    only the data_root projects dir is registrable.
    """
    settings = request.app.state.settings
    roots = [Path(settings.data_root) / "projects"]
    eng_cfg = settings.section("v5").get("eng")
    extra = eng_cfg.get("allowed_roots") if isinstance(eng_cfg, dict) else None
    for entry in extra or []:
        p = Path(str(entry)).expanduser()
        roots.append(p if p.is_absolute()
                     else Path(settings.project_root) / p)
    return roots


def eng_store(request: Request) -> eng_patches.PatchStore:
    """Per-app PatchStore over ``<data_root>/v5_eng.sqlite3``.

    When ``v5.eng_isolated_exec`` is enabled the store runs applies inside
    detached worktrees under ``<data_root>/v5_eng_isolation/``; otherwise
    the pre-WP-22 direct ``git apply`` behavior is kept.
    """
    store = getattr(request.app.state, "v5_eng_store", None)
    if store is None:
        settings = request.app.state.settings
        isolated = v5_flag_enabled(settings, ISO_FLAG)
        store = eng_patches.PatchStore(
            store_path(settings.data_root, "v5", "v5_eng.sqlite3"),
            allowed_roots=_eng_allowed_roots(request),
            denied_exact=[Path(settings.data_root),
                          Path(settings.users_root)],
            isolated_exec=isolated,
            isolation_root=Path(settings.data_root) / "v5_eng_isolation")
        request.app.state.v5_eng_store = store
    return store


def _collab_db_path(request: Request) -> Path:
    return store_path(request.app.state.settings.data_root, "v4", "v4_collab.sqlite3")


def _eng_workspaces(request: Request, p: Principal) -> frozenset[str]:
    """Workspace ids ``p`` may see eng patches in (tenant boundary).

    Same convention as ``routers/v4.py::_scope`` / ``v4_evidence.
    _visible_workspaces``: the caller's ``user["workspace_id"]`` binding
    plus memberships in ``v4_collab.sqlite3`` (``v4_workspace_members``).
    There is no implicit shared workspace — a patch only becomes
    cross-user visible when its creator explicitly binds it to a
    workspace (``workspace_id`` on create). Membership lookup failures
    close to the empty set (fail closed).
    """
    ids: set[str] = set()
    raw = p.user.get("workspace_id") if isinstance(p.user, dict) else None
    if raw:
        ids.add(str(raw))
    try:
        from ..v4.collab import _common as collab_common
        ids.update(collab_common.member_workspace_ids(
            _collab_db_path(request), v4_tenant(request), p.user_id))
    except Exception:  # noqa: BLE001 - membership lookup fails closed
        log.debug("v5.eng: collab membership lookup failed", exc_info=True)
    return frozenset(ids)


def intel_cache(request: Request) -> repo_intel.IntelCache:
    cache = getattr(request.app.state, "v5_eng_intel_cache", None)
    if cache is None:
        cache = repo_intel.IntelCache()
        request.app.state.v5_eng_intel_cache = cache
    return cache


def test_runner(request: Request) -> eng_test_runner.TestRunnerGateway:
    """Per-app TestRunnerGateway over the same PatchStore.

    The command catalog comes from ``config.json → v5 → eng →
    test_commands`` (strictly validated; malformed entries dropped) or
    the bounded default (pytest / npm test / tsc). Artifacts + manifest
    rows live under ``<data_root>/v5_eng_test_artifacts`` and the
    ``eng_test_runs`` table in ``v5_eng.sqlite3``.
    """
    runner = getattr(request.app.state, "v5_eng_testrunner", None)
    if runner is None:
        settings = request.app.state.settings
        eng_cfg = settings.section("v5").get("eng")
        raw_catalog = eng_cfg.get("test_commands") \
            if isinstance(eng_cfg, dict) else None
        catalog = eng_test_runner.catalog_from_config(raw_catalog)
        runner = eng_test_runner.TestRunnerGateway(
            eng_store(request), catalog=catalog,
            artifact_root=Path(settings.data_root)
            / "v5_eng_test_artifacts")
        request.app.state.v5_eng_testrunner = runner
    return runner


def _map_eng_error(exc: Exception) -> HTTPException:
    if isinstance(exc, eng_patches.EngNotFoundError):
        return HTTPException(404, "Not found.")
    if isinstance(exc, eng_patches.EngForbiddenError):
        return HTTPException(403, str(exc) or "Forbidden.")
    if isinstance(exc, (eng_patches.EngStateError, eng_patches.EngApplyError)):
        return HTTPException(409, str(exc))
    return HTTPException(500, "eng error")


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except eng_patches.EngError as exc:
        raise _map_eng_error(exc) from None


def _actor(p: Principal, is_admin: bool | None = None) -> tuple[str, bool]:
    return p.user_id, p.is_admin if is_admin is None else is_admin


# ------------------------------------------------------------------ schemas

class RepoIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    name: str | None = Field(default=None, max_length=200)


class PatchIn(BaseModel):
    files_changed: list[str] = Field(min_length=1, max_length=2000)
    diff: str = Field(min_length=1, max_length=eng_patches.MAX_DIFF_BYTES)
    rationale: str | None = Field(default=None, max_length=8000)
    verification_plan: list[str] | None = None
    title: str | None = Field(default=None, max_length=300)
    base_commit: str | None = Field(default=None, max_length=128)
    workspace_id: str | None = Field(default=None, max_length=200)


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject|approved|rejected)$")
    note: str | None = Field(default=None, max_length=2000)


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|deny)$")
    note: str | None = Field(default=None, max_length=2000)
    decision_payload_hash: str | None = Field(default=None, max_length=128)


class TestCommandIn(BaseModel):
    """One allowlisted verification command + bounded args."""
    name: str = Field(min_length=1, max_length=64)
    args: list[str] | None = Field(default=None, max_length=32)


class RunTestsIn(BaseModel):
    """``commands=None`` runs the whole catalog; else the named subset."""
    commands: list[TestCommandIn] | None = Field(
        default=None, max_length=eng_test_runner.MAX_COMMANDS_PER_RUN)


# -------------------------------------------------------------------- repos

@router.get("/api/v5/eng/repos")
def list_repos(request: Request, p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    actor, admin = _actor(p)
    return {"items": eng_store(request).list_repos(actor, admin),
            "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/repos", status_code=201)
def register_repo(body: RepoIn, request: Request,
                  p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    actor, _ = _actor(p)
    try:
        repo = eng_store(request).register_repo(actor, body.path, body.name)
    except eng_patches.EngError as exc:
        raise _map_eng_error(exc) from None
    return {"repo": repo, "schema_version": "v5.eng/1"}


@router.get("/api/v5/eng/repos/{repo_id}")
def get_repo(repo_id: str, request: Request,
             p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    actor, admin = _actor(p)
    repo = _call(eng_store(request).get_repo, repo_id, actor, admin)
    return {"repo": repo, "schema_version": "v5.eng/1"}


@router.get("/api/v5/eng/repos/{repo_id}/intel")
def repo_intel_endpoint(repo_id: str, request: Request,
                        refresh: bool = False,
                        p: Principal = Depends(eng_dep)) -> dict:
    """Read-only repo intelligence: file tree + language stats + entry
    points + git head. Cached per path (TTL); ``refresh=1`` bypasses."""
    require_eng(request)
    actor, admin = _actor(p)
    repo = _call(eng_store(request).get_repo, repo_id, actor, admin)
    result, meta = intel_cache(request).get(repo["path"], refresh=refresh)
    if "error" in result:
        raise HTTPException(422, result["error"])
    # persist snapshot for audit (best-effort — intel is derived data)
    try:
        eng_store(request).record_intel(repo_id, actor, admin, result)
    except eng_patches.EngError:
        pass
    return {"repo_id": repo_id, "intel": result, "cache": meta,
            "schema_version": "v5.eng/1"}


# ------------------------------------------------------------------ patches

@router.post("/api/v5/eng/repos/{repo_id}/patches", status_code=201)
def create_patch(repo_id: str, body: PatchIn, request: Request,
                 p: Principal = Depends(eng_dep)) -> dict:
    """Store a patch proposal. NEVER applies — review + approval required."""
    require_eng(request)
    actor, admin = _actor(p)
    ws = _eng_workspaces(request, p)
    patch = _call(eng_store(request).create_patch,
                  actor, repo_id,
                  files_changed=body.files_changed, diff=body.diff,
                  rationale=body.rationale,
                  verification_plan=body.verification_plan,
                  title=body.title, base_commit=body.base_commit,
                  workspace_id=body.workspace_id,
                  workspace_ids=ws, is_admin=admin)
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.get("/api/v5/eng/patches")
def list_patches(request: Request, repo_id: str | None = None,
                 state: str | None = None,
                 p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    actor, admin = _actor(p)
    items = eng_store(request).list_patches(
        actor, admin, repo_id=repo_id, state=state,
        workspace_ids=_eng_workspaces(request, p))
    return {"items": items, "schema_version": "v5.eng/1"}


@router.get("/api/v5/eng/patches/{patch_id}")
def get_patch(patch_id: str, request: Request,
              p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    actor, admin = _actor(p)
    patch = _call(eng_store(request).get_patch, patch_id, actor, admin,
                  _eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/submit")
def submit_patch(patch_id: str, request: Request,
                 p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    actor, admin = _actor(p)
    patch = _call(eng_store(request).submit_for_review, patch_id, actor,
                  admin, _eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/review")
def review_patch(patch_id: str, body: ReviewIn, request: Request,
                 p: Principal = Depends(eng_dep)) -> dict:
    """Independent review decision — the creator cannot self-review, and
    the reviewer must share the patch's owner/workspace visibility."""
    require_eng(request)
    actor, admin = _actor(p)
    approve = body.decision in ("approve", "approved")
    patch = _call(eng_store(request).decide_review, patch_id, actor,
                  approve, body.note, admin, _eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/withdraw")
def withdraw_patch(patch_id: str, request: Request,
                   p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    actor, admin = _actor(p)
    patch = _call(eng_store(request).withdraw, patch_id, actor, admin,
                  _eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/request-apply")
def request_apply(patch_id: str, request: Request,
                  p: Principal = Depends(eng_dep)) -> dict:
    """Open a v4 approval for ``eng.patch.apply`` on this exact patch
    payload. Apply remains blocked until the approval is granted."""
    require_eng(request)
    actor, admin = _actor(p)
    tenant = v4_tenant(request)
    v4p = scope_principal(p, tenant)
    store = eng_store(request)
    with approval_service(request) as approvals:
        patch = _call(store.request_apply, patch_id, actor,
                      approvals=approvals, v4_principal=v4p, is_admin=admin,
                      workspace_ids=_eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/apply")
def apply_patch(patch_id: str, request: Request,
                p: Principal = Depends(eng_dep)) -> dict:
    """Run ``git apply`` — policy gate: requires a valid approval bound to
    the exact patch payload (re-validated at execution time)."""
    require_eng(request)
    actor, admin = _actor(p)
    tenant = v4_tenant(request)
    v4p = scope_principal(p, tenant)
    store = eng_store(request)
    with approval_service(request) as approvals:
        patch = _call(store.apply, patch_id, actor,
                      approvals=approvals, v4_principal=v4p, is_admin=admin,
                      workspace_ids=_eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/request-promote")
def request_promote(patch_id: str, request: Request,
                    p: Principal = Depends(eng_dep)) -> dict:
    """Open a v4 ``eng.patch.promote`` approval bound to the VERIFIED
    isolated tree hash. Only valid after an isolated ``apply`` reached
    ``apply_state='verified'`` — the real repo is still untouched."""
    require_eng(request)
    actor, admin = _actor(p)
    tenant = v4_tenant(request)
    v4p = scope_principal(p, tenant)
    store = eng_store(request)
    with approval_service(request) as approvals:
        patch = _call(store.request_promote, patch_id, actor,
                      approvals=approvals, v4_principal=v4p, is_admin=admin,
                      workspace_ids=_eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/promote")
def promote_patch(patch_id: str, request: Request,
                  p: Principal = Depends(eng_dep)) -> dict:
    """Promote a verified isolated patch into the registered repo's
    working tree — requires a valid ``eng.patch.promote`` approval bound
    to the verified tree hash (re-validated at execution time)."""
    require_eng(request)
    actor, admin = _actor(p)
    tenant = v4_tenant(request)
    v4p = scope_principal(p, tenant)
    store = eng_store(request)
    with approval_service(request) as approvals:
        patch = _call(store.promote, patch_id, actor,
                      approvals=approvals, v4_principal=v4p, is_admin=admin,
                      workspace_ids=_eng_workspaces(request, p))
    return {"patch": patch, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/patches/{patch_id}/run-tests")
def run_patch_tests(patch_id: str, request: Request,
                    body: RunTestsIn | None = None,
                    p: Principal = Depends(eng_dep)) -> dict:
    """Run allowlisted verification commands against the patch's applied
    tree (isolated worktree when present, else repo root) and return the
    test-evidence manifest. Only for ``state='approved'`` patches with a
    testable ``apply_state``; creator-or-admin only (same rule as apply).
    Never a shell — argv allowlist + scrubbed env + per-command
    timeout/output caps."""
    require_eng(request)
    actor, admin = _actor(p)
    commands = [c.model_dump() for c in body.commands] \
        if body and body.commands else None
    result = _call(test_runner(request).run_tests, patch_id, actor,
                   is_admin=admin,
                   workspace_ids=_eng_workspaces(request, p),
                   commands=commands)
    return {"result": result, "schema_version": "v5.eng/1"}


# ------------------------------------------------------- approval surface

def _map_approval_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ApprovalNotFoundError):
        return HTTPException(404, "Approval not found.")
    if isinstance(exc, V4Forbidden):
        return HTTPException(403, "Forbidden.")
    if isinstance(exc, ApprovalStateError):
        return HTTPException(409, str(exc))
    return HTTPException(500, "approval error")


@router.get("/api/v5/eng/approvals/{approval_id}")
def get_eng_approval(approval_id: str, request: Request,
                     p: Principal = Depends(eng_dep)) -> dict:
    require_eng(request)
    tenant = v4_tenant(request)
    v4p = scope_principal(p, tenant)
    try:
        with approval_service(request) as approvals:
            appr = approvals.get(v4p, approval_id)
    except Exception as exc:
        raise _map_approval_error(exc) from None
    return {"approval": appr, "schema_version": "v5.eng/1"}


@router.post("/api/v5/eng/approvals/{approval_id}/decide")
def decide_eng_approval(approval_id: str, body: DecideIn, request: Request,
                        p: Principal = Depends(eng_dep)) -> dict:
    """Decide a pending eng approval (approve/deny). Separation of duties
    is enforced inside ApprovalService (requester cannot self-decide)."""
    require_eng(request)
    tenant = v4_tenant(request)
    v4p = scope_principal(p, tenant)
    try:
        with approval_service(request) as approvals:
            appr = approvals.decide(
                v4p, approval_id, body.decision, note=body.note,
                decision_payload_hash=body.decision_payload_hash)
    except Exception as exc:
        raise _map_approval_error(exc) from None
    return {"approval": appr, "schema_version": "v5.eng/1"}

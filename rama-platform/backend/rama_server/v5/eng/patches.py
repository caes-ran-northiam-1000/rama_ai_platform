"""V5 eng — patch-proposal store + gated apply.

A *patch proposal* is a model/worker-produced change set:

    {repo, base_commit, files_changed, diff, rationale, verification_plan}

Lifecycle (review states — explicit, never auto-applied):

    proposed → in_review → approved | rejected
    proposed|in_review → withdrawn        (creator or admin)

Apply states (separate axis — policy-gated execution):

    none → pending_approval → applied | failed            (direct mode)
    none → pending_approval → verified → promote_pending → applied | failed
                                                          (isolated mode)

``request_apply`` opens a v4 ``ApprovalService`` request
(``action_type="eng.patch.apply"``) whose payload hash binds the exact
patch (id + repo + base_commit + diff sha256). ``apply`` re-validates
that approval via ``ApprovalService.validate_for_execution`` — approval
is NOT authorization; the caller must still enforce its own access
control — then runs ``git apply``.

Two execution modes (``v5.eng_isolated_exec`` flag, WP-22):

- **direct** (flag off, default): ``git apply`` runs in the registered
  repo's working tree — the pre-isolation behavior, unchanged.
- **isolated** (flag on): ``git apply`` runs inside a detached
  ``git worktree`` under ``<data_root>/v5_eng_isolation/<patch_id>/`` at
  ``base_commit`` with a scrubbed environment (see ``worktrees.py``).
  The changed-path set is audited against ``files_changed`` and the
  resulting tree hash (``git write-tree``) is recorded. The real repo is
  NEVER touched: promotion is a separate explicit step —
  ``request_promote`` opens a second v4 approval
  (``eng.patch.promote``) bound to ``{patch_id, verified_tree, ...}`` and
  ``promote`` re-applies the stored diff in the real repo only after
  that approval validates and the base-commit guard still holds.

Storage: dedicated ``<data_root>/v5_eng.sqlite3`` (service-owned, per
ADR-05). Registered in ``v5/storage_manifest.yaml``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from collections.abc import Callable

from ... import dbutil
from .. import events as v5_events
from . import repo_intel
from . import worktrees
from datetime import UTC

log = logging.getLogger("rama.v5.eng.patches")

SCHEMA_VERSION = 3
STORE_NAME = "v5.eng"
APPLY_ACTION_TYPE = "eng.patch.apply"
PROMOTE_ACTION_TYPE = "eng.patch.promote"
_GIT = shutil.which("git") or "git"
GIT_TIMEOUT_S = 60
MAX_DIFF_BYTES = 2 * 1024 * 1024          # 2 MiB unified diff cap

DDL = """
CREATE TABLE IF NOT EXISTS eng_repos (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  path TEXT NOT NULL UNIQUE,
  owner_id TEXT NOT NULL,
  is_git INTEGER NOT NULL DEFAULT 0,
  head_commit TEXT,
  created_at TEXT NOT NULL,
  last_intel_json TEXT,
  intel_at TEXT,
  enabled INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_eng_repos_owner ON eng_repos(owner_id);

CREATE TABLE IF NOT EXISTS eng_patches (
  id TEXT PRIMARY KEY,
  repo_id TEXT NOT NULL REFERENCES eng_repos(id),
  repo_path TEXT NOT NULL,
  base_commit TEXT,
  title TEXT,
  files_changed_json TEXT NOT NULL,
  diff_sha256 TEXT NOT NULL,
  diff TEXT NOT NULL,
  rationale TEXT,
  verification_plan_json TEXT,
  state TEXT NOT NULL DEFAULT 'proposed',
  workspace_id TEXT,
  reviewed_by TEXT,
  reviewed_at TEXT,
  review_note TEXT,
  apply_approval_id TEXT,
  apply_payload_json TEXT,
  apply_state TEXT NOT NULL DEFAULT 'none',
  apply_result_json TEXT,
  applied_by TEXT,
  applied_at TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_eng_patches_repo ON eng_patches(repo_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_eng_patches_owner ON eng_patches(created_by, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_eng_patches_state ON eng_patches(state, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_eng_patches_ws ON eng_patches(workspace_id, created_at DESC);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str,
                   decl: str) -> None:
    """PRAGMA-guarded additive column migration (idempotent)."""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

PATCH_STATES = ("proposed", "in_review", "approved", "rejected", "withdrawn")
APPLY_STATES = ("none", "pending_approval", "verified", "promote_pending",
                "applied", "failed")

_JSON_FIELDS = ("files_changed_json", "verification_plan_json",
                "apply_payload_json", "apply_result_json",
                "promote_payload_json", "last_intel_json")


# ------------------------------------------------------------------ errors

class EngError(Exception):
    """Base error for the eng slice."""


class EngNotFoundError(EngError):
    pass


class EngStateError(EngError):
    """Illegal lifecycle transition or precondition failure."""


class EngForbiddenError(EngError):
    pass


class EngApplyError(EngError):
    """Approval missing/invalid, or git apply failed."""


def _utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _new_id(prefix: str) -> str:
    import uuid
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def diff_sha256(diff: str) -> str:
    return hashlib.sha256(diff.encode("utf-8")).hexdigest()


def _dumps(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _loads(raw: str | None, default: Any) -> Any:
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _row_to_dict(row: sqlite3.Row, json_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    data = dict(row)
    for name in json_fields:
        if name.endswith("_json"):
            key = name[:-5]
            data[key] = _loads(data.pop(name, None),
                               [] if key.endswith("s") else {})
    # normalize: files_changed/verification_plan are lists
    data["files_changed"] = data.get("files_changed") or []
    data["verification_plan"] = data.get("verification_plan") or []
    return data


# ------------------------------------------------------- repo path policy
#
# ``register_repo`` never accepts an arbitrary filesystem path. A candidate
# must (a) resolve to an existing directory inside one of the approved
# ``allowed_roots`` (canonical containment — ``..`` segments and symlink
# escapes collapse during ``resolve()`` and are compared post-resolution),
# (b) not be or live under a sensitive system/credential directory, and
# (c) be a real git work tree. Non-git or missing paths are refused — a
# registered repo must be something ``git apply`` can actually target.

#: Resolved-at-check sensitive locations, split by match semantics:
#: - ``_SENSITIVE_PREFIX``: candidate equal to or beneath is refused
#:   (system dirs + credential dirs like ``~/.ssh``).
#: - ``_SENSITIVE_EXACT``: only an exact registration is refused (``/``
#:   and the user's home dir — legitimate repos live *under* home, so it
#:   must not be prefix-denied).
def _resolved(p: Path) -> Path:
    try:
        return p.resolve()
    except OSError:
        return p


def _sensitive_prefixes() -> tuple[Path, ...]:
    home = Path.home()
    return tuple(_resolved(c) for c in [
        Path("/etc"), Path("/usr"), Path("/bin"), Path("/sbin"),
        Path("/System"), Path("/Library"),
        home / ".ssh", home / ".aws", home / ".gnupg",
        home / ".kube", home / ".docker", home / ".config",
        home / ".azure", home / ".gcloud",
    ])


def _sensitive_exact() -> frozenset[Path]:
    return frozenset({_resolved(Path("/")), _resolved(Path.home())})


def _under(path: Path, root: Path) -> bool:
    "True when ``path`` equals ``root`` or lives beneath it."
    return path == root or root in path.parents


def _check_repo_path(path: str | os.PathLike,
                     allowed_roots: tuple[Path, ...],
                     denied_exact: tuple[Path, ...] = ()) -> Path:
    """Validate + canonicalize a candidate repo path.

    Returns the resolved path on success; raises
    EngStateError/EngForbiddenError otherwise. The git work-tree check
    is the caller's job (needs the resolved path).
    """
    try:
        candidate = Path(os.fspath(path)).expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise EngStateError(f"cannot resolve repo path: {path}") from exc
    # app-internal exact denies (e.g. the data_root itself — its *children*
    # like <data_root>/projects stay reachable via the allowlist)
    for denied in denied_exact:
        try:
            if candidate == denied.resolve():
                raise EngForbiddenError(
                    f"repo path is inside application data: {path}")
        except OSError:
            if candidate == denied:
                raise EngForbiddenError(
                    f"repo path is inside application data: {path}") from None
    # sensitive system/credential dirs — prefix deny, plus exact denies
    # for ``/`` and the home dir itself.
    if candidate in _sensitive_exact():
        raise EngForbiddenError(f"repo path is a sensitive location: {path}")
    for sens in _sensitive_prefixes():
        if _under(candidate, sens):
            raise EngForbiddenError(
                f"repo path is a sensitive location: {path}")
    # canonical containment under an approved root
    roots = []
    for r in allowed_roots:
        try:
            roots.append(r.resolve())
        except OSError:
            roots.append(r)
    if not any(_under(candidate, root) for root in roots):
        raise EngForbiddenError(
            f"repo path is outside the approved roots: {path}")
    # Check existence last so policy errors do not reveal whether protected paths exist.
    if not candidate.is_dir():
        raise EngStateError(f"not a directory: {path}")
    return candidate


# --------------------------------------------------------------------- store

class PatchStore:
    """SQLite-backed repo registry + patch-proposal lifecycle.

    ``db`` may be a path or an open connection (tests inject tmp paths).
    Writes are serialized by an RLock; each public method commits.

    ``allowed_roots`` is the approved-root policy for
    :meth:`register_repo` — canonical containment is enforced against
    these resolved directories (empty ⇒ every registration is refused).
    ``denied_exact`` lists app-internal paths refused by exact match
    (e.g. the data root itself; approved children such as
    ``<data_root>/projects`` remain reachable).
    """

    def __init__(self, db: str | Path | sqlite3.Connection, *,
                 allowed_roots: Any = None,
                 denied_exact: Any = None,
                 isolated_exec: bool = False,
                 isolation_root: str | Path | None = None,
                 worktree_ttl_s: float = 24 * 3600.0):
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        if self._owns_conn:
            path = Path(db)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = dbutil.connect(path, timeout=10, wal=True,
                                       check_same_thread=False)
            db_dir = path.parent
        else:
            self.conn = db
            db_dir = None
        self.conn.row_factory = sqlite3.Row
        self._allowed_roots = tuple(
            Path(os.fspath(r)).expanduser() for r in (allowed_roots or ()))
        self._denied_exact = tuple(
            Path(os.fspath(r)).expanduser() for r in (denied_exact or ()))
        # WP-22 isolated execution: when enabled, apply() runs inside a
        # detached git worktree and promote() is a separate approval step.
        self._isolated_exec = bool(isolated_exec)
        if isolation_root is not None:
            root = Path(isolation_root).expanduser()
        elif db_dir is not None:
            root = db_dir / "v5_eng_isolation"
        elif self._isolated_exec:
            raise EngStateError(
                "isolated_exec requires isolation_root when db is an "
                "open connection")
        else:
            root = None
        self._worktrees = worktrees.WorktreeManager(root) \
            if self._isolated_exec else None
        self._worktree_ttl_s = float(worktree_ttl_s)
        self._lock = threading.RLock()
        with self._lock:
            self.conn.executescript(DDL)
            # additive migrations for stores created before newer columns
            _ensure_column(self.conn, "eng_patches", "workspace_id",
                           "TEXT")
            _ensure_column(self.conn, "eng_patches", "exec_mode", "TEXT")
            _ensure_column(self.conn, "eng_patches", "worktree_path", "TEXT")
            _ensure_column(self.conn, "eng_patches", "verified_tree", "TEXT")
            _ensure_column(self.conn, "eng_patches",
                           "promote_approval_id", "TEXT")
            _ensure_column(self.conn, "eng_patches",
                           "promote_payload_json", "TEXT")
            dbutil.stamp_schema_version(self.conn, STORE_NAME, SCHEMA_VERSION)
            self.conn.commit()

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> PatchStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------- helpers

    def _repo_visible(self, row: sqlite3.Row | None,
                      actor_id: str, is_admin: bool) -> bool:
        return row is not None and (is_admin or row["owner_id"] == actor_id)

    @staticmethod
    def _workspace_set(workspace_ids: Any) -> frozenset[str]:
        return frozenset(str(w) for w in (workspace_ids or ()) if w)

    def _patch_visible(self, row: sqlite3.Row | None,
                       actor_id: str, is_admin: bool,
                       workspace_ids: Any = None) -> bool:
        """Patch READ visibility: owner, admin, or member of the patch's
        bound workspace (``workspace_id`` set at creation and verified
        against the caller's workspace memberships by the router).

        Patches with ``workspace_id IS NULL`` are private to their
        creator (+admins). Independent review therefore requires the
        creator to bind the proposal to a shared workspace — mirroring
        the v4 mission visibility rule (``owner_id`` OR
        ``workspace_id IN principal.workspace_ids``). Mutation roles are
        unchanged: submit/withdraw = creator, review = non-creator,
        apply = creator/admin + v4 approval."""
        if row is None:
            return False
        if is_admin or row["created_by"] == actor_id:
            return True
        ws = row["workspace_id"]
        return bool(ws) and ws in self._workspace_set(workspace_ids)

    def _get_repo_row(self, repo_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM eng_repos WHERE id=?", (repo_id,)).fetchone()

    def _get_patch_row(self, patch_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM eng_patches WHERE id=?", (patch_id,)).fetchone()

    def _require_patch(self, patch_id: str, actor_id: str,
                       is_admin: bool,
                       workspace_ids: Any = None) -> sqlite3.Row:
        row = self._get_patch_row(patch_id)
        if not self._patch_visible(row, actor_id, is_admin, workspace_ids):
            raise EngNotFoundError(f"patch {patch_id!r} not found")
        return row

    # --------------------------------------------------------------- repos

    def register_repo(self, owner_id: str, path: str | os.PathLike,
                      name: str | None = None,
                      allowed_roots: Any = None) -> dict[str, Any]:
        """Register a repo directory — policy-gated.

        The candidate must resolve inside an approved root
        (``allowed_roots`` argument, else the store's configured
        ``allowed_roots``), must not be a sensitive/app-internal
        location, must exist, and must be a git work tree. ``..``
        segments and symlink escapes are neutralized by resolving before
        the containment check.
        """
        roots = self._allowed_roots if allowed_roots is None \
            else tuple(Path(os.fspath(r)).expanduser()
                       for r in allowed_roots)
        resolved = _check_repo_path(path, roots, self._denied_exact)
        # must be a real git work tree — patches are ``git apply`` diffs
        # against a base commit, so a non-git dir is not registrable.
        inside = repo_intel._git(resolved, "rev-parse",
                                 "--is-inside-work-tree")
        if inside != "true":
            raise EngStateError(f"not a git work tree: {path}")
        head = repo_intel._git(resolved, "rev-parse", "HEAD")
        repo_id = _new_id("repo")
        now = _utcnow()
        with self._lock:
            try:
                self.conn.execute(
                    """INSERT INTO eng_repos
                       (id, name, path, owner_id, is_git, head_commit,
                        created_at, enabled)
                       VALUES (?,?,?,?,?,?,?,1)""",
                    (repo_id, (name or resolved.name)[:200], str(resolved),
                     owner_id, 1, head, now))
            except sqlite3.IntegrityError:
                raise EngStateError(
                    f"repo path already registered: {resolved}") from None
            self.conn.commit()
        return self.get_repo(repo_id, owner_id, is_admin=True)

    def get_repo(self, repo_id: str, actor_id: str,
                 is_admin: bool = False) -> dict[str, Any]:
        row = self._get_repo_row(repo_id)
        if not self._repo_visible(row, actor_id, is_admin):
            raise EngNotFoundError(f"repo {repo_id!r} not found")
        data = dict(row)
        data["last_intel"] = _loads(data.pop("last_intel_json", None), None)
        return data

    def list_repos(self, actor_id: str, is_admin: bool = False
                   ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM eng_repos"
        params: list[Any] = []
        if not is_admin:
            sql += " WHERE owner_id=?"
            params.append(actor_id)
        sql += " ORDER BY created_at DESC"
        out = []
        for row in self.conn.execute(sql, params).fetchall():
            data = dict(row)
            data.pop("last_intel_json", None)
            out.append(data)
        return out

    def record_intel(self, repo_id: str, actor_id: str,
                     is_admin: bool, intel: dict[str, Any]) -> dict[str, Any]:
        """Persist the latest intel snapshot on the repo row (audit trail)."""
        row = self._get_repo_row(repo_id)
        if not self._repo_visible(row, actor_id, is_admin):
            raise EngNotFoundError(f"repo {repo_id!r} not found")
        with self._lock:
            self.conn.execute(
                "UPDATE eng_repos SET last_intel_json=?, intel_at=? WHERE id=?",
                (_dumps(intel), _utcnow(), repo_id))
            self.conn.commit()
        return self.get_repo(repo_id, actor_id, is_admin)

    # ------------------------------------------------------------- patches

    def create_patch(self, owner_id: str, repo_id: str, *,
                     files_changed: list[str], diff: str,
                     rationale: str | None = None,
                     verification_plan: list[str] | None = None,
                     title: str | None = None,
                     base_commit: str | None = None,
                     workspace_id: str | None = None,
                     workspace_ids: Any = None,
                     is_admin: bool = False) -> dict[str, Any]:
        """Store a patch proposal. NEVER applies anything.

        ``workspace_id`` binds the proposal to a shared review workspace:
        non-admin creators may only bind a workspace they belong to
        (``workspace_ids`` = the caller's resolved memberships, same
        convention as the router's collab lookup). ``None`` keeps the
        patch private to its creator + admins.
        """
        if not isinstance(files_changed, list) or not files_changed \
                or not all(isinstance(f, str) and f for f in files_changed):
            raise EngStateError("files_changed must be a non-empty list of paths")
        if not isinstance(diff, str) or not diff.strip():
            raise EngStateError("diff must be a non-empty unified diff")
        if len(diff.encode("utf-8")) > MAX_DIFF_BYTES:
            raise EngStateError("diff exceeds 2 MiB limit")
        ws = (workspace_id or "").strip() or None
        if ws and not is_admin and ws not in self._workspace_set(workspace_ids):
            raise EngForbiddenError(
                "cannot bind patch to a workspace you do not belong to")
        repo = self._get_repo_row(repo_id)
        # repos are owner-scoped: only the registrant may attach proposals
        if repo is None or repo["owner_id"] != owner_id:
            raise EngNotFoundError(f"repo {repo_id!r} not found")
        if not repo["enabled"]:
            raise EngStateError("repo is disabled")
        base = (base_commit or "").strip() or repo["head_commit"]
        patch_id = _new_id("patch")
        now = _utcnow()
        with self._lock:
            self.conn.execute(
                """INSERT INTO eng_patches
                   (id, repo_id, repo_path, base_commit, title,
                    files_changed_json, diff_sha256, diff, rationale,
                    verification_plan_json, state, workspace_id,
                    created_by, created_at, updated_at, version)
                   VALUES (?,?,?,?,?,?,?,?,?,?, 'proposed', ?,?,?,?,1)""",
                (patch_id, repo_id, repo["path"], base, (title or "")[:300],
                 _dumps(sorted(set(files_changed))), diff_sha256(diff), diff,
                 (rationale or "")[:8000], _dumps(verification_plan or []),
                 ws, owner_id, now, now))
            self.conn.commit()
        patch = self.get_patch(patch_id, owner_id, is_admin=True)
        self._emit("v5.eng_patch.proposed", patch, owner_id, is_admin=True,
                   payload={"repo_id": repo_id, "repo_path": repo["path"],
                    "base_commit": base, "diff_sha256": patch["diff_sha256"],
                    "files_changed": sorted(set(files_changed)),
                    "workspace_id": ws})
        return patch

    def get_patch(self, patch_id: str, actor_id: str,
                  is_admin: bool = False,
                  workspace_ids: Any = None) -> dict[str, Any]:
        row = self._require_patch(patch_id, actor_id, is_admin, workspace_ids)
        return _row_to_dict(row, _JSON_FIELDS)

    def list_patches(self, actor_id: str, is_admin: bool = False, *,
                     repo_id: str | None = None,
                     state: str | None = None,
                     workspace_ids: Any = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM eng_patches WHERE 1=1"
        params: list[Any] = []
        # tenant boundary: owner OR bound-workspace member (admins see all)
        if not is_admin:
            ws_ids = [w for w in self._workspace_set(workspace_ids)]
            if ws_ids:
                marks = ",".join("?" for _ in ws_ids)
                sql += (" AND (created_by=? OR (workspace_id IS NOT NULL"
                        f" AND workspace_id IN ({marks})))")
                params.append(actor_id)
                params.extend(sorted(ws_ids))
            else:
                sql += " AND created_by=?"
                params.append(actor_id)
        if repo_id:
            sql += " AND repo_id=?"
            params.append(repo_id)
        if state:
            sql += " AND state=?"
            params.append(state)
        sql += " ORDER BY created_at DESC LIMIT 500"
        return [_row_to_dict(r, _JSON_FIELDS)
                for r in self.conn.execute(sql, params).fetchall()]

    def _transition(self, patch_id: str, actor_id: str, is_admin: bool,
                    allowed_from: tuple[str, ...], new_state: str,
                    extra_sets: str = "", extra_params: tuple = (),
                    require_owner: bool = False,
                    workspace_ids: Any = None) -> dict[str, Any]:
        with self._lock:
            row = self._require_patch(patch_id, actor_id, is_admin,
                                      workspace_ids)
            if require_owner and row["created_by"] != actor_id and not is_admin:
                raise EngForbiddenError("only the patch creator may do this")
            if row["state"] not in allowed_from:
                raise EngStateError(
                    f"cannot move patch from {row['state']!r} to {new_state!r}")
            now = _utcnow()
            # extra_sets is an internal constant (", col=?" fragments
            # only) — never user input; params stay bound.
            self.conn.execute(
                f"""UPDATE eng_patches SET state=?, updated_at=?, version=version+1
                    {extra_sets} WHERE id=?""",  # noqa: S608
                (new_state, now, *extra_params, patch_id))
            self.conn.commit()
        return self.get_patch(patch_id, actor_id, is_admin, workspace_ids)

    def submit_for_review(self, patch_id: str, actor_id: str,
                          is_admin: bool = False,
                          workspace_ids: Any = None) -> dict[str, Any]:
        return self._transition(patch_id, actor_id, is_admin,
                                ("proposed",), "in_review",
                                require_owner=True,
                                workspace_ids=workspace_ids)

    def decide_review(self, patch_id: str, actor_id: str, approve: bool,
                      note: str | None = None,
                      is_admin: bool = False,
                      workspace_ids: Any = None) -> dict[str, Any]:
        """Independent review: the patch creator may NOT review their own
        proposal (separation of duties, mirrors the approval contract).
        The reviewer must be able to *see* the patch — i.e. be the owner,
        an admin, or a member of the patch's bound workspace."""
        row = self._require_patch(patch_id, actor_id, is_admin,
                                  workspace_ids)
        if row["created_by"] == actor_id and not is_admin:
            raise EngForbiddenError("creator cannot review their own patch")
        return self._transition(
            patch_id, actor_id, is_admin, ("in_review",),
            "approved" if approve else "rejected",
            extra_sets=", reviewed_by=?, reviewed_at=?, review_note=?",
            extra_params=(actor_id, _utcnow(), (note or "")[:2000] or None),
            workspace_ids=workspace_ids)

    def withdraw(self, patch_id: str, actor_id: str,
                 is_admin: bool = False,
                 workspace_ids: Any = None) -> dict[str, Any]:
        return self._transition(patch_id, actor_id, is_admin,
                                ("proposed", "in_review"), "withdrawn",
                                require_owner=True,
                                workspace_ids=workspace_ids)

    # ------------------------------------------------------- apply gating

    def apply_payload(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Canonical action payload bound into the approval hash."""
        return {
            "patch_id": patch["id"],
            "repo_id": patch["repo_id"],
            "repo_path": patch["repo_path"],
            "base_commit": patch.get("base_commit"),
            "diff_sha256": patch["diff_sha256"],
            "files_changed": sorted(patch.get("files_changed") or []),
        }

    def request_apply(self, patch_id: str, actor_id: str, *,
                      approvals: Any, v4_principal: Any,
                      is_admin: bool = False,
                      workspace_ids: Any = None,
                      expires_at: str | None = None) -> dict[str, Any]:
        """Open a v4 approval for ``eng.patch.apply`` on this exact patch.

        ``approvals`` is a ``v4.missions.approvals.ApprovalService``;
        ``v4_principal`` a ``v4.missions._common.Principal``. The patch row
        records the approval id + payload so ``apply`` can re-validate.
        """
        patch = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        self._require_apply_actor(patch, actor_id, is_admin)
        if patch["state"] != "approved":
            raise EngStateError(
                f"patch must be 'approved' to request apply (is {patch['state']!r})")
        if patch["apply_state"] == "pending_approval" \
                and patch.get("apply_approval_id"):
            raise EngStateError("an apply approval is already pending")
        payload = self.apply_payload(patch)
        appr = approvals.create(
            v4_principal,
            action_type=APPLY_ACTION_TYPE,
            action_payload=payload,
            purpose=patch.get("rationale") or "Apply approved eng patch",
            consequence="Runs `git apply` on the registered repo working "
                        "tree (no commit). Reversible via git checkout.",
            data_scope={"repo_path": patch["repo_path"],
                        "repo_id": patch["repo_id"]},
            permissions=["fs:repo-write", "proc:git-apply"],
            reversible=True,
            evidence={"patch_id": patch_id,
                      "diff_sha256": patch["diff_sha256"],
                      "base_commit": patch.get("base_commit"),
                      "reviewed_by": patch.get("reviewed_by")},
            expires_at=expires_at,
        )
        with self._lock:
            self.conn.execute(
                """UPDATE eng_patches
                   SET apply_approval_id=?, apply_payload_json=?,
                       apply_state='pending_approval', updated_at=?,
                       version=version+1
                   WHERE id=?""",
                (appr["id"], _dumps(payload), _utcnow(), patch_id))
            self.conn.commit()
        out = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        out["approval"] = appr
        return out

    @staticmethod
    def _require_apply_actor(patch: dict[str, Any], actor_id: str,
                             is_admin: bool) -> None:
        """Only the patch creator (or an admin) may request/execute apply —
        review visibility is owner/workspace-scoped but execution stays
        scoped to the creator."""
        if patch["created_by"] != actor_id and not is_admin:
            raise EngForbiddenError("only the patch creator may apply")

    # -- git apply ---------------------------------------------------------

    @staticmethod
    def _git_apply(repo_path: str, diff: str,
                   runner: Callable | None = None) -> dict[str, Any]:
        """``git apply --check`` then ``git apply``. Injectable for tests."""
        if runner is not None:
            return runner(repo_path, diff)
        def run(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(
                [_GIT, "-C", repo_path, *args], input=diff,
                capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
                check=False)
        check = run("apply", "--check")
        if check.returncode != 0:
            return {"ok": False, "stage": "check",
                    "error": (check.stderr or check.stdout or "")[-2000:]}
        proc = run("apply")
        return {"ok": proc.returncode == 0, "stage": "apply",
                "error": None if proc.returncode == 0
                else (proc.stderr or proc.stdout or "")[-2000:],
                "stdout": (proc.stdout or "")[-2000:]}

    def apply(self, patch_id: str, actor_id: str, *,
              approvals: Any, v4_principal: Any,
              is_admin: bool = False,
              workspace_ids: Any = None,
              runner: Callable | None = None) -> dict[str, Any]:
        """Execute ``git apply`` — ONLY with a valid, unexpired, unrevoked
        approval bound to this exact payload. Approval ≠ authorization:
        callers must still enforce their own access control."""
        patch = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        self._require_apply_actor(patch, actor_id, is_admin)
        if patch["state"] != "approved":
            raise EngStateError(
                f"patch must be 'approved' to apply (is {patch['state']!r})")
        if patch["apply_state"] == "applied":
            raise EngStateError("patch already applied")
        if patch["apply_state"] != "pending_approval" \
                or not patch.get("apply_approval_id"):
            raise EngApplyError("no pending apply approval — call request_apply")
        payload = patch.get("apply_payload") or self.apply_payload(patch)
        # Policy gate: re-validate the approval at execution time.
        try:
            approvals.validate_for_execution(
                v4_principal,
                action_type=APPLY_ACTION_TYPE,
                action_payload=payload,
            )
        except Exception as exc:  # ApprovalStateError et al.
            raise EngApplyError(f"approval check failed: {exc}") from None

        # Integrity guard: the stored diff bytes must still hash to the
        # diff_sha256 the approval payload binds. Catches post-approval
        # tampering of the diff column (payload uses the stored sha, so
        # without this check swapped bytes would execute under a valid
        # approval for different content).
        if diff_sha256(patch["diff"]) != patch["diff_sha256"]:
            result = {"ok": False, "stage": "integrity",
                      "error": "stored diff does not match diff_sha256 "
                               "bound into the approval"}
            self._record_apply_result(patch_id, "failed", result, actor_id)
            raise EngApplyError(result["error"])

        # Base-moved guard: refuse if HEAD no longer matches base_commit.
        head = repo_intel._git(Path(patch["repo_path"]), "rev-parse", "HEAD")
        if patch.get("base_commit") and head != patch["base_commit"]:
            result = {"ok": False, "stage": "preflight",
                      "error": f"base_commit moved: HEAD={head} "
                               f"expected={patch['base_commit']}"}
            self._record_apply_result(patch_id, "failed", result, actor_id)
            raise EngApplyError(result["error"])

        if self._isolated_exec:
            return self._apply_isolated(
                patch, actor_id, is_admin, workspace_ids)

        result = self._git_apply(patch["repo_path"], patch["diff"], runner)
        new_state = "applied" if result.get("ok") else "failed"
        self._record_apply_result(patch_id, new_state, result, actor_id)
        if new_state == "applied":
            self._emit("v5.eng_patch.applied", patch, actor_id,
                       is_admin=is_admin,
                       payload={"repo_id": patch["repo_id"],
                        "diff_sha256": patch["diff_sha256"],
                        "exec_mode": "direct"})
        out = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        out["apply_result"] = result
        if not result.get("ok"):
            raise EngApplyError(
                f"git apply failed at {result.get('stage')}: "
                f"{result.get('error')}")
        return out

    # ------------------------------------------------- isolated execution

    def _git_apply_scrubbed(self, target: Path, diff: str
                            ) -> dict[str, Any]:
        """``git apply --check`` then ``git apply`` in ``target`` (worktree
        or repo) with the scrubbed environment (``worktrees.run_git``)."""
        def run(*args: str) -> subprocess.CompletedProcess:
            return worktrees.run_git(
                target, *args, input_text=diff,
                timeout=GIT_TIMEOUT_S, home=self._worktrees._home)
        check = run("apply", "--check")
        if check.returncode != 0:
            return {"ok": False, "stage": "check",
                    "error": (check.stderr or check.stdout or "")[-2000:]}
        proc = run("apply")
        return {"ok": proc.returncode == 0, "stage": "apply",
                "error": None if proc.returncode == 0
                else (proc.stderr or proc.stdout or "")[-2000:],
                "stdout": (proc.stdout or "")[-2000:]}

    def _apply_isolated(self, patch: dict[str, Any], actor_id: str,
                        is_admin: bool,
                        workspace_ids: Any) -> dict[str, Any]:
        """Apply inside a detached worktree at ``base_commit``; verify the
        resulting tree; record ``verified`` + tree hash. The registered
        repo's working tree is never touched — promotion is separate."""
        patch_id = patch["id"]
        repo_path = patch["repo_path"]
        base = patch.get("base_commit")
        declared = {str(f).lstrip("./") for f in
                    (patch.get("files_changed") or [])}

        # base commit must still exist as a commit object
        if base:
            resolved = worktrees.git_out(
                repo_path, "rev-parse", "--verify", f"{base}^{{commit}}",
                home=self._worktrees._home)
            if resolved != base and not (resolved or "").startswith(base):
                result = {"ok": False, "stage": "preflight",
                          "error": f"base_commit not found: {base}"}
                self._record_apply_result(patch_id, "failed", result,
                                          actor_id)
                raise EngApplyError(result["error"])

        wt = self._worktrees.add(repo_path, patch_id, base or "HEAD")
        wt_str = str(wt)
        with self._lock:
            self.conn.execute(
                """UPDATE eng_patches
                   SET exec_mode='isolated', worktree_path=?,
                       updated_at=?, version=version+1
                   WHERE id=?""",
                (wt_str, _utcnow(), patch_id))
            self.conn.commit()
        try:
            result = self._git_apply_scrubbed(wt, patch["diff"])
            if not result.get("ok"):
                self._worktrees.remove(repo_path, wt, force=True)
                self._record_apply_result(patch_id, "failed", result,
                                          actor_id)
                self._clear_worktree(patch_id)
                raise EngApplyError(
                    f"git apply failed at {result.get('stage')}: "
                    f"{result.get('error')}")

            # --- verification layer 1: changed-path audit -------------
            # NB: raw stdout — porcelain's leading status column is a
            # space that git_out's .strip() would eat on the first line.
            proc = worktrees.run_git(
                wt, "status", "--porcelain",
                home=self._worktrees._home)
            porcelain = proc.stdout if proc.returncode == 0 else ""
            changed = worktrees.porcelain_paths(porcelain)
            changed_norm = {p.lstrip("./") for p in changed}
            undeclared = sorted(changed_norm - declared)
            if undeclared:
                result = {"ok": False, "stage": "verify",
                          "error": "diff touched undeclared paths: "
                                   + ", ".join(undeclared[:20]),
                          "changed_paths": sorted(changed_norm)}
                self._worktrees.remove(repo_path, wt, force=True)
                self._record_apply_result(patch_id, "failed", result,
                                          actor_id)
                self._clear_worktree(patch_id)
                raise EngApplyError(result["error"])

            # --- verification layer 2: verified tree hash -------------
            # stage everything the apply produced, then write-tree on the
            # index — the recorded hash binds exactly the verified bytes.
            add = worktrees.run_git(
                wt, "add", "-A", home=self._worktrees._home)
            tree = None
            if add.returncode == 0:
                tree = worktrees.git_out(
                    wt, "write-tree", home=self._worktrees._home)
            base_tree = worktrees.git_out(
                repo_path, "rev-parse", f"{base}^{{tree}}"
                if base else "HEAD^{tree}",
                home=self._worktrees._home) if base else None
            if not tree:
                result = {"ok": False, "stage": "verify",
                          "error": "could not compute verified tree hash",
                          "changed_paths": sorted(changed_norm)}
                self._worktrees.remove(repo_path, wt, force=True)
                self._record_apply_result(patch_id, "failed", result,
                                          actor_id)
                self._clear_worktree(patch_id)
                raise EngApplyError(result["error"])

            result = {"ok": True, "stage": "verified",
                      "exec_mode": "isolated",
                      "worktree_path": wt_str,
                      "verified_tree": tree,
                      "base_tree": base_tree,
                      "changed_paths": sorted(changed_norm),
                      "note": "applied in isolated worktree; repo untouched "
                              "— promotion requires eng.patch.promote"}
            self._record_apply_result(patch_id, "verified", result,
                                      actor_id)
            with self._lock:
                self.conn.execute(
                    "UPDATE eng_patches SET verified_tree=? WHERE id=?",
                    (tree, patch_id))
                self.conn.commit()
            out = self.get_patch(patch_id, actor_id, is_admin,
                                 workspace_ids)
            out["apply_result"] = result
            return out
        except EngApplyError:
            raise
        except Exception as exc:  # noqa: BLE001 - never leak half state
            log.exception("isolated apply failed for %s", patch_id)
            try:
                self._worktrees.remove(repo_path, wt, force=True)
            except Exception:  # noqa: BLE001
                pass
            self._clear_worktree(patch_id)
            result = {"ok": False, "stage": "exec",
                      "error": f"isolated apply error: {exc}"[:2000]}
            self._record_apply_result(patch_id, "failed", result,
                                      actor_id)
            raise EngApplyError(result["error"]) from None

    def _clear_worktree(self, patch_id: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE eng_patches SET worktree_path=NULL WHERE id=?",
                (patch_id,))
            self.conn.commit()

    # ------------------------------------------------------------- promote

    def promote_payload(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Canonical payload for ``eng.patch.promote`` — binds the exact
        verified tree hash, not just the original diff."""
        return {
            "patch_id": patch["id"],
            "repo_id": patch["repo_id"],
            "repo_path": patch["repo_path"],
            "base_commit": patch.get("base_commit"),
            "diff_sha256": patch["diff_sha256"],
            "verified_tree": patch.get("verified_tree"),
            "files_changed": sorted(patch.get("files_changed") or []),
        }

    def request_promote(self, patch_id: str, actor_id: str, *,
                        approvals: Any, v4_principal: Any,
                        is_admin: bool = False,
                        workspace_ids: Any = None,
                        expires_at: str | None = None) -> dict[str, Any]:
        """Open a v4 approval for ``eng.patch.promote`` on the VERIFIED
        result of an isolated apply. Only reachable from
        ``apply_state='verified'``."""
        patch = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        self._require_apply_actor(patch, actor_id, is_admin)
        if patch["state"] != "approved":
            raise EngStateError(
                f"patch must be 'approved' to promote (is {patch['state']!r})")
        if patch["apply_state"] != "verified" \
                or not patch.get("verified_tree"):
            raise EngStateError(
                "patch has no verified isolated result to promote "
                f"(apply_state={patch['apply_state']!r})")
        if patch["apply_state"] == "promote_pending" \
                and patch.get("promote_approval_id"):
            raise EngStateError("a promote approval is already pending")
        payload = self.promote_payload(patch)
        appr = approvals.create(
            v4_principal,
            action_type=PROMOTE_ACTION_TYPE,
            action_payload=payload,
            purpose=patch.get("rationale") or "Promote verified eng patch",
            consequence="Re-applies the stored diff to the registered "
                        "repo working tree after re-checking the "
                        "base-commit guard. The approved bytes are the "
                        "verified isolated tree (hash-bound).",
            data_scope={"repo_path": patch["repo_path"],
                        "repo_id": patch["repo_id"],
                        "verified_tree": patch.get("verified_tree")},
            permissions=["fs:repo-write", "proc:git-apply"],
            reversible=True,
            evidence={"patch_id": patch_id,
                      "diff_sha256": patch["diff_sha256"],
                      "base_commit": patch.get("base_commit"),
                      "verified_tree": patch.get("verified_tree"),
                      "apply_approval_id": patch.get("apply_approval_id")},
            expires_at=expires_at,
        )
        with self._lock:
            self.conn.execute(
                """UPDATE eng_patches
                   SET promote_approval_id=?, promote_payload_json=?,
                       apply_state='promote_pending', updated_at=?,
                       version=version+1
                   WHERE id=?""",
                (appr["id"], _dumps(payload), _utcnow(), patch_id))
            self.conn.commit()
        out = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        out["approval"] = appr
        return out

    def promote(self, patch_id: str, actor_id: str, *,
                approvals: Any, v4_principal: Any,
                is_admin: bool = False,
                workspace_ids: Any = None,
                runner: Callable | None = None) -> dict[str, Any]:
        """Promote a verified isolated patch into the real repo.

        Requires a valid ``eng.patch.promote`` approval bound to
        ``{patch_id, verified_tree, ...}``, re-checks the base-commit
        guard and the diff integrity hash, then ``git apply`` in the
        registered repo. On success the scratch worktree is removed.
        """
        patch = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        self._require_apply_actor(patch, actor_id, is_admin)
        if patch["state"] != "approved":
            raise EngStateError(
                f"patch must be 'approved' to promote (is {patch['state']!r})")
        if patch["apply_state"] == "applied":
            raise EngStateError("patch already applied")
        if patch["apply_state"] != "promote_pending" \
                or not patch.get("promote_approval_id"):
            raise EngApplyError(
                "no pending promote approval — call request_promote")
        payload = patch.get("promote_payload") \
            or self.promote_payload(patch)
        try:
            approvals.validate_for_execution(
                v4_principal,
                action_type=PROMOTE_ACTION_TYPE,
                action_payload=payload,
            )
        except Exception as exc:
            raise EngApplyError(f"promote approval check failed: {exc}") \
                from None
        if diff_sha256(patch["diff"]) != patch["diff_sha256"]:
            result = {"ok": False, "stage": "integrity",
                      "error": "stored diff does not match diff_sha256"}
            self._record_apply_result(patch_id, "failed", result, actor_id)
            raise EngApplyError(result["error"])
        head = repo_intel._git(Path(patch["repo_path"]), "rev-parse", "HEAD")
        if patch.get("base_commit") and head != patch["base_commit"]:
            result = {"ok": False, "stage": "preflight",
                      "error": f"base_commit moved: HEAD={head} "
                               f"expected={patch['base_commit']}"}
            self._record_apply_result(patch_id, "failed", result, actor_id)
            raise EngApplyError(result["error"])

        if runner is not None:
            result = self._git_apply(patch["repo_path"], patch["diff"],
                                     runner)
        elif self._worktrees is not None:
            # isolated mode: promote with the same scrubbed-env git
            result = self._git_apply_scrubbed(
                Path(patch["repo_path"]), patch["diff"])
        else:
            result = self._git_apply(patch["repo_path"], patch["diff"])
        result["promoted_from_verified_tree"] = patch.get("verified_tree")
        new_state = "applied" if result.get("ok") else "failed"
        self._record_apply_result(patch_id, new_state, result, actor_id)
        if new_state == "applied":
            self._emit("v5.eng_patch.promoted", patch, actor_id,
                       is_admin=is_admin,
                       payload={"repo_id": patch["repo_id"],
                        "diff_sha256": patch["diff_sha256"],
                        "verified_tree": patch.get("verified_tree"),
                        "exec_mode": "isolated"})
        if result.get("ok") and self._worktrees is not None:
            # promotion consumed the verified tree — release the worktree
            wt = patch.get("worktree_path")
            try:
                self._worktrees.remove(patch["repo_path"], wt or patch_id, force=True)
            except Exception:  # noqa: BLE001 - reaper will retry
                log.warning("worktree cleanup failed for %s", patch_id,
                            exc_info=True)
            self._clear_worktree(patch_id)
        out = self.get_patch(patch_id, actor_id, is_admin, workspace_ids)
        out["apply_result"] = result
        if not result.get("ok"):
            raise EngApplyError(
                f"git apply failed at {result.get('stage')}: "
                f"{result.get('error')}")
        return out

    # ------------------------------------------------------------- reaper

    def reap_worktrees(self, *, ttl_s: float | None = None,
                       now: float | None = None) -> dict[str, Any]:
        """Reclaim scratch worktrees: TTL-expired terminal patches plus
        orphan sweep per registered repo.

        A worktree is live while its patch is in ``verified`` or
        ``promote_pending`` (or non-terminal ``failed`` inside the TTL
        debugging window). Returns ``{removed, kept, errors}``.
        """
        if self._worktrees is None:
            return {"removed": [], "kept": [], "errors": []}
        ttl = self._worktree_ttl_s if ttl_s is None else float(ttl_s)
        now = time.time() if now is None else now
        removed: list[str] = []
        kept: list[str] = []
        errors: list[str] = []
        live_by_repo: dict[str, set[str]] = {}
        rows = self.conn.execute(
            "SELECT id, repo_id, repo_path, apply_state, worktree_path,"
            " updated_at FROM eng_patches WHERE worktree_path IS NOT NULL"
        ).fetchall()
        for row in rows:
            wt = row["worktree_path"]
            state = row["apply_state"]
            age = self._row_age_s(row["updated_at"], now)
            live_states = ("verified", "promote_pending")
            if state in live_states or (state == "failed" and age < ttl) \
                    or (state not in ("applied", "verified",
                                      "promote_pending", "failed")
                        and age < ttl):
                kept.append(wt)
                live_by_repo.setdefault(row["repo_id"], set()).add(
                    str(Path(wt).resolve()))
                continue
            try:
                if self._worktrees.remove(row["repo_path"], wt, force=True):
                    removed.append(wt)
                self._clear_worktree(row["id"])
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{row['id']}: {exc}")
        # orphan sweep: worktrees under iso_root with no live patch row
        for repo in self.conn.execute(
                "SELECT id, path FROM eng_repos").fetchall():
            live = live_by_repo.get(repo["id"], set())
            # also keep worktrees referenced by ANY patch row (even ones
            # whose worktree_path was cleared but dir still exists is
            # impossible — cleared means removed)
            try:
                for orphan in self._worktrees.reap_orphans(
                        repo["path"], live, force=True):
                    removed.append(orphan)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"repo {repo['id']}: {exc}")
        return {"removed": removed, "kept": kept, "errors": errors}

    @staticmethod
    def _row_age_s(updated_at: str | None, now: float) -> float:
        if not updated_at:
            return float("inf")
        try:
            from datetime import datetime
            ts = datetime.strptime(updated_at, "%Y-%m-%dT%H:%M:%SZ") \
                .replace(tzinfo=UTC).timestamp()
            return max(0.0, now - ts)
        except (ValueError, TypeError):
            return float("inf")

    # ------------------------------------------------------------- events
    def _emit(self, event_type: str, patch: dict[str, Any] | None,
              actor_id: str, is_admin: bool = False,
              payload: dict[str, Any] | None = None) -> None:
        """Best-effort ``v5.*`` domain event on ``self.conn`` — callers
        commit right after (every emit site sits next to a commit).
        ``v4_domain_events`` is created on first emit inside
        ``v5_eng.sqlite3``; ``/api/v5/activity`` picks the file up via its
        ``v5_*.sqlite3`` glob. Never raises."""
        patch = patch or {}
        ws = patch.get("workspace_id")
        v5_events.emit_event(
            self.conn,
            event_type=event_type,
            object_type="v5_eng_patch",
            object_id=patch.get("id") or patch.get("patch_id"),
            actor=v5_events.user_actor(actor_id, is_admin=is_admin),
            payload=payload or {},
            scope={"workspace_id": ws} if ws else None,
            correlation_id=patch.get("id") or patch.get("patch_id"),
        )
        try:
            self.conn.commit()
        except Exception:  # noqa: BLE001 - commit failure must not break flow
            pass

    def _record_apply_result(self, patch_id: str, apply_state: str,
                             result: dict[str, Any], actor_id: str) -> None:
        now = _utcnow()
        with self._lock:
            self.conn.execute(
                """UPDATE eng_patches
                   SET apply_state=?, apply_result_json=?,
                       applied_by=CASE WHEN ?='applied' THEN ? ELSE applied_by END,
                       applied_at=CASE WHEN ?='applied' THEN ? ELSE applied_at END,
                       updated_at=?, version=version+1
                   WHERE id=?""",
                (apply_state, _dumps(result), apply_state, actor_id,
                 apply_state, now, now, patch_id))  # 8 bindings
            self.conn.commit()

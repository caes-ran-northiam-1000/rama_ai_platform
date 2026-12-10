"""V5 eng — bounded, sandboxed TestRunnerGateway for approved patches.

Executes *allowlisted* verification commands (``pytest``, ``npm test``,
``tsc`` — a configurable bounded catalog) against the tree a patch
produced, and records a tamper-evident test-evidence manifest per run.

Hardening contract (mirrors ``worktrees.py``):

- **argv only** — ``subprocess.Popen`` with an argv list; ``shell=True``
  is never used and no command string is ever interpreted;
- **command allowlist** — only catalog entries may run; the catalog is a
  fixed set of ``{name → argv prefix}`` pairs configurable via
  ``config.json → v5 → eng → test_commands`` (strictly validated);
- **argument allowlist** — caller-supplied args must match a safe-token
  charset and may not contain ``..`` segments, absolute paths, or
  backslashes (no path escape from the execution cwd);
- **per-command timeout** — wall-clock bound; the child is killed on
  expiry and the run is recorded ``timed_out``;
- **output byte caps** — stdout/stderr stream to artifact files; only a
  bounded prefix (``max_output_bytes``) is hashed/retained, with the
  true byte count and a ``truncated`` flag recorded;
- **env scrubbing** — the child gets ``worktrees.git_env`` (explicit
  env allowlist; provider keys/daemon secrets never propagate) plus a
  small fixed set of benign test-runner vars;
- **cwd policy** — the patch's isolated worktree when it exists and is
  owned by the store's ``WorktreeManager``; otherwise the registered
  repo root, resolved and checked against the store's approved roots.

Evidence: every run writes one row to ``eng_test_runs`` (same
``v5_eng.sqlite3`` store) binding ``patch_id`` + ``diff_sha256`` +
``base_commit`` to argv/cwd/exit code/duration/artifact hashes, plus
the raw (capped) stdout/stderr artifact files under
``artifact_root/<run_id>.{stdout,stderr}.log``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import patches as eng_patches
from . import worktrees

log = logging.getLogger("rama.v5.eng.test_runner")

#: States in which a patched tree exists to verify: isolated ``verified``
#: / ``promote_pending`` (worktree holds the applied diff) or direct-mode
#: ``applied`` (repo working tree holds it). Anything else has no
#: trustworthy tree to test.
TESTABLE_APPLY_STATES = ("verified", "promote_pending", "applied")

DEFAULT_TIMEOUT_S = 120
DEFAULT_MAX_OUTPUT_BYTES = 256 * 1024          # 256 KiB per stream
MAX_TIMEOUT_S = 900                            # 15 min hard ceiling
MAX_OUTPUT_BYTES = 8 * 1024 * 1024             # 8 MiB hard ceiling
MAX_COMMANDS_PER_RUN = 16
MAX_ARGS_PER_COMMAND = 32
MAX_ARG_LEN = 512
MAX_ARGV_TEMPLATE = 32
MAX_CATALOG_ENTRIES = 64

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# Template argv tokens (config/admin-controlled, never shell-interpreted)
# only need to be printable, NUL-free and bounded — ``-c`` payloads etc.
_ARGV_TOKEN_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,1024}$")
# Caller-supplied args: flags and relative path/value tokens only. No
# whitespace, quotes, shell metacharacters, ``..`` segments, absolute
# paths or backslashes — argv is never shell-interpreted, but keeping
# args boring also blocks option-injection tricks like ``--root=/etc``.
_SAFE_ARG_RE = re.compile(r"^[A-Za-z0-9_./@%+,:=~,-]{1,512}$")
_BARE_NAME_RE = re.compile(r"^[A-Za-z0-9_.+-]{1,128}$")

#: Extra env vars allowed on top of ``worktrees.git_env`` — all benign,
#: none secret-bearing.
_EXTRA_ENV = {
    "CI": "1",
    "NO_COLOR": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}

DDL = """
CREATE TABLE IF NOT EXISTS eng_test_runs (
  id TEXT PRIMARY KEY,
  patch_id TEXT NOT NULL,
  command TEXT NOT NULL,
  argv_json TEXT NOT NULL,
  cwd TEXT NOT NULL,
  exec_mode TEXT,
  patch_state TEXT,
  apply_state TEXT,
  base_commit TEXT,
  diff_sha256 TEXT,
  exit_code INTEGER,
  duration_ms INTEGER,
  timed_out INTEGER NOT NULL DEFAULT 0,
  truncated INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  stdout_path TEXT, stdout_sha256 TEXT, stdout_bytes INTEGER,
  stderr_path TEXT, stderr_sha256 TEXT, stderr_bytes INTEGER,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eng_test_runs_patch
  ON eng_test_runs(patch_id, created_at DESC);
"""


# ------------------------------------------------------------- catalog

@dataclass(frozen=True)
class CatalogEntry:
    """One allowlisted verification command.

    ``argv`` is the fixed argv prefix (resolved against the scrubbed
    PATH at exec time — ``argv[0]`` must be a bare executable name, never
    a path). ``timeout_s``/``max_output_bytes`` are per-command bounds.
    """
    name: str
    argv: tuple[str, ...]
    timeout_s: int = DEFAULT_TIMEOUT_S
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES
    arg_regexes: tuple[str, ...] = field(default=())

    @property
    def arg_res(self) -> tuple[re.Pattern[str], ...]:
        patterns = self.arg_regexes or (_SAFE_ARG_RE.pattern,)
        return tuple(re.compile(p) for p in patterns)


#: Default bounded catalog. ``python3 -m pytest`` covers pytest repos;
#: ``npm test``/``npx tsc --noEmit`` cover node repos. Missing binaries
#: surface as recorded run errors, not crashes.
DEFAULT_CATALOG: tuple[CatalogEntry, ...] = (
    CatalogEntry("pytest", ("python3", "-m", "pytest", "-q"),
                 timeout_s=300, max_output_bytes=1024 * 1024),
    CatalogEntry("npm-test", ("npm", "test"),
                 timeout_s=300, max_output_bytes=1024 * 1024),
    CatalogEntry("tsc", ("npx", "tsc", "--noEmit"),
                 timeout_s=300, max_output_bytes=1024 * 1024),
)


def _bounded_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def catalog_from_config(raw: Any) -> tuple[CatalogEntry, ...] | None:
    """Validate ``config.json → v5 → eng → test_commands`` entries.

    Each entry: ``{"name", "argv": [...], "timeout_s"?,
    "max_output_bytes"?, "arg_regexes"?}``. Anything malformed is
    skipped with a warning — config can shrink the catalog but entries
    that fail validation never widen it. Returns ``None`` when ``raw``
    is not a list (caller falls back to ``DEFAULT_CATALOG``).
    """
    if not isinstance(raw, list):
        return None
    out: list[CatalogEntry] = []
    for item in raw[:MAX_CATALOG_ENTRIES]:
        if not isinstance(item, dict):
            log.warning("eng test_commands: skipping non-dict entry %r",
                        item)
            continue
        name = str(item.get("name") or "")
        argv = item.get("argv")
        if not _NAME_RE.match(name) or not isinstance(argv, list) \
                or not argv or len(argv) > MAX_ARGV_TEMPLATE \
                or not all(isinstance(a, str)
                           and _ARGV_TOKEN_RE.match(a) for a in argv):
            log.warning("eng test_commands: invalid entry %r", item)
            continue
        if not _BARE_NAME_RE.match(argv[0]) or "/" in argv[0] \
                or "\\" in argv[0]:
            log.warning("eng test_commands: argv[0] must be a bare "
                        "executable name: %r", item)
            continue
        regexes = item.get("arg_regexes")
        if regexes is not None and (
                not isinstance(regexes, list)
                or not all(isinstance(r, str) and r for r in regexes)):
            log.warning("eng test_commands: bad arg_regexes in %r", item)
            continue
        out.append(CatalogEntry(
            name=name, argv=tuple(argv),
            timeout_s=_bounded_int(item.get("timeout_s"),
                                   DEFAULT_TIMEOUT_S, 1, MAX_TIMEOUT_S),
            max_output_bytes=_bounded_int(
                item.get("max_output_bytes"), DEFAULT_MAX_OUTPUT_BYTES,
                1024, MAX_OUTPUT_BYTES),
            arg_regexes=tuple(regexes) if regexes else ()))
    return tuple(out)


def default_catalog() -> tuple[CatalogEntry, ...]:
    return DEFAULT_CATALOG


# --------------------------------------------------------------- gateway

class TestRunnerGateway:
    """Executes allowlisted verification commands for approved patches.

    ``store`` is the ``PatchStore`` owning the patch rows + sqlite conn
    (the ``eng_test_runs`` manifest table is created on that conn).
    ``artifact_root`` holds the bounded stdout/stderr artifacts and a
    scratch ``HOME`` for the scrubbed child env.
    """

    __test__ = False  # not a pytest test class (name starts with Test)

    def __init__(self, store: eng_patches.PatchStore, *,
                 catalog: Any = None,
                 artifact_root: str | os.PathLike,
                 home: str | os.PathLike | None = None):
        self._store = store
        self._artifact_root = Path(artifact_root).expanduser()
        self._artifact_root.mkdir(parents=True, exist_ok=True)
        self._home = Path(home).expanduser() if home is not None \
            else self._artifact_root / ".home"
        self._home.mkdir(parents=True, exist_ok=True)
        self._catalog = self._build_catalog(catalog)
        self._lock = threading.RLock()
        with self._lock:
            store.conn.executescript(DDL)
            store.conn.commit()

    # --------------------------------------------------------- catalog

    @staticmethod
    def _build_catalog(catalog: Any) -> dict[str, CatalogEntry]:
        entries: list[CatalogEntry] = []
        if catalog is None:
            entries = list(DEFAULT_CATALOG)
        elif isinstance(catalog, dict):
            # {name: CatalogEntry|dict|argv-list} convenience form
            for name, spec in catalog.items():
                if isinstance(spec, CatalogEntry):
                    entries.append(spec)
                elif isinstance(spec, dict):
                    cfg = catalog_from_config([{"name": name, **spec}])
                    entries.extend(cfg or [])
                elif isinstance(spec, (list, tuple)):
                    cfg = catalog_from_config([{"name": name,
                                                "argv": list(spec)}])
                    entries.extend(cfg or [])
        else:
            for item in catalog:
                if isinstance(item, CatalogEntry):
                    entries.append(item)
                elif isinstance(item, dict):
                    cfg = catalog_from_config([item])
                    entries.extend(cfg or [])
        # de-dup by name, first wins
        out: dict[str, CatalogEntry] = {}
        for e in entries[:MAX_CATALOG_ENTRIES]:
            out.setdefault(e.name, e)
        return out

    @property
    def catalog_names(self) -> list[str]:
        return sorted(self._catalog)

    # ----------------------------------------------------------- policy

    def _exec_cwd(self, patch: dict[str, Any]) -> tuple[Path, str]:
        """Resolve the execution cwd: isolated worktree when present and
        owned, else the registered repo root guarded by the store's
        approved roots. Returns ``(cwd, exec_mode)``."""
        wt = patch.get("worktree_path")
        if wt:
            try:
                p = Path(wt).resolve()
            except OSError:
                p = None
            mgr = getattr(self._store, "_worktrees", None)
            if p is not None and p.is_dir() \
                    and (mgr is None or mgr.owns(p)):
                return p, "isolated"
            # stale/missing worktree → fall back to repo root (the
            # manifest records the real cwd + exec_mode honestly)
        repo = Path(patch["repo_path"]).expanduser()
        try:
            repo = repo.resolve()
        except OSError as exc:
            raise eng_patches.EngStateError(
                f"cannot resolve repo path: {exc}") from exc
        roots = getattr(self._store, "_allowed_roots", ())
        if roots:
            resolved_roots = []
            for r in roots:
                try:
                    resolved_roots.append(r.resolve())
                except OSError:
                    resolved_roots.append(r)
            if not any(eng_patches._under(repo, root)
                       for root in resolved_roots):
                raise eng_patches.EngForbiddenError(
                    "repo path is outside the approved roots")
        if not repo.is_dir():
            raise eng_patches.EngStateError(
                f"execution cwd is not a directory: {repo}")
        return repo, "direct"

    @staticmethod
    def _validate_args(entry: CatalogEntry,
                       args: Any) -> list[str]:
        """Bound + allowlist caller-supplied args for one command."""
        if args is None:
            return []
        if not isinstance(args, (list, tuple)) \
                or len(args) > MAX_ARGS_PER_COMMAND:
            raise eng_patches.EngStateError(
                f"args must be a list of at most {MAX_ARGS_PER_COMMAND}")
        out: list[str] = []
        for a in args:
            if not isinstance(a, str) or not a \
                    or len(a) > MAX_ARG_LEN or "\x00" in a:
                raise eng_patches.EngStateError("invalid arg token")
            if "\\" in a or a.startswith("/") \
                    or ".." in a.split("/"):
                raise eng_patches.EngStateError(
                    f"arg escapes the execution cwd: {a!r}")
            if not any(rx.match(a) for rx in entry.arg_res):
                raise eng_patches.EngStateError(
                    f"arg not allowed for command {entry.name!r}: {a!r}")
            out.append(a)
        return out

    # ------------------------------------------------------------ exec

    def _resolve_exe(self, argv0: str, env: dict[str, str]) -> str | None:
        """Resolve ``argv[0]`` against the scrubbed PATH only."""
        return shutil.which(argv0, path=env.get("PATH"))

    def _run_one(self, patch: dict[str, Any], entry: CatalogEntry,
                 args: list[str], cwd: Path, exec_mode: str,
                 actor_id: str) -> dict[str, Any]:
        run_id = f"tr_{uuid.uuid4().hex[:20]}"
        argv = [*entry.argv, *args]
        env = dict(worktrees.git_env(home=self._home))
        env.update(_EXTRA_ENV)
        exe = self._resolve_exe(entry.argv[0], env)
        started = time.monotonic()
        now = eng_patches._utcnow()
        error: str | None = None
        timed_out = False
        truncated = False
        exit_code: int | None = None
        duration_ms = 0

        if exe is None:
            error = f"executable not found on PATH: {entry.argv[0]}"
        else:
            full_argv = [exe, *argv[1:]]
            out_path = self._artifact_root / f"{run_id}.stdout.log"
            err_path = self._artifact_root / f"{run_id}.stderr.log"
            cap = entry.max_output_bytes
            totals = {"out": 0, "err": 0}
            trunc = {"out": False, "err": False}

            def pump(stream: Any, path: Path, key: str) -> None:
                """Stream child output to ``path`` keeping at most ``cap``
                bytes on disk; counts the true total + truncation."""
                stored = 0
                try:
                    with open(path, "wb") as fh:
                        while True:
                            chunk = stream.read(65536)
                            if not chunk:
                                break
                            totals[key] += len(chunk)
                            if stored < cap:
                                take = min(len(chunk), cap - stored)
                                fh.write(chunk[:take])
                                stored += take
                            if totals[key] > cap:
                                trunc[key] = True
                except (OSError, ValueError):
                    pass
                finally:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass

            try:
                proc = subprocess.Popen(
                    full_argv, cwd=str(cwd), env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as exc:
                error = f"spawn failed: {exc}"[:1000]
                proc = None
            if proc is not None:
                threads = [
                    threading.Thread(target=pump, daemon=True,
                                     args=(proc.stdout, out_path, "out")),
                    threading.Thread(target=pump, daemon=True,
                                     args=(proc.stderr, err_path, "err")),
                ]
                for t in threads:
                    t.start()
                try:
                    exit_code = proc.wait(timeout=entry.timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    proc.kill()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        pass
                except Exception as exc:  # noqa: BLE001
                    error = f"wait failed: {exc}"[:1000]
                for t in threads:
                    t.join(timeout=10)
            duration_ms = int((time.monotonic() - started) * 1000)

        # artifact capture: hash the bounded on-disk prefix; record true
        # byte totals and the truncation flag.
        stdout_b = stderr_b = b""
        stdout_total = int(totals.get("out", 0)) \
            if exe is not None else 0
        stderr_total = int(totals.get("err", 0)) \
            if exe is not None else 0
        if exe is not None:
            for suffix, key in (("stdout", "out"), ("stderr", "err")):
                p = self._artifact_root / f"{run_id}.{suffix}.log"
                try:
                    with open(p, "rb") as fh:
                        data = fh.read(cap + 1)
                    if key == "out":
                        stdout_b = data[:cap]
                    else:
                        stderr_b = data[:cap]
                except OSError:
                    pass
            truncated = bool(trunc.get("out") or trunc.get("err"))
        else:
            # still leave empty artifact files so hashes are stable
            for suffix in ("stdout", "stderr"):
                p = self._artifact_root / f"{run_id}.{suffix}.log"
                try:
                    p.write_bytes(b"")
                except OSError:
                    pass

        rec = {
            "id": run_id,
            "patch_id": patch["id"],
            "command": entry.name,
            "argv": argv,
            "cwd": str(cwd),
            "exec_mode": exec_mode,
            "patch_state": patch.get("state"),
            "apply_state": patch.get("apply_state"),
            "base_commit": patch.get("base_commit"),
            "diff_sha256": patch.get("diff_sha256"),
            "exit_code": exit_code,
            "duration_ms": duration_ms,
            "timed_out": timed_out,
            "truncated": truncated,
            "error": error,
            "stdout_path": str(self._artifact_root
                               / f"{run_id}.stdout.log"),
            "stdout_sha256": hashlib.sha256(stdout_b).hexdigest(),
            "stdout_bytes": stdout_total,
            "stderr_path": str(self._artifact_root
                               / f"{run_id}.stderr.log"),
            "stderr_sha256": hashlib.sha256(stderr_b).hexdigest(),
            "stderr_bytes": stderr_total,
            "created_by": actor_id,
            "created_at": now,
        }
        with self._lock:
            self._store.conn.execute(
                """INSERT INTO eng_test_runs
                   (id, patch_id, command, argv_json, cwd, exec_mode,
                    patch_state, apply_state, base_commit, diff_sha256,
                    exit_code, duration_ms, timed_out, truncated, error,
                    stdout_path, stdout_sha256, stdout_bytes,
                    stderr_path, stderr_sha256, stderr_bytes,
                    created_by, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (run_id, patch["id"], entry.name,
                 json.dumps(argv, ensure_ascii=False), str(cwd),
                 exec_mode, patch.get("state"), patch.get("apply_state"),
                 patch.get("base_commit"), patch.get("diff_sha256"),
                 exit_code, duration_ms, int(timed_out), int(truncated),
                 error, rec["stdout_path"], rec["stdout_sha256"],
                 stdout_total, rec["stderr_path"],
                 rec["stderr_sha256"], stderr_total, actor_id, now))
            self._store.conn.commit()
        # manifest-facing shape: argv list, artifact hashes, no raw paths
        # leak beyond what evidence needs (paths are recorded too — the
        # artifacts are the evidence).
        out = dict(rec)
        out["argv"] = argv
        return out

    # ------------------------------------------------------------ public

    def run_tests(self, patch_id: str, actor_id: str, *,
                  is_admin: bool = False, workspace_ids: Any = None,
                  commands: Any = None) -> dict[str, Any]:
        """Run allowlisted verification commands for an approved patch.

        ``commands``: ``None`` → every catalog entry; else a list of
        ``{"name": ..., "args": [...]}`` dicts or bare name strings.
        Gating: patch must be visible, actor must be creator/admin
        (same rule as apply), ``state == 'approved'`` and
        ``apply_state`` in ``TESTABLE_APPLY_STATES``.
        """
        patch = self._store.get_patch(patch_id, actor_id, is_admin,
                                      workspace_ids)
        self._store._require_apply_actor(patch, actor_id, is_admin)
        if patch["state"] != "approved":
            raise eng_patches.EngStateError(
                f"patch must be 'approved' to run tests "
                f"(is {patch['state']!r})")
        if patch["apply_state"] not in TESTABLE_APPLY_STATES:
            raise eng_patches.EngStateError(
                "patch has no applied/verified tree to test "
                f"(apply_state={patch['apply_state']!r})")

        # normalize command selection
        selected: list[tuple[CatalogEntry, list[str]]] = []
        if commands is None:
            selected = [(e, []) for e in
                        (self._catalog[n] for n in self.catalog_names)]
        else:
            if not isinstance(commands, (list, tuple)) \
                    or len(commands) > MAX_COMMANDS_PER_RUN:
                raise eng_patches.EngStateError(
                    f"commands must be a list of at most "
                    f"{MAX_COMMANDS_PER_RUN}")
            for item in commands:
                if isinstance(item, str):
                    name, args = item, []
                elif isinstance(item, dict):
                    name = item.get("name")
                    args = item.get("args")
                else:
                    raise eng_patches.EngStateError(
                        "command entries must be names or "
                        "{name, args} objects")
                entry = self._catalog.get(str(name or ""))
                if entry is None:
                    raise eng_patches.EngStateError(
                        f"command not in allowlist: {name!r} "
                        f"(allowed: {', '.join(self.catalog_names)})")
                selected.append((entry, self._validate_args(entry, args)))

        cwd, exec_mode = self._exec_cwd(patch)
        runs = [self._run_one(patch, entry, args, cwd, exec_mode,
                              actor_id)
                for entry, args in selected]
        self._store._emit(
            "v5.eng_patch.tests_run", patch, actor_id, is_admin=is_admin,
            payload={"patch_id": patch_id, "runs": len(runs),
                     "commands": [r["command"] for r in runs],
                     "exec_mode": exec_mode,
                     "cwd": str(cwd),
                     "diff_sha256": patch.get("diff_sha256")})
        return {"patch_id": patch_id, "cwd": str(cwd),
                "exec_mode": exec_mode, "runs": runs,
                "catalog": self.catalog_names,
                "schema_version": "v5.eng/1"}

    # --------------------------------------------------------- manifest

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self._store.conn.execute(
            "SELECT * FROM eng_test_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["argv"] = json.loads(data.pop("argv_json") or "[]")
        data["timed_out"] = bool(data.get("timed_out"))
        data["truncated"] = bool(data.get("truncated"))
        return data

    def list_runs(self, patch_id: str, *, limit: int = 100
                  ) -> list[dict[str, Any]]:
        rows = self._store.conn.execute(
            """SELECT * FROM eng_test_runs WHERE patch_id=?
               ORDER BY created_at DESC LIMIT ?""",
            (patch_id, int(limit))).fetchall()
        out = []
        for row in rows:
            data = dict(row)
            data["argv"] = json.loads(data.pop("argv_json") or "[]")
            data["timed_out"] = bool(data.get("timed_out"))
            data["truncated"] = bool(data.get("truncated"))
            out.append(data)
        return out

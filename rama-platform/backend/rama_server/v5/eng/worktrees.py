"""V5 eng — isolated-execution worktree manager + scrubbed-env git.

WP-22 isolation: approved patch proposals are applied inside a detached
``git worktree`` under ``<data_root>/v5_eng_isolation/<patch_id>/`` —
never in the registered repo's working tree. Promotion back to the real
repo is a separate, second-approval step owned by ``PatchStore``.

Hardening contract for EVERY git invocation here (and mirrored by
``repo_intel`` read-only calls):

- scrubbed environment — explicit allowlist only; provider keys and any
  daemon-held secrets never reach the child process;
- ``GIT_CONFIG_NOSYSTEM=1`` + ``GIT_CONFIG_GLOBAL=/dev/null`` +
  ``GIT_CONFIG_SYSTEM=/dev/null`` so user/system git config (and any
  ``include.path`` chains) cannot inject config;
- ``core.hooksPath=/dev/null`` via ``-c`` so a hostile repo's
  ``.git/config`` cannot arm hooks/filters/fsmonitor for our commands;
- ``GIT_TERMINAL_PROMPT=0`` + ``GIT_ASKPASS=/bin/false`` — git must
  never block on a credential prompt;
- bounded wall-clock timeout on every call.

Local-only: no fetch/push/network operation is ever issued by this
module (external publishing stays a separate approval-gated action).
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
import subprocess
import tempfile
import threading
from pathlib import Path

log = logging.getLogger("rama.v5.eng.worktrees")

GIT = shutil.which("git") or "git"
GIT_TIMEOUT_S = 60

#: Env vars allowed to reach the git child. Everything else — including
#: provider keys, tokens, and daemon secrets — is dropped.
_ENV_ALLOWLIST = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC")


def git_env(home: str | os.PathLike | None = None) -> dict[str, str]:
    """Build the scrubbed environment for git subprocesses.

    ``home`` (when given) is a caller-controlled scratch dir used as
    ``HOME`` so git cannot read or write a real user ``~/.gitconfig``.
    """
    env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
    env.setdefault("PATH", os.defpath)
    env["HOME"] = str(home) if home else os.devnull
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LITERAL_PATHSPECS": "1",
        "GIT_GLOB_PATHSPECS": "0",
        "GIT_NOGLOB_PATHSPECS": "1",
        "LC_ALL": "C",
    })
    if os.name == "nt":
        env["GIT_SSH_COMMAND"] = "ssh -oBatchMode=yes -oStrictHostKeyChecking=yes -oConnectTimeout=3"
    else:
        env["GIT_ASKPASS"] = "/bin/false"
        env["GIT_SSH_COMMAND"] = "/bin/false"
    return env


def run_git(repo: str | os.PathLike, *args: str,
            input_text: str | None = None,
            timeout: int = GIT_TIMEOUT_S,
            home: str | os.PathLike | None = None,
            check: bool = False) -> subprocess.CompletedProcess:
    """Run ``git -C <repo> <args>`` with the scrubbed environment.

    ``core.hooksPath=/dev/null`` is forced for every invocation so repo
    config cannot arm hooks. Raises ``EngGitError``-agnostic
    ``subprocess.SubprocessError``/``OSError`` on spawn failure — callers
    inspect ``returncode``.
    """
    cmd = [GIT, "-c", f"core.hooksPath={os.devnull}",
           "-C", str(repo), *args]
    return subprocess.run(
        cmd, input=input_text, capture_output=True, text=True,
        timeout=timeout, check=check, env=git_env(home))


def git_out(repo: str | os.PathLike, *args: str,
            timeout: int = GIT_TIMEOUT_S,
            home: str | os.PathLike | None = None) -> str | None:
    """Read-only git call returning stripped stdout, ``None`` on failure."""
    try:
        proc = run_git(repo, *args, timeout=timeout, home=home)
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("git %s failed on %s: %s", args, repo, exc)
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


class WorktreeError(Exception):
    """Worktree lifecycle failure (add/remove/prune)."""


class WorktreeManager:
    """Manages detached scratch worktrees under one isolation root.

    ``iso_root`` lives under ``data_root`` — outside any registered repo —
    so repo content can never influence where worktrees are created.
    """

    def __init__(self, iso_root: str | os.PathLike):
        self.iso_root = Path(iso_root).expanduser().resolve()
        self.iso_root.mkdir(parents=True, exist_ok=True)
        # scratch HOME for git children spawned against this manager
        self._home = self.iso_root / ".git-home"
        self._home.mkdir(exist_ok=True)
        self._file_write_lock = threading.RLock()

    # ------------------------------------------------------------ paths

    def path_for(self, patch_id: str) -> Path:
        """Canonical worktree path for ``patch_id`` — asserted under root."""
        candidate = (self.iso_root / patch_id).resolve()
        if candidate != self.iso_root \
                and self.iso_root not in candidate.parents:
            raise WorktreeError(
                f"worktree path escapes isolation root: {patch_id!r}")
        return candidate

    def owns(self, path: str | os.PathLike) -> bool:
        """True when ``path`` resolves inside the isolation root."""
        try:
            p = Path(path).resolve()
        except OSError:
            return False
        return p == self.iso_root or self.iso_root in p.parents

    def _resolve_candidate(self, patch_id: str | os.PathLike) -> Path:
        """Resolve a worktree-path candidate and assert containment.

        MUST be called before ANY git or filesystem mutation: a candidate
        that resolves outside ``iso_root`` — including an absolute path
        outside it (``..`` tricks are already neutralised by ``resolve``)
        — raises ``WorktreeError`` without touching the filesystem. The
        isolation root itself is also refused so the ``rmtree`` fallback
        can never delete it.
        """
        raw = Path(patch_id)
        if raw.is_absolute():
            try:
                candidate = raw.resolve()
            except OSError as exc:
                raise WorktreeError(
                    f"cannot resolve worktree path {raw}: {exc}") from exc
        else:
            candidate = self.path_for(str(patch_id))
        if not self.owns(candidate) or candidate == self.iso_root:
            raise WorktreeError(
                f"worktree path escapes isolation root: {patch_id!r}")
        return candidate

    # ------------------------------------------------------------ ops

    def add(self, repo_path: str | os.PathLike, patch_id: str,
            base_commit: str) -> Path:
        """``git worktree add --detach <iso>/<patch_id> <base_commit>``."""
        wt = self.path_for(patch_id)
        if wt.exists():
            raise WorktreeError(f"worktree path already exists: {wt}")
        proc = run_git(repo_path, "worktree", "add", "--detach",
                       str(wt), base_commit, home=self._home)
        if proc.returncode != 0:
            raise WorktreeError(
                f"git worktree add failed: "
                f"{(proc.stderr or proc.stdout or '')[-1000:]}")
        return wt

    def inspect(self, worktree_path: str | os.PathLike) -> dict[str, int | bool]:
        """Return a bounded clean/dirty summary for an owned task worktree."""
        wt = self._resolve_candidate(worktree_path)
        if not wt.is_dir():
            raise WorktreeError(f"worktree does not exist: {wt}")
        try:
            proc = run_git(
                wt, "status", "--porcelain", "--untracked-files=all",
                home=self._home,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise WorktreeError(f"cannot inspect worktree status: {exc}") from exc
        if proc.returncode != 0:
            raise WorktreeError(
                f"cannot inspect worktree status: {(proc.stderr or proc.stdout or '')[-500:]}"
            )
        changes = [line for line in (proc.stdout or "").splitlines() if line]
        return {"dirty": bool(changes), "change_count": len(changes)}

    def _task_file_target(
        self, repo_path: str | os.PathLike, worktree_id: str,
        relative_path: str, *, create_parents: bool,
    ) -> tuple[Path, bool]:
        """Resolve a regular file inside one of this manager's live worktrees.

        The repository membership check prevents callers from using an
        arbitrary directory inside the isolation root as a task workspace.
        Every existing path segment is checked with lstat so symlinks cannot
        redirect file reads or writes outside the worktree.
        """
        if not isinstance(relative_path, str) or not relative_path \
                or len(relative_path) > 1000 or relative_path.startswith("/") \
                or "\\" in relative_path \
                or any(ord(char) < 32 or ord(char) == 127 for char in relative_path):
            raise WorktreeError("The worktree file path must be a safe relative path.")
        parts = relative_path.split("/")
        if any(part in {"", ".", ".."} or ":" in part or part.casefold() == ".git"
               for part in parts):
            raise WorktreeError("The worktree file path contains an unsafe segment.")

        wt = self._resolve_candidate(worktree_id)
        if not wt.is_dir():
            raise WorktreeError(f"worktree does not exist: {wt}")
        try:
            registered = {Path(path).resolve() for path in self.list_worktrees(repo_path)}
        except (OSError, RuntimeError) as exc:
            raise WorktreeError(f"cannot verify repository worktrees: {exc}") from exc
        root = wt.resolve()
        if root not in registered:
            raise WorktreeError("The selected directory is not an active worktree of this repository.")

        parent = root
        for part in parts[:-1]:
            child = parent / part
            try:
                metadata = child.lstat()
            except FileNotFoundError:
                if not create_parents:
                    return root.joinpath(*parts), False
                try:
                    child.mkdir()
                    metadata = child.lstat()
                except OSError as exc:
                    raise WorktreeError(f"cannot create worktree directory: {exc}") from exc
            except OSError as exc:
                raise WorktreeError(f"cannot inspect worktree path: {exc}") from exc
            if stat.S_ISLNK(metadata.st_mode):
                raise WorktreeError("Symlinks are not allowed in worktree file paths.")
            if not stat.S_ISDIR(metadata.st_mode):
                raise WorktreeError("A worktree file path parent is not a directory.")
            resolved = child.resolve()
            if resolved != root and root not in resolved.parents:
                raise WorktreeError("The worktree file path escapes its task workspace.")
            parent = child

        target = parent / parts[-1]
        try:
            metadata = target.lstat()
        except FileNotFoundError:
            return target, False
        except OSError as exc:
            raise WorktreeError(f"cannot inspect worktree file: {exc}") from exc
        if stat.S_ISLNK(metadata.st_mode):
            raise WorktreeError("Symlink targets cannot be read or replaced from the merge workbench.")
        if not stat.S_ISREG(metadata.st_mode):
            raise WorktreeError("The worktree merge target must be a regular file.")
        return target, True

    def read_text_file(
        self, repo_path: str | os.PathLike, worktree_id: str,
        relative_path: str, *, max_bytes: int = 1024 * 1024,
    ) -> dict[str, object]:
        """Read a bounded UTF-8 file from a live, owned task worktree."""
        target, exists = self._task_file_target(
            repo_path, worktree_id, relative_path, create_parents=False
        )
        if not exists:
            return {"path": relative_path, "exists": False, "content": "",
                    "sha256": None, "size_bytes": 0}
        try:
            metadata = target.lstat()
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > max_bytes:
                raise WorktreeError("The worktree file is not regular text or exceeds the 1 MB limit.")
            raw = target.read_bytes()
        except WorktreeError:
            raise
        except OSError as exc:
            raise WorktreeError(f"cannot read worktree file: {exc}") from exc
        if len(raw) > max_bytes or b"\x00" in raw:
            raise WorktreeError("The worktree file is binary or exceeds the 1 MB limit.")
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise WorktreeError("The worktree file is not valid UTF-8 text.") from None
        return {"path": relative_path, "exists": True, "content": content,
                "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}

    def write_text_file(
        self, repo_path: str | os.PathLike, worktree_id: str,
        relative_path: str, content: str, *,
        expected_sha256: str | None = None,
        max_bytes: int = 1024 * 1024,
    ) -> dict[str, object]:
        """Atomically write reviewed text into an isolated worktree.

        Existing files require a hash returned by read_text_file. The hash
        is checked again immediately before replacement to reject stale
        edits. New files are created only when no expected hash is supplied.
        This method never writes to the registered repository working tree.
        """
        if not isinstance(content, str):
            raise WorktreeError("The merge result must be text.")
        raw = content.encode("utf-8")
        if len(raw) > max_bytes:
            raise WorktreeError("The merge result exceeds the 1 MB worktree file limit.")
        if expected_sha256 is not None and (
            len(expected_sha256) != 64
            or any(char not in "0123456789abcdefABCDEF" for char in expected_sha256)
        ):
            raise WorktreeError("The expected file hash must be a 64-character SHA-256 digest.")

        with self._file_write_lock:
            target, existed = self._task_file_target(
                repo_path, worktree_id, relative_path, create_parents=True
            )
            old_mode = 0o644
            if existed:
                if expected_sha256 is None:
                    raise WorktreeError("The target file already exists; load it before replacing it.")
                try:
                    metadata = target.lstat()
                    current = target.read_bytes()
                except OSError as exc:
                    raise WorktreeError(f"cannot verify existing worktree file: {exc}") from exc
                if not stat.S_ISREG(metadata.st_mode) or len(current) > max_bytes:
                    raise WorktreeError("The existing worktree target is not a regular bounded text file.")
                try:
                    current.decode("utf-8")
                except UnicodeDecodeError:
                    raise WorktreeError("The existing worktree target is not UTF-8 text.") from None
                if hashlib.sha256(current).hexdigest().casefold() != expected_sha256.casefold():
                    raise WorktreeError("The worktree file changed since it was loaded. Reload it before saving.")
                old_mode = stat.S_IMODE(metadata.st_mode)
            elif expected_sha256 is not None:
                raise WorktreeError("The worktree file was removed since it was loaded. Reload it before saving.")

            temporary: str | None = None
            try:
                fd, temporary = tempfile.mkstemp(prefix=".rama-merge-", suffix=".tmp",
                                                 dir=str(target.parent))
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(temporary, old_mode)
                # Re-check the optimistic concurrency guard immediately before
                # the atomic replace so stale editor contents are not applied.
                try:
                    latest_meta = target.lstat()
                    latest_exists = True
                except FileNotFoundError:
                    latest_meta = None
                    latest_exists = False
                if latest_exists != existed:
                    raise WorktreeError("The worktree target changed during save. Reload it and try again.")
                if existed:
                    if latest_meta is None or not stat.S_ISREG(latest_meta.st_mode):
                        raise WorktreeError("The worktree target is no longer a regular file.")
                    latest = target.read_bytes()
                    if hashlib.sha256(latest).hexdigest().casefold() != str(expected_sha256).casefold():
                        raise WorktreeError("The worktree file changed during save. Reload it and try again.")
                os.replace(temporary, target)
                temporary = None
            except WorktreeError:
                raise
            except OSError as exc:
                raise WorktreeError(f"cannot save merge result into task worktree: {exc}") from exc
            finally:
                if temporary:
                    try:
                        os.unlink(temporary)
                    except OSError:
                        pass

            status = self.inspect(self._resolve_candidate(worktree_id))
            return {"path": relative_path, "sha256": hashlib.sha256(raw).hexdigest(),
                    "size_bytes": len(raw), **status}

    def remove(self, repo_path: str | os.PathLike,
               patch_id: str | os.PathLike, *, force: bool = False) -> bool:
        """Remove an isolated worktree without discarding uncommitted work.

        Dirty worktrees are preserved unless the caller explicitly opts into
        force=True. The Repository Hub delete route never requests force.
        """
        wt = self._resolve_candidate(patch_id)
        existed = wt.exists()
        removed = False
        if existed:
            if not force:
                try:
                    status = run_git(
                        wt, "status", "--porcelain", "--untracked-files=all",
                        home=self._home,
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    raise WorktreeError(f"cannot inspect worktree before removal: {exc}") from exc
                if status.returncode != 0:
                    raise WorktreeError(
                        "Cannot verify worktree cleanliness; it was left untouched."
                    )
                if (status.stdout or "").strip():
                    raise WorktreeError(
                        "Worktree contains uncommitted or untracked changes. "
                        "Commit or copy them elsewhere before removing the task worktree."
                    )

            args = ["worktree", "remove"]
            if force:
                args.append("--force")
            args.append(str(wt))
            try:
                proc = run_git(repo_path, *args, home=self._home)
            except (OSError, subprocess.SubprocessError) as exc:
                raise WorktreeError(f"git worktree remove failed: {exc}") from exc
            removed = proc.returncode == 0 and not wt.exists()
            if not removed:
                detail = (proc.stderr or proc.stdout or "Git did not remove the worktree.").strip()[-1000:]
                if not force:
                    raise WorktreeError(detail)
                # Explicit force is the only path allowed to use the filesystem
                # fallback for a partially-removed task directory.
                log.warning("forced worktree remove failed for %s: %s", wt, detail)
                shutil.rmtree(wt, ignore_errors=True)
                removed = not wt.exists()
                if not removed:
                    raise WorktreeError(
                        f"Could not remove worktree {wt}; it was left in place."
                    )

        # Prune stale administrative entries after a successful removal or
        # when the directory was already absent. Never prune on a dirty refusal.
        try:
            run_git(repo_path, "worktree", "prune", home=self._home)
        except (OSError, subprocess.SubprocessError) as exc:
            log.debug("worktree prune failed for %s: %s", repo_path, exc)
        return removed

    def list_worktrees(self, repo_path: str | os.PathLike) -> list[str]:
        """Paths from ``git worktree list --porcelain`` (first is main)."""
        out = git_out(repo_path, "worktree", "list", "--porcelain",
                      home=self._home) or ""
        paths = []
        for line in out.splitlines():
            if line.startswith("worktree "):
                paths.append(line[len("worktree "):].strip())
        return paths

    def reap_orphans(self, repo_path: str | os.PathLike,
                     live_paths: set[str], *, force: bool = False) -> list[str]:
        """Remove worktrees under ``iso_root`` not in ``live_paths``.

        ``live_paths`` are the canonical worktree paths of patches that
        still need their verified tree (apply_state 'verified' or
        'promote_pending'). Returns removed paths. ``force`` is reserved
        for explicitly owned lifecycle cleanup; leave it false for user task
        worktrees so unexpected dirty changes are preserved.
        """
        removed: list[str] = []
        for wpath in self.list_worktrees(repo_path):
            try:
                p = Path(wpath).resolve()
            except OSError:
                continue
            if not self.owns(p):
                continue                      # never touch foreign worktrees
            if str(p) in live_paths:
                continue
            try:
                if self.remove(repo_path, p, force=force):
                    removed.append(str(p))
                    log.info("reaped orphan eng worktree %s", p)
            except WorktreeError as exc:
                # Never turn orphan cleanup into an implicit discard of a
                # developer's dirty task workspace.
                log.info("preserving dirty or unremovable worktree %s: %s", p, exc)
        return removed


# ---------------------------------------------------------------- porcelain

def porcelain_paths(output: str) -> set[str]:
    """Extract touched repo-relative paths from ``git status
    --porcelain`` output (v1). Handles renames/copies (``old -> new`` —
    both endpoints are returned) and quoted paths conservatively."""
    paths: set[str] = set()
    for line in output.splitlines():
        if len(line) < 4:
            continue
        entry = line[3:].strip()
        if not entry:
            continue
        # rename/copy: "orig -> new"
        if " -> " in entry:
            left, _, right = entry.partition(" -> ")
            for part in (left.strip(), right.strip()):
                part = part.strip('"')
                if part:
                    paths.add(part)
        else:
            paths.add(entry.strip('"'))
    return paths

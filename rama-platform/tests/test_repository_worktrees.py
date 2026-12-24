from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from rama_server.v5.eng.worktrees import WorktreeError, WorktreeManager


pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="Git is required for worktree tests")


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    return result.stdout.strip()


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=20)
    _git(repo, "config", "user.name", "Rama Worktree Tests")
    _git(repo, "config", "user.email", "worktree-tests@example.invalid")
    (repo / "README.md").write_text("baseline\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "baseline")
    return repo, _git(repo, "rev-parse", "HEAD")


def test_remove_clean_task_worktree(tmp_path):
    repo, base = _repo(tmp_path)
    manager = WorktreeManager(tmp_path / "isolated-worktrees")
    worktree = manager.add(repo, "task-clean", base)

    assert worktree.is_dir()
    assert manager.remove(repo, "task-clean") is True
    assert not worktree.exists()
    assert str(worktree) not in manager.list_worktrees(repo)


def test_remove_refuses_dirty_worktree_and_preserves_changes(tmp_path):
    repo, base = _repo(tmp_path)
    manager = WorktreeManager(tmp_path / "isolated-worktrees")
    worktree = manager.add(repo, "task-dirty", base)
    modified = worktree / "README.md"
    modified.write_text("uncommitted changes\n", encoding="utf-8")
    untracked = worktree / "notes.txt"
    untracked.write_text("task notes\n", encoding="utf-8")

    with pytest.raises(WorktreeError, match="uncommitted or untracked changes"):
        manager.remove(repo, "task-dirty")

    assert worktree.is_dir()
    assert modified.read_text(encoding="utf-8") == "uncommitted changes\n"
    assert untracked.read_text(encoding="utf-8") == "task notes\n"
    assert str(worktree) in manager.list_worktrees(repo)


def test_explicit_force_removal_is_the_only_dirty_discard_path(tmp_path):
    repo, base = _repo(tmp_path)
    manager = WorktreeManager(tmp_path / "isolated-worktrees")
    worktree = manager.add(repo, "task-force", base)
    (worktree / "scratch.txt").write_text("discard only by explicit force\n", encoding="utf-8")

    assert manager.remove(repo, "task-force", force=True) is True
    assert not worktree.exists()


def test_orphan_reaper_preserves_dirty_task_worktrees(tmp_path):
    repo, base = _repo(tmp_path)
    manager = WorktreeManager(tmp_path / "isolated-worktrees")
    worktree = manager.add(repo, "task-orphan", base)
    (worktree / "notes.txt").write_text("keep this work\n", encoding="utf-8")

    assert manager.reap_orphans(repo, live_paths=set()) == []
    assert worktree.is_dir()
    assert (worktree / "notes.txt").read_text(encoding="utf-8") == "keep this work\n"


def test_remove_rejects_paths_outside_the_isolation_root(tmp_path):
    repo, base = _repo(tmp_path)
    manager = WorktreeManager(tmp_path / "isolated-worktrees")
    outside = tmp_path / "important"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("untouched\n", encoding="utf-8")

    with pytest.raises(WorktreeError, match="escapes isolation root"):
        manager.remove(repo, outside)

    assert sentinel.read_text(encoding="utf-8") == "untouched\n"


def test_inspect_reports_clean_and_dirty_task_worktrees(tmp_path):
    repo, base = _repo(tmp_path)
    manager = WorktreeManager(tmp_path / "isolated-worktrees")
    worktree = manager.add(repo, "task-inspect", base)

    assert manager.inspect(worktree) == {"dirty": False, "change_count": 0}

    (worktree / "README.md").write_text("modified\n", encoding="utf-8")
    (worktree / "notes.txt").write_text("untracked\n", encoding="utf-8")

    status = manager.inspect(worktree)
    assert status["dirty"] is True
    assert status["change_count"] == 2


def test_inspect_rejects_paths_outside_the_isolation_root(tmp_path):
    manager = WorktreeManager(tmp_path / "isolated-worktrees")
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(WorktreeError, match="escapes isolation root"):
        manager.inspect(outside)

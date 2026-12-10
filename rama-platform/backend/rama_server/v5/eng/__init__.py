"""V5 software-engineering workspace (Phase 7) — bounded foundations.

Principle (blueprint): the model proposes, coordinators plan, policy
authorizes, isolated workers execute, verification measures, independent
review challenges, and the user decides.

This package provides:

- ``repo_intel`` — read-only repository intelligence (file tree, language
  stats, entry-point map, git head) with a TTL cache. Never writes to the
  analysed repo.
- ``patches`` — patch-proposal store + lifecycle. Proposals are stored,
  reviewed and gated; nothing is auto-applied. ``apply()`` requires a
  valid v4 approval record (payload-hash bound). With
  ``v5.eng_isolated_exec`` enabled the apply runs inside a detached git
  worktree (``worktrees``) and promotion to the real repo is a separate
  ``eng.patch.promote`` approval bound to the verified tree hash.
- ``worktrees`` — isolated-execution worktree manager + scrubbed-env git
  helper shared by patches and repo intel.
- ``test_runner`` — bounded allowlisted verification-command execution
  for approved patches; per-run evidence manifests (argv/cwd/exit code/
  duration/artifact hashes) persisted in ``eng_test_runs``.
"""
from __future__ import annotations

from . import patches, repo_intel, test_runner, worktrees  # noqa: F401

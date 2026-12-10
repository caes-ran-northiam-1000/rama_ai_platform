# Repository workflow and boundaries

## Active product boundary

- `rama-platform/` is the canonical web product: its React/Vite frontend, FastAPI `rama_server` backend, platform tests, and platform-specific documentation belong together.
- Root `rama-engine/`, `rama-data/`, `infrastructure/`, `scripts/`, and `tests/` are shared runtime, data, desktop/infrastructure, utility, and cross-package areas. `archive/rama-intelligence/` retains RAG clients and sidecars outside the active web product. Changes there should name the active consumer and include a focused validation path.
- `archive/legacy-rama/` and explicitly named legacy applications are reference-only. Do not add new active product behavior there unless a task explicitly targets a legacy app.
- Artifact rendering and provider integrations currently live in `rama-platform`; the root `rama-artifacts/` and `rama-integrations/` directories are future extraction boundaries, not active packages. Avoid duplicate implementations until an extraction is planned and validated.
- Runtime configuration and local data are rooted in `config/`, `data/`, and ignored model/runtime directories. Never add credentials, downloaded model weights, private corpora, runtime databases, or generated state to source control.

## Change workflow

1. Start from `codex/phase-a-work`. The `codex/phase-a-baseline` branch is a recovery anchor for the pre-existing staged tree; do not develop directly on it.
2. Keep each change focused on one product outcome. Stage only reviewed paths with `git add <paths>`; do not use `git add -A` as a default in this multi-project repository.
3. For `rama-platform` backend changes, run the narrow pytest target first, then the relevant full backend suite when the change crosses shared runtime or routing. For frontend changes, run focused Vitest tests, typecheck, and build for UI/render/export changes. Run authenticated UI acceptance for user-visible modality and artifact claims.
4. For root engine, data, or infrastructure changes, identify the affected consumer and run that package's focused tests plus the relevant stack health or acceptance check. Do not infer platform readiness from a package-only unit test.
5. Before committing, inspect `git diff --cached --stat`, `git diff --cached --check`, and the exact staged diff. Keep commits small enough to revert one behavior or boundary at a time.
6. Keep generated logs, screenshots, temporary model files, and local runtime state out of commits unless they are intentional, sanitized acceptance fixtures. Store durable acceptance evidence under `docs/execution_reports/evidence/` and link it from the report.

## Phase A repository anchor

The original checkout had no commit history, 2,945 pre-staged additions, and 377 unstaged modified paths. To make that state recoverable without mixing its pending edits into later work:

- Baseline snapshot commit: `90e1d21` (`codex/phase-a-baseline`). It records the exact index tree as found at Phase A start; it is a preservation anchor, not a claim that every file in that staged tree has been individually reviewed.
- Active working branch: `codex/phase-a-work`, initially based on that anchor. The former unstaged modifications remain unstaged and visible as working-tree changes; previously untracked files remain untracked.
- External safety copy: `../rama_ai_platform-phaseA-backup/` contains staged and unstaged binary patches plus an archive of files that were untracked at capture time. SHA-256 manifests were printed at creation. Keep this copy until the starting state is no longer needed.
- Recovery: to inspect the anchored tree, use `git show --stat codex/phase-a-baseline`; to compare current work with it, use `git diff codex/phase-a-baseline...HEAD` for committed branch work and `git diff` for working-tree edits. Do not reset, clean, or force-switch branches as a shortcut for resolving unrelated state.

The next product change should be implemented on `codex/phase-a-work` (or a new focused branch from it), reviewed against this boundary map, and committed by explicit path selection.

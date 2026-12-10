# Rama RAG Management System 4.1 — Rama Shell V5 Integration Notes

## Architecture

- `main.py` now subclasses `rashell.AppShell`; the shell wrapper owns the window frame, title bar, rail, drawer, page stack, theme and application Settings.
- The RAG workspace is registered in the shell drawer as sectioned navigation: Overview, Knowledge, Research, Operations and Administration.
- Existing functional pages and the existing FastAPI/SQLite backend are retained. Secondary pages are lazy-created on first navigation.
- `rashell` (the `one_wireframe/` package, `rashell` on PyPI-style installs) is the importable package used by the app.
- Fixed the wrapper's resource lookup and package manifest so it packages `rashell` and its QSS resource consistently.

## Visual direction

- Added `Rama Classic`: graphite surfaces, warm-neutral text, low-chroma sage/stone accents and quiet separators.
- Added a restrained QSS adapter using the wrapper's theme tokens for legacy RAG page widgets.
- Increased page and card breathing room and reduced table density.
- Disabled decorative shimmer, glow, pulse, animated toast and continuous progress effects. Progress remains visible as a static neutral bar with state conveyed by text and restrained color.
- Wrapper Settings remain the source of truth for theme, typography, zoom and accessibility presentation.

## Workspace additions

- `Corpus Quality`: collection-level readiness, embedding coverage, duplicate summary/details, failure/orphan/stale-job findings and integrity notes. Signed-in non-admin users use API-scoped analytics; file-level local duplicate inventories and local whole-store diagnostics are not exposed to non-admin users.
- `Reports & Exports`: document inventory, workspace JSON snapshot, job history CSV, scoped analytics JSON and local schema catalog. Machine-local full-store exports are admin-only while authenticated.
- Existing dashboard, library, ingestion, sources, retrieval, chat, evaluation, analytics, jobs, maintenance, governance, SQL console, settings and logs are carried forward.

## Verification performed

- Python syntax compilation for `main.py`, `evaluation.py`, `rashell/`.
- Root backend and application tests are run with the root `pytest.ini`, which intentionally excludes the vendored wrapper's independent Qt test suite.
- ZIP integrity check and manifest inspection before packaging.

## Environment limitation

The build environment does not have PySide6 installed. Therefore the desktop window could not be launched and visually exercised here, and the vendored shell's Qt tests could not be run in this environment. Install the desktop dependencies from `requirements.txt` (or `requirements-desktop.txt`) on the target machine, then run `python main.py`. The wrapper source and app integration are included; visual confirmation on the target OS is still required.

## Suggested first launch

1. Back up the existing `rama_data` directory.
2. Install Python dependencies in a virtual environment.
3. Start the backend with `./run_backend.sh`.
4. Start the desktop with `./run_desktop.sh` or `python main.py`.
5. Open Settings to review the shell's theme/font/zoom preferences; `Rama Classic` is the initial default.

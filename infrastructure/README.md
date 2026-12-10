# Infrastructure

Local tooling and desktop infrastructure moved out of the repository root.

- `../one_wireframe/rama_shell_v5/` — PySide6 app shell (`rama_shell_v5`, packaged as `rama-shell-v5`).
- `tools/master_log_gui/` — frontend/backend log monitor GUI on `rama_shell_v5`.
- `tools/rbsm/` — Rama backend/admin monitor shell on `rama_shell_v5`.
- `tools/rama_launchpad/` — GUI launcher for platform, daemon, desktop apps, and legacy tools.

Deployment/monitoring code for the web platform remains in `rama-platform/` and `scripts/`; this directory is for local desktop/tooling infrastructure.

# Rama Launchpad (Tauri 2)

Desktop launcher for the Rama stack. Rust core and CLI, React UI, Tauri 2 shell.
Port of Rama Launchpad 3.1 (PySide6). Behavior and layout follow `DesignPlan_tauri2_rama_launchpad.md`.

## Layout

```
crates/launchpad-core   core logic (no Tauri)
crates/launchpad-cli    rama-launchpad CLI
src-tauri               desktop app shell and commands
ui                      React UI
apps/registry           apps.toml (29 launch cards) and schema
docs                    architecture, registry, CLI, security, ADRs
```

## Run

Requires Rust (stable), Node 22, pnpm 9, and the Tauri 2 prerequisites for your OS.

```
pnpm install
pnpm dev            # desktop app in dev mode
cargo test --workspace
cargo run -p launchpad-cli -- list
```

Set the Rama checkout in Settings (or `RAMA_ROOT`) before starting apps.

## Status

This is the first full build of the core, CLI, desktop shell and UI. Parts of the design
plan are not implemented yet (see docs/architecture.md). Rust code has not yet been
compiled in CI; the first `cargo test` run is the gate.

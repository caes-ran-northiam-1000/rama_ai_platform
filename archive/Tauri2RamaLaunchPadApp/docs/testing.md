# Testing

## Rust

```
cargo test --workspace
```

Tests live in `crates/launchpad-core/tests` and `crates/launchpad-cli/tests`. They port the
Python suite (`tests/test_core.py`, `tests/test_hardening.py`) case by case:

| Area | File | Python source |
|---|---|---|
| Ownership, crash bookkeeping, auto-restart limit, adoption, PID-reuse refusal | `process_ownership.rs` | ProcessTests, LaunchdTests |
| External stop: TERM, then KILL for a TERM-ignoring process | `identity_kill.rs` | IdentityKillTests |
| Port preflight | `preflight_ports.rs` | PortTests |
| Exact matching, curated regex, exclusions | `matcher.rs` | ProcessTests |
| Dependency order, cycles, start plan | `deps_order.rs` | DependencyOrderTests |
| Registry: 29 cards, vision disabled, provenance | `registry_schema.rs` | test_registry_dependencies_are_satisfiable |
| Overlay: hide, override, locked fields, add, warnings | `overlay_merge.rs` | AppStoreTests, test_overlay |
| Log rotation and tail | `log_rotation.rs` | LogRotationTests, test_tail_file |
| Redaction | `redaction.rs` | (new) |
| Settings, atomic save, corrupt file | `settings_atomic.rs` | SettingsTests |
| HTTP probes | `probe_http.rs` | ProbeTests |
| Doctor report | `doctor.rs` | (new) |
| CLI end to end | `cli_smoke.rs` | CliTests |

## Fake processes

Process-control tests run real child processes, using small fixtures in
`crates/launchpad-core/tests/fixtures`. No Rama checkout is needed.

| Fixture | Behavior | Used for |
|---|---|---|
| `fake_sleep.py N` | sleeps N seconds, exits on TERM | ownership, stop, adoption |
| `fake_exit1.py` | exits with status 1 | crash reporting |
| `fake_ignore_term.py MARK` | ignores SIGTERM | TERM-then-KILL escalation (matched by MARK) |
| `fake_http.py PORT` | serves HTTP 200 | probe readiness, Running state |

The fixtures need a Python 3 interpreter. The tests call `python3` on PATH. Override with
`LP_TEST_PYTHON=/path/to/python`.

Process ownership is Unix-only (process groups, signals). The test jobs run on macOS and
Linux.

## UI

```
pnpm -C ui typecheck
pnpm -C ui build
```

End-to-end UI tests (Playwright against the built app) are not written yet.

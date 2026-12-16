# ADR 0001: Full Rust port (no Python sidecar)

Status: Accepted (decision 1).

Launchpad's behavior lives in `launchpad-core`, a Rust crate with no Tauri dependency.
The desktop app, the CLI and the tests all call it. Running Python inside the app would
keep a second runtime to ship and would blur the ownership rules, so it is not used.
The sidecar option stays documented as a fallback only.

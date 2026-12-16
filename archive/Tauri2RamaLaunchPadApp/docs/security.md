# Security

- Launchpad signals only processes it started (recorded with start time) or external matches the user consented to stop. See ADR 0003.
- Log text and command output pass through `redact()` before display. Patterns cover `api_key`, `token`, `secret`, `password` assignments and `sk-` keys.
- The UI has no filesystem or shell plugin. Its only capability is `core:default`. All privileged work runs in Rust commands that validate their input (for example, log reads only for registry keys).
- The CSP allows scripts and styles from the app only.
- No telemetry (decision 5).

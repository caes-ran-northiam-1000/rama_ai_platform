# Sydney Prototype Expansion Pack

This package gives an implementation agent the additional integration code,
contracts, tests, and operational runbook needed to turn the Sydney overlay
into a substantial working prototype.

It is designed to be handed to an agent alongside:

1. `rama_ai_plus_rag_system_version_sydney.zip`
2. The focused Rama source context bundle
3. `full examination.pdf`, if available

## What this pack adds

- A retrieval adapter contract and reference implementation.
- Chat response pipeline hooks for citations, conflicts, provenance, and abstention.
- A feature-flag system so Sydney can be enabled safely.
- A persistent SQLite rate limiter.
- Ingestion and embedding job handlers.
- A golden evaluation runner and case template.
- Frontend API client and chat integration examples.
- A staged rollout and acceptance-test runbook.

## Installation principle

This pack does **not** replace Rama. It supplies integration seams and
reference implementations that the agent adapts to the live
`rama-platform/backend/rama_server` codebase.

The agent must inspect the actual function signatures before wiring anything.

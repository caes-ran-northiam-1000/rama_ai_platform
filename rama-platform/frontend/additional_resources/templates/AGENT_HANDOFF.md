# Coding-agent handoff prompt

Inspect the original app and master scaffold, then implement the combined roadmap without discarding working original infrastructure. Read README.md, audits/KNOWN_GAPS.md and specs/ROADMAP.md first.

Fix build and runtime blockers; replace inert controls with complete workflows; separate demo/live adapters; implement persisted state and safe stream handling. Follow specs/UI_BEHAVIOR.md, contracts/ and testing/. Backend-dependent features need typed contracts and explicit availability states, not fabricated results. Use the user's backend mapping when provided.

Deliver a reproducible source ZIP with lockfile, integration documentation, tests and a truthful implementation report. Do not assert all four phases are complete just because their tabs or endpoint names exist. Show which are UI-ready, demo-functional, live-wired and verified.

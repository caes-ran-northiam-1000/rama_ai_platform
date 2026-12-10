# Migration and delivery

1. Inventory original routes, data models, storage keys, features and visual assets.
2. Preserve working original pages except explicitly requested chat/home/log refinements.
3. Select one router, state model and API boundary; do not layer two competing apps together.
4. Version persisted schema. Back up/export user data before destructive migration. Include rollback.
5. Deliver incrementally with feature flags for backend-dependent behavior, even if the final handoff combines all phases.
6. Distinguish UI-ready, demo-functional, API-wired and production-verified statuses.
7. Package source, package lock, environment template, contracts, tests, changelog and README; omit node_modules, credentials and local user data.
8. Record exact test commands/results, browser coverage, unresolved issues and backend mapping decisions.
9. Verify ZIP extraction from scratch and reproduce installation/build from its contents.

Performance targets should be agreed against representative hardware and long conversations. Measure first-token latency, token render cost, layout shift, panel drag responsiveness and bundle size. Virtualization must preserve accessible navigation, selection and scroll anchors rather than being applied blindly.

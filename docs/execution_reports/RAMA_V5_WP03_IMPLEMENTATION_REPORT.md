# RAMA V5 — WP-03 Implementation Report

**Branch:** `v5/phase1-resources` · **Base:** `v5/phase1-flags @ 9af1cbf` (WP-01R2 merged in) · Date: 2026-11-26

## What was built
- `rama_server/v5/resources.py` — resolver: parse → adapter lookup → scope authz.
  `TypeAdapter` registry; `resolve()` returns `ResourceResolution` or raises
  `ResolutionError` (404-safe — missing/denied/unresolvable identical).
  URN never treated as authz; version accepted as explicit param (per WP-01R2
  contract — URN encodes type/id only).
- Adapters live today: `document` (KnowledgeIndex + collection-scope authz:
  personal→owner only, global→all) and `project` (placeholder→collection
  adapter pending sydney project service adapter in later WP).
  Unregistered types (task/evidence/artifact/etc.) → 404, honest not fabricated.
- `GET /api/v5/resources/resolve?urn=&version=` added to `routers/v5_flags.py`
  (auth-required; 404 on any resolution failure; returns resolvable_types).

## Tests — `tests/test_v5_wp03.py` → 7 passed
visible/cross-user-denied/global-shared/missing/unregistered-type/
malformed/deleted-state/unit + endpoint 401/404 integration.

## Security
- Cross-tenant → 404 (existence never leaks); adapter exceptions → 404;
  deleted/purged → 404; archived → resolved with state flag.
- No new DB, no storage changes, no authz bypass — reuses KnowledgeIndex
  collection ownership rules.

## Deviations
- `project` adapter is a placeholder mapping to collections — real sydney
  ProjectService adapter deferred (needs per-request service wiring).
- version param accepted but only honored by adapters that support it.

## Next
WP-04 provider gateway (needs WP-02 storage for policy persistence) or
WP-06 identity hardening; WP-02b assessment doc pending from background agent.

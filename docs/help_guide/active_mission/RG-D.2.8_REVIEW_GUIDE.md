# RG-D.2.8 — Historical Review and Closeout Record

**Mission:** cold-start rich-block render closure, stream-state consistency and deterministic acceptance.  
**Status:** **MA ACCEPTED — in-scope RG-D.2.8 closure.** This document is retained as the review record; it is no longer the active mission guide.  
**Implementation:** `95313df13de0e3ccbe2d2ead8c96a5bee121e21e`  
**Ledger-only commit:** `218f1d379601c9f8f3fce4006204b1ae12fb76ed`  
**Next roadmap phase:** RG-I.0. See [CURRENT_STATE.md](../CURRENT_STATE.md) and [the active RG-I.0 guide](../RG-I/ACTIVE_RG-I.0_HELP_GUIDE.md).

## 1. MA decision and acceptance boundary

MA reviewed the implementation commit diff and the final source for `assets.spec.ts`, `global-setup.ts`, `missing.spec.ts`, `authz.spec.ts` and `playwright.config.ts`, along with the final `progress.md` report.

**Accepted in scope:** rich-block cold-start journey, session/CSRF consistency, deterministic test data root in the reported default configuration, missing-asset degradation and restoration, SHA-256 content-address integrity plus available metadata, real two-principal negative authorization proof, and the two reported independent cold-start full-suite runs.

MA did not independently rerun the suite locally. The 9/9 + 9/9 Playwright runs, 15 backend tests, typecheck/build and production FastAPI serving are the exact results recorded by Devin in `progress.md`.

### Explicitly blocked/deferred

- Provider-backed chat: no real provider credentials/configuration; echo is infrastructure-only.
- Positive cross-principal shared access: no collection/asset ACL contract. Do not invent or weaken authorization.
- Asset `/meta` has no `content_hash`; SHA-256 digest-prefix equality with the content-addressed asset ID, byte size and media type remain the verified contract.

### Bounded test-harness caveats carried forward

- `global-setup.ts` recursively deletes `RAMA_E2E_DATA` if set. The default `rama-platform/e2e-data` is test-owned, but arbitrary overrides are not guarded by code. Add a fail-closed path/ownership guard before using custom overrides.
- `authz.spec.ts` hardcodes `http://127.0.0.1:8899` for principal B, although Playwright config/setup support custom base URL/port. The reported default-port runs are accepted; custom-port authorization execution is not proven.
- Teardown sends SIGTERM; do not claim child-process exit was verified unless it is explicitly awaited/proven.

These caveats do not invalidate the tested default configuration, but must be respected and corrected when the E2E harness is next changed.

## 2. Original RG-D.2.8 assignment and diagnostic model

The mission was to trace the rich block from backend SSE through the browser DOM, distinguish backend retrieval from rendering failure, make missing-asset cleanup safe, preserve integrity/auth checks, and produce two independent cold-start full-suite runs against FastAPI serving the canonical production build.

Diagnostic path:

```text
HTTP request / auth + CSRF
  → SSE framing/parser
  → legacy-to-rich event adaptation
  → RichReducer
  → StreamHandlers.onRichUpdate
  → AppStore epoch/rAF flush
  → streaming message blocks
  → Message / RichBlocks
  → ImageBlock / AssetCard
  → authorized asset request / browser lazy loading
```

## 3. Root cause recorded by Devin

Temporary instrumentation identified two test-harness defects and one test-semantic issue:

1. `assets.spec.ts` performed a second login through the page's shared request context. That rotated the session cookie while the adapter retained the prior CSRF token. The chat stream request could therefore receive 403 and produce no rich blocks.
2. The persistent E2E data root accumulated stale collections/documents/blob state, making retrieval nondeterministic. In some failures the backend correctly returned no image blocks because the selected documents did not contain assets.
3. Image elements use lazy loading. The missing-image error state is not reachable until the image is brought into view and the browser attempts the request.

The implementation corrected these harness/test behaviors; no production rendering change was needed.

## 4. Delivered changes

Only the following implementation files changed:
- `rama-platform/frontend/e2e/assets.spec.ts`: obtains CSRF from `/api/auth/me` on the UI's existing session.
- `rama-platform/frontend/e2e/global-setup.ts`: wipes the configured test data root for cold state and registers the two test principals.
- `rama-platform/frontend/e2e/missing.spec.ts`: records deleted blob filenames, scrolls the lazy image into view, restores deterministic fixtures, verifies the deleted filenames after restoration and propagates cleanup failures.
- `progress.md`: complete RG-D.2.8 report and implementation SHA.

No production frontend/backend source changed.

## 5. Reported verification

- `npm run build`: pass.
- Backend asset tests: 15 passed.
- Full Playwright cold-root run 1: 9 passed.
- Full Playwright cold-root run 2: 9 passed.
- Real FastAPI process served the canonical `frontend/dist`.
- Real `authz.spec.ts` negative two-principal proof passed in both runs.
- Frontend lint and unit tests were correctly marked NOT RUN because no configured scripts/framework existed in the inspected package.

## 6. Source-review observations

- The genuine authorization proof is `authz.spec.ts`: B is authenticated and identity-checked before denial assertions against A's known document asset list, bytes and metadata.
- The additional nonexistent-document check in `assets.spec.ts` is not authorization proof by itself.
- The asset metadata route does not expose `content_hash`.
- The configured data-root deletion and hardcoded authz base URL caveats are documented above and in [CURRENT_STATE.md](../CURRENT_STATE.md).

## 7. Handoff

RG-D.2.8 is closed for the accepted in-scope capability set. The next assignment is RG-I.0, not a return to RG-D.2.8 unless concrete regression evidence appears. Read [ACTIVE_RG-I.0_HELP_GUIDE.md](../RG-I/ACTIVE_RG-I.0_HELP_GUIDE.md) for the source-grounded next-slice map.
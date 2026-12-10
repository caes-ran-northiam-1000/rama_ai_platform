# Engineering Playbook — Testing, Isolation and Evidence

## 1. Current frontend verification

Run from `rama-platform/frontend`:
```bash
npm run typecheck
npm run build
npm run test:e2e
```

- `npm run build` already runs typecheck before Vite build.
- `npm run test:e2e` runs the build then Playwright.
- `npm run test:e2e:headed` and `npm run test:e2e:ui` are available.
- The inspected package had no lint script/config and no frontend unit-test framework. Re-check current package before claiming this remains true.

Backend focused tests should run from repository root using the project's configured Python environment. Example recorded for asset work:
```bash
python -m pytest rama-platform/tests/test_v5_assets.py -q
```
Use the actual interpreter path/environment and report it.

## 2. Browser acceptance rules

- Use the real FastAPI application serving the canonical production `frontend/dist`.
- Do not use Vite dev server or Vite preview as production-serving proof.
- Do not mock the API, SSE, auth, retrieval, assets or job lifecycle for a real-path acceptance claim.
- Use actual UI controls for UI journeys.
- Prove principal identity before interpreting a 403/404 as authorization denial.
- Verify persisted state after reload, not only in-memory state.
- Keep traces/screenshots/reports/logs for failures and key journeys.

## 3. E2E isolation and cleanup

The current Playwright global setup:
- builds are expected before tests; it checks `frontend/dist/index.html`;
- uses a configurable port and data root;
- wipes the selected data root recursively;
- writes isolated config, starts a real FastAPI process, waits for `/api/auth/config`, and seeds test principals;
- global teardown sends SIGTERM to the child process.

Therefore:
- The data root must be test-owned and disposable.
- Never set `RAMA_E2E_DATA` to a developer, staging or production data directory.
- Use a unique disposable root for independent cold runs.
- Verify the child process exits and logs are preserved when teardown guarantees matter.
- Do not let one test delete shared fixture blobs used by other specs.
- Restore exact fixture content/IDs and propagate restoration errors.
- Avoid sleeps as a substitute for waiting on observable app/backend state.

## 4. RG-D.2 acceptance evidence

For the multimodal path, independently prove:
1. fixture ingestion/capture/import/index;
2. retrieval of the intended document;
3. actual SSE rich-block events;
4. reducer/store message block state;
5. visible DOM card/gallery;
6. actual authorized asset bytes and integrity contract;
7. provenance locator and alt/caption;
8. reload persistence;
9. legacy Markdown fallback;
10. second authenticated principal denied document assets/bytes/meta;
11. missing-asset behavior does not suppress the answer.

Integrity currently recorded as SHA-256 digest prefix matching the asset ID plus metadata byte size/media type. The inspected asset meta route does not expose `content_hash`.

## 5. Test layers and what they prove

| Layer | Proves | Does not prove |
|---|---|---|
| Unit | local function/reducer semantics | real API, auth or UI |
| Service/integration | service and store composition | browser rendering |
| API | HTTP schema/auth/route behavior | actual user workflow |
| Browser | DOM and interactions | correct backend data unless real path used |
| Production-path browser | built dist served by FastAPI | provider-backed model unless real credentials used |
| Acceptance | declared user outcome and all required gates | unrelated future capabilities |

## 6. Deterministic diagnostics

- Record branch, full SHA, config/flags, backend origin and test data root.
- Correlate frontend request, backend logs, SSE event sequence and browser trace.
- Capture only the minimum metadata needed; never log tokens or private source contents.
- For stream bugs, inspect each boundary from SSE through reducer/store/DOM.
- For asset bugs, distinguish no image block, no DOM card, lazy-load not triggered, HTTP denial/404 and corrupted bytes.
- For auth bugs, prove the principal's identity and resource ownership before asserting denial.
- Reproduce both isolated and suite-order behavior when ordering is implicated.

## 7. Delivery record

Every mission entry in `progress.md` must include:
- starting branch/full SHA and final implementation SHA(s);
- exact changed files;
- exact commands, environment summary (no secrets), exit codes and counts;
- browser journeys and named assertions;
- artifact/report/trace/log paths;
- implemented vs tested vs browser-verified vs accepted;
- external blockers and limitations;
- explicit stop for MA review.

Never claim a test passed if it was configured but not run. Never call an echo-model test genuine provider acceptance.

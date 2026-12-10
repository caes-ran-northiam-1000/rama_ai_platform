# 09 — Testing, Evaluation and Observability

## 1. Evidence dimensions
Keep source/diff inspection, typecheck/build, unit tests, contract tests, service/router integration, real-browser journey, authorization, rendering corpus, accessibility, security, performance, AI evaluation, release verification and MA acceptance separate. One pass does not imply another.

## 2. Test pyramid
~~~text
Pure/schema tests → domain/service tests → API + authorization integration
 → real browser against FastAPI + production dist
 → cross-workspace journeys and release gates
~~~
Keep tests deterministic and focused. Broad suites belong at meaningful checkpoints.

## 3. Contract and cross-principal tests
Verify fields, status, auth scope, pagination/order, idempotency, lifecycle and compatibility. Use independently authenticated principals and isolated contexts. Prove owner access and second-principal denial unless a real ACL grants access. A guessed nonexistent ID is not authorization proof.

## 4. Failure reconciliation matrix
| Operation | Required failure assertion |
|---|---|
| List/read | prior state preserved; visible error; safe retry |
| Detail restore | missing/forbidden distinct from transient error |
| Create | no false record; idempotent retry if supported |
| Update | draft preserved; conflict surfaced |
| Delete | item remains until authoritative success |
| Export | no false download; actual content type |
| Clear/purge | rows preserved on failure; scope enforced |
| Stream | interruption not completion |
| Cancel | request vs confirmed terminal state |
| Asset | text survives missing bytes/metadata |

## 5. Rendering corpus
Each supported type/version; unknown type; malformed/oversized payload; partial/streaming/error; mixed/long messages; missing/forbidden asset; unsafe HTML/SVG/URL; chart/table accessibility; narrow viewport; Devanagari/mixed script; reload/replay. Use deterministic fixtures/screenshots and version the corpus.

## 6. AI quality
Cases: answerable, unanswerable, conflicting, stale, metadata-only, wrong-scope, prompt injection, fabricated citation, ambiguous intent, tool failure, partial execution. Measure claim support, citation resolution, source relevance, abstention, factual correctness, completeness and action success separately. Automated graders are signals, not ground truth.

## 7. Security and privacy
Test XSS, unsafe links, upload validation, asset authz, SSRF controls when fetching URLs, injection, tool least privilege, CSRF, account switching, private-cache leakage, export/deletion and telemetry redaction.

## 8. Performance
Define method before threshold: cold/warm load, route transition, first useful text/block, large message/history, chart/table-heavy render, stream update rate, interaction latency, mobile device and network profile. Measure before adding virtualization, caching or dependencies. Avoid ungrounded 60fps/100% claims.

## 9. Evidence packet
Branch, start/final SHA, changed files, frontend/backend revisions, flags, environment, principal/scope, exact commands/exit codes, tests, screenshots/traces, cleanup verification, limitations and reported/verified/accepted classification.

## 10. Release
Green build is necessary, not sufficient. Release scope needs mandatory journeys, authz, rendering, accessibility, security and performance evidence. External blockers remain explicit.

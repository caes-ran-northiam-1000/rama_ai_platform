# ADR-02 — Browser engine and browsing architecture

**Status:** Proposed (direction validated; engine selection needs prototype)
**Date:** 2026-11-26 · **Baseline:** main @ 8cbb039

## 1. Context
V5 needs a browser surface (visible browsing, page capture, live-web intake).
Must NOT be conflated with: (a) the visible browser UI surface, (b) backend
page fetcher/extractor, (c) OWIS remote search orchestration — four distinct
capabilities.

## 2. Current implementation (verified)
- `routers/v4_owis.py` — `OwisSearchBody`, `SearchOrchestrator`,
  `_record_search`, `_monitor_search_fn`, `owis_searches` — remote/web
  *search* orchestration (flag `owis_v1`), NOT page rendering/fetching.
- `sydney/core_rag/` + `rag/parsers.py` — document parsing only; no live web.
- `knowledge/connectors.py` — `http_url` connector exists (fetch+index),
  `webhook_out` placeholder; no JS rendering, no session state.
- No headless-browser dependency in `pyproject.toml`/requirements.
- Frontend: no browser surface; `RelatedSourcesDrawer` shows sources only.

## 3. V5 requirements
Browser engine for research intake, source snapshots, session persistence,
SSRF/site-access boundaries, untrusted-content handling.

## 4. Recommended decision
**Embed an established automation runtime — Playwright (Python) with CDP —
behind a dedicated `browser_session` service.** Do NOT build an engine.
Isolate sessions per user/workspace, enforce egress policy (SSRF blocklist,
per-site consent), snapshot via accessibility/DOM extraction → existing
`rag/parsers` pipeline for indexing.

## 5. Alternatives
- **A. Build custom engine:** rejected — years of work, security risk.
- **B. Pure HTTP fetch (httpx+trafilatura):** keep as *fast path* for static
  pages; insufficient for JS-heavy/interactive sources — complementary, not
  replacement.
- **C. Playwright/CDP (chosen):** proven, Python-native, stealth/session
  control, MIT license.

## 6. Trade-offs
+ Real browsing fidelity; + reuses ingest pipeline for snapshots;
− heavy dependency (~300MB browsers); − session isolation + egress policy
  must be engineered carefully; − ToS/robots compliance is our responsibility.

## 7. Security/migration/compat
- SSRF: deny private IP ranges, link-local, metadata endpoints; per-session
  egress allowlist; DNS-rebinding checks.
- Untrusted DOM → sanitize before LLM context (treat as hostile input).
- Cookie/session state encrypted at rest, user-scoped, TTL'd.
- No impact on V4 paths — fully additive behind `browser_v1` flag.

## 8. Dependencies & sequence
Depends on: ADR-03 (provider gateway for fetch-policy), ADR-05 (session
store). Sequence: (1) spike: playwright fetch→parse→index roundtrip;
(2) session service + egress policy; (3) UI surface (Phase 2);
(4) OWIS integration (Phase 3+).

## 9. Acceptance criteria
- Spike: fetch 20 diverse sites → parse → searchable chunks, <30s p95.
- Security tests: SSRF blocklist, redirect-to-private-IP, cookie isolation,
  malicious-page containment.
- Flag-off = zero behavior change; rollback = disable flag.

## 10. Status
**Proposed — direction validated; engine prototype required before commit.**

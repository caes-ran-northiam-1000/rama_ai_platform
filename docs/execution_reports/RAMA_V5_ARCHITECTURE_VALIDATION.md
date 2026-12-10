# RAMA V5 — Architecture Validation Report

**Task 001 deliverable A** · Baseline: `main @ 8cbb039` · Tag: `v4-stable-adelaide`
Date: 2026-11-26 · Verified by direct code inspection (not doc inference)

## 1. Verified repository state
- Git: `main = 8cbb039`, clean tree, pushed `rama002`. `cathey_500` == main.
- `web_workbench_v2/` **deleted** (commit 8cbb039) — webapp_1 is sole surface.
- Backend: `rama-platform/backend/rama_server` FastAPI :8798 (launchd live).
- Frontend: `rama-platform/frontend` React 19 + Vite PWA.
- Tests: ~605 backend tests green in CI (verified on `a5063da`-era runs;
  route-inventory gate + e2e-v4 job green).
- Data: ~20 service-owned sqlite DBs + embedding shards + feedback TSV.

## 2. Phase 0 map validation
`phase_0_implementation_map.txt` (commit 784192f) — **validated, still accurate**.
No drift since: no commits touched retrieval/identity/jobs between 784192f
and 8cbb039 except webapp_2 deletion (map already noted it as scaffold).

## 3. Capability inventory (verified dispositions)

### EXISTS + TESTED (reuse, do not rebuild)
| Capability | Evidence |
|---|---|
| Session auth + CSRF + recovery | `routers/auth.py`, `legacy/accounts.py`, `security.py` |
| Hybrid retrieval BM25+vector | `rag/index.py`, `rag/embeddings.py` (per-collection shards) |
| Answer pipeline plan→retrieve→gate→stream→verify | `rag/pipeline.py` |
| Sydney core_rag (RRF, rerank, citations, conflicts, eval) | `sydney/core_rag/*` |
| Sandboxed document parsing | `rag/parsers.py` (child-process, timeout, 5M char cap) |
| Durable jobs runtime (17 kinds) | `sydney/jobs_runtime.py`, `platform_hardening/sydney_jobs.py` |
| Provider secrets vault | `v4/secrets.py` (secret_ref, no plaintext) |
| V4 modules (21): missions/agents/owis/research/graph/collab/evidence/temporal/repro/lang/automation/plugins/portability/governance/studio/learning/analysis/memory/providers | `v4/*` |
| Feature flags (config sections + DEFAULT_FLAGS) | `sydney/integration.py`, `v4/http.py` |
| Observability | `observability.py` (JSON logs, metrics middleware, token ledger) |
| Knowledge connectors | `knowledge/connectors.py` + `/api/v3/knowledge/connectors*` |
| Feedback store + trusted-feedback sync | `feedback.py`, `rag/ingest.py:sync_trusted_feedback` |
| Backup/restore + launchd ops | `scripts/backup_restore.py`, `deploy/launchd/*` |
| Portability export/import | `v4/portability` + job kinds |

### PARTIAL (extend, don't replace)
- Provider layer: `llm/manager` + `v4/providers` + connectors — 3 systems,
  no unified gateway (→ ADR-03)
- Jobs runtime: no lease/reaper/idempotency/checkpoint (→ ADR-06)
- Migrations: additive but no transactional runner (→ ADR-05)
- Knowledge graph: module exists, population state unverified
- Embed coverage: backfill was running; needs re-measurement (P0-1)
- Agent isolation: in-process only (audit residual → Phase 5)

### GENUINE GAPS (new build required)
- **Universal product shell** — adaptive right workspace, unified composer
  (Default/Think modes), shared resource identity, retractable nav — ABSENT
- **Resource URN scheme** — absent (→ ADR-04)
- **Shelf Notes** — spec only, no implementation
- **Browser engine/surface** — absent (OWIS = search orchestration only) (→ ADR-02)
- **Federated identity** — absent (→ ADR-01 sub-decision)
- **Structured renderer v2** — absent (markdown+citations only today)
- **FlagRegistry** — pattern exists, typed registry absent (→ ADR-07)
- **Storage manifest + migration runner** — absent (→ ADR-05)

## 4. Risks
1. **Scope illusion** — V5 doc is 8500 lines; without this map it's easy to
   "build" what exists. Mitigation: every WP below cites reuse-first.
2. **Admin config shadowing** — `main_configs/admin/config.json` deep-merges
   over root; flag/config changes must go in BOTH or verify effective value.
3. **Audit residuals** — in-process agent isolation, no transactional
   migrations, cross-process SQLite stress untested. Tracked, not blockers.
4. **Embed coverage** — retrieval quality claims gated on backfill eval (P0-1).

## 5. Findings with paths/symbols
- Auth canonical: `legacy/accounts.py::AccountStore`, `routers/auth.py`
- Retrieval: `rag/index.py::KnowledgeIndex`, `rag/pipeline.py::AnswerRequest`
- Sydney: `sydney/core_rag/sydney_{retrieval,query,reranker,quality,citations,conflicts,eval}.py`
- Jobs: `sydney/jobs_runtime.py::SydneyJobRuntime`, `_v4_handlers`
- Flags: `sydney/integration.py::DEFAULT_FLAGS`, `v4/http.py::v4_flags`
- Secrets: `v4/secrets.py` (secret_ref resolution)
- Frontend shell today: `frontend/src/App.tsx`, `components/`, `lib/api.ts`, `lib/v4Api.ts`

## 6. Phase 0 map deltas since production
- `web_workbench_v2` removed → Q-03 resolved (webapp_1 only)
- Feedback migrated → `data/feedback/feedback.tsv` live (12 rows, 9 trusted)
- Atlas `/api/v4/atlas/*` patch applied+verified then **reverted** (uncommitted)
  — no atlas endpoints on main

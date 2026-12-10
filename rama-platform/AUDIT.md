# Rama — Examination, Correction, Redesign and Expansion Audit

Scope: the original `webapp/` (about 4,700-line `server.py`, `routes_extra.py`, `config_resolver.py`, `communication.py`, `accounts.py`, `email_delivery.py`, static UI), the partial `rama_slm/` package, `config.json`, `pyproject.toml`, tests, and `rama_data_room/` sample data.

Targets set by you: deployment on a network / multiple machines, a React front end, all six expansions (multi-user remote access, better RAG, PDF/DOCX ingestion, model-evaluation dashboards, API access, mobile/PWA polish), Python 3.14, and mobile + macOS + Windows clients.

Defaults applied where you didn't decide: a severity-ranked Markdown report, rebuilt code, backward compatibility with legacy data, minimal new dependencies.

---

## 1. Summary

The original app is a careful single-user desktop tool. It hashes passwords with scrypt, hashes session tokens, fails closed on CSRF, sets a strict CSP and sandboxes document parsing in a subprocess. It is not safe to put on a network as it stands. There are two broad problems:

1. Some security checks assume localhost and break or can be bypassed once other machines can connect. Examples: `Host`-header trust, no TLS, no Secure cookies, and any member being able to change global model state.
2. Several code paths crash or fail silently because modules referenced in the code are missing from the tree, and dependencies are undeclared.

The deliverables:

- **`legacy-fixes/`**: a patch for the original tree covering the critical and high bugs that can be fixed in place. It raises the original test suite from 48 to 78 passing tests, with no new failures.
- **`rama-platform` v2**: a rebuilt FastAPI (Python 3.14) + React 19 PWA platform designed for multi-user network deployment. It reads all legacy data in place.

---

## 2. Findings by severity

### Critical: exploitable once the app is reachable from another machine

| # | Finding | Location | Status |
|---|---------|----------|--------|
| C1 | `/api/browse` gates filesystem listing on the client-supplied `Host` header. Any LAN client sending `Host: localhost` passes the check. | `routes_extra.py:429-448` | Patched (peer-IP check); v2 has no browse endpoint |
| C1b | The same endpoint's containment test `str(target).startswith(str(root)+"/")` always fails on Windows (backslashes), which breaks the feature there. | `routes_extra.py` | Patched (`Path.is_relative_to`) |
| C2 | The server binds to `127.0.0.1` and `main()` refuses other hosts. There is no TLS option and no `Secure` cookie flag, so moving it to a network would send passwords and session cookies in cleartext. | `server.py:4650-4654` | v2: TLS via Caddy or uvicorn (`RAMA_TLS_CERT/KEY`), automatic `Secure` cookies, Host allowlist |
| C3 | Any authenticated member can load, unload or connect the global model, which affects every user. `/api/backend/connect` blocks a handler thread for up to 110 s, so a few requests exhaust the server (DoS). | `server.py:3135`, `_rt_9` | v2: model changes need the admin role; health probes are async with timeouts; generation has a concurrency semaphore |
| C4 | The OpenAI-compatible API accepts the browser session token as a Bearer token. There are no scoped or revocable API keys, so a leaked key equals a fully hijacked account. | `server.py` OpenAI routes | v2: hashed `rk_…` keys with scopes `chat`, `knowledge:read`, `knowledge:write`, `admin`; per-key revocation and last-used time |
| C5 | Guest mutations are protected only by an `Origin` comparison, and loopback names are whitelisted. | `server.py:4192` | v2: guest chat is off by default, read-only and rate-limited |
| C6 | There is no per-IP login throttling, so the login form can be brute-forced over the network. | auth handlers | v2: per-IP sliding-window limiter on login and register (`RAMA_LOGIN_RATE`), on top of AccountStore's own lockout; password change is throttled too |

### High: crashes, data loss or broken features

| # | Finding | Location | Status |
|---|---------|----------|--------|
| H1 | `_ALLOWED_RET_KEYS` is used but never defined, which raises a `NameError` whenever user retrieval settings are present. | `config_resolver.py:64` | Patched |
| H2 | Hard imports of missing modules: `rama_slm.engines.input_processor`, `rama_slm.model.{inference_engine, ollama, manager, engines, engine_router, registry, discovery, detector}`, `model_interface`, `data_room`. | `communication.py:9`, `server.py` | Patched (`communication.py`); v2 has a self-contained backend package |
| H3 | Undeclared dependencies: `cryptography`, `psutil`, `numpy`, `llama_cpp`, `ebooklib`, `bs4`, `resend`. Fresh installs fail at import time. | `pyproject.toml` | Patched; v2 declares core deps plus extras |
| H4 | Feedback TSV rotation at 50 MB moves the file aside, including trusted corrections the retriever relies on, and does it outside the write lock (race). | `server.py:2642` | v2: no size rotation; appends and `master_rating` rewrites happen atomically under a lock |
| H5 | Feedback tags are written comma-joined while the docs say JSON. Newlines in answers are flattened, so the original text can't be recovered. | feedback writer | v2 writes JSON tags and escapes `\n`/`\t`, and reads both the old and new formats |
| H6 | Every registrant gets `email_verification_required=1`. Without an email provider, new users can never log in. | `accounts.py:556` | v2: verification only when `RAMA_REQUIRE_EMAIL_VERIFICATION=true` |
| H7 | `email_delivery.py` claims to be "stdlib only" but imports `resend`. It swallows provider errors, and the expiry text in mails doesn't match the real token TTL. | `email_delivery.py`, `verification_delivery.py` | v2: rewritten on stdlib `urllib` (no SDK needed), raises `EmailDeliveryError` instead of masking it, and uses one consistent expiry wording |
| H8 | `config.json` contains an absolute personal path (`/Users/northiamran/...`) and points `knowledge_store` to a directory that doesn't exist. The data is actually in `knowledge_source`. | `config.json:64` | Patched; v2 falls back automatically |
| H9 | The trust endpoint logs `feedback_trusted` for every value, including untrust and reject, so the audit log is wrong. `AccountStore.record_feedback_trust_action` already maps the values correctly but isn't called. | `server.py:4543` | v2 calls it, which logs `feedback_trusted`, `feedback_excluded` or `feedback_unverified` |
| H10 | Legacy `/api/admin/feedback` depends on the missing `rama_slm.data.feedback` and silently returns `[]`. Admins see no feedback. | `server.py` | v2 reads the 17-column TSV directly |
| H11 | The sample TSV has misaligned, CSV-quoted rows. | `feedback_default.tsv` | v2 keeps the 3 malformed rows verbatim (flagged `malformed`) rather than dropping them |

### Medium: maintainability, scale, hardening

| # | Finding | Status |
|---|---------|--------|
| M1 | 4,700-line `server.py` with `_rt_N` lambda-table dispatch; about 270 unused variables (ruff F841). | v2: 10 small routers with typed request models |
| M2 | Bare and broad `except:` blocks hide failures. | v2: specific exceptions plus logging; ruff clean |
| M3 | `rglob` scans run on the request thread. | v2: indexed SQLite; ingestion runs in a background worker |
| M4 | In-process session cache and job dictionaries make it impossible to run more than one instance or survive a restart. | v2: sessions, jobs and documents live in SQLite (WAL) |
| M5 | `innerHTML` is used to render model output in the static UI. | v2: React + `react-markdown` + `rehype-sanitize` |
| M6 | No throttle on password change. | v2: 5 attempts per 15 min; a change also revokes the user's API keys |

### Positives kept

scrypt password hashing, hashed session tokens, fail-closed CSRF, strict CSP, subprocess-sandboxed parsers, the legacy `AccountStore` schema. v2 reuses `AccountStore` directly, so existing accounts keep working.

---

## 3. Architecture of v2

```
 Phones / Macs / Windows PCs (browser or installed PWA)      Scripts / OpenAI SDK
                 │  HTTPS                                           │ Bearer rk_…
                 ▼                                                  ▼
        Caddy (auto TLS, SSE flush)  ─or─  uvicorn TLS (RAMA_TLS_CERT/KEY)
                 │
        FastAPI app  (rama_server)
        ├─ security: Host allowlist, CSRF, CSP, rate limits, scoped keys, admin key
        ├─ routers: auth · account · chat (SSE) · knowledge · feedback · models · eval · admin · openai /v1 · system
        ├─ llm/: echo · ollama · openai-compatible · llamacpp (GGUF) · transformers   ← SSRF host allowlist
        ├─ rag/: parsers (PDF, DOCX, MD, TXT, HTML, EPUB, XLSX, JSONL) → chunker → hybrid BM25 (FTS5) + vectors → RRF
        └─ storage
            ├─ users/                         (legacy AccountStore, unchanged)
            ├─ rama_data_room/                (legacy knowledge JSONL + feedback TSV, read in place)
            ├─ data/platform.sqlite3          (sessions, API keys, conversations, eval runs, audit)
            └─ data/knowledge.sqlite3         (collections, documents, chunks, embeddings)
```

Design choices:

- **One server, many clients.** The React PWA covers iOS, Android, macOS and Windows from one codebase. A native app would add maintenance without adding capability.
- **Role model.** `member` users chat, manage their own collections and API keys. `admin` users also control models, evaluation and global knowledge. Sensitive admin actions (users, feedback trust, recovery, audit) also need the `X-Rama-Admin-Key` header. The UI keeps that key in memory only.
- **Model backends are pluggable.** Remote hosts must be on `allowed_model_hosts` (SSRF defence). Echo is the fallback when no model is configured, so the UI always runs.
- **RAG improvements.** Token-aware chunking with overlap, FTS5 BM25 with a relevance gate, optional embeddings, reciprocal-rank fusion, a synced "Trusted feedback" collection built from admin-approved corrections, and per-answer citations with a source viewer.

## 4. Expansions delivered

| Requested | Delivered |
|-----------|-----------|
| Multi-user remote access | Registration (the first account becomes admin), sessions list and revoke, recovery workflow with admin approval, export and delete account, LAN/TLS deployment |
| RAG improvements | Hybrid retrieval + RRF, collections, depth control, citations, trusted-correction collection, embedding rebuild |
| PDF/DOCX ingestion | PDF, DOCX, MD, TXT, HTML, CSV/TSV, JSON/JSONL, plus EPUB and XLSX via extras; binary formats parsed in a child process; background jobs with status polling |
| Model evaluation dashboards | Retrieval benchmark (precision, recall, MRR, hit rate, nDCG), answer benchmark, run history with charts |
| API access | OpenAI-compatible `/v1/models`, `/v1/chat/completions` (stream + non-stream), `/v1/embeddings`; scoped keys |
| Mobile/PWA polish | Installable manifest, offline shell, safe-area insets, mobile drawers, tested at 375 px |

## 5. Verification

- Backend: 32 pytest tests pass on Python 3.14. They cover auth and security, API keys and OpenAI, chat and knowledge (including the legacy knowledge path), and admin, feedback and eval (including default-profile startup). `ruff check` is clean.
- Frontend: `npm run build` passes, with code-split pages.
- End-to-end browser QA at desktop and 375 px, with no console errors: first-run registration → login → streaming answer with citation → source dialog → correction feedback → collection create → MD/DOCX upload reaching Ready → search → admin key bootstrap → users and legacy feedback rows → models, eval and settings.
- The wheel builds and installs into a clean 3.14 venv.
- Not tested: Docker images (Docker isn't available in the build sandbox). The Dockerfile, compose and Caddy files are written but should get a first run on your machine.

## 6. Recommended next steps

1. Run `rama-server check` against your real model (Ollama or GGUF) and `config.json`.
2. Before exposing the server beyond the LAN, set `RAMA_PUBLIC_URL`, `RAMA_ALLOWED_HOSTS` and TLS.
3. Back up `users/`, `rama_data_room/` and `data/` together. SQLite files are safe to copy while the server is stopped, or use `sqlite3 .backup`.

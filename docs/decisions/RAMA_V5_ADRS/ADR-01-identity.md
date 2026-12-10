# ADR-01 — Identity and authentication model

**Status:** Proposed (validated against code; federated scope needs user decision)
**Date:** 2026-11-26 · **Baseline:** main @ 8cbb039 / v4-stable-adelaide

## 1. Context
V5 requires secure platform foundations: registration, login, session lifecycle,
optional federated identity (Google/Apple), account linking — without creating a
second identity system or conflating Rama login with browser/website sessions.

## 2. Current implementation (verified)
- `rama-platform/backend/rama_server/routers/auth.py` — login/logout/me/
  verification/recovery/reset/session-management endpoints; rate-limited login.
- `rama-platform/backend/rama_server/legacy/accounts.py` — `AccountStore`:
  sqlite `users/accounts.sqlite3`, scrypt password hashing, `login_attempts`
  throttling, `sessions` table (`token_hash` sha256, `session_id`, `csrf_token`,
  `created_at/expires_at/last_seen_at/absolute_expires_at`), 5s session cache,
  idle (7d) + absolute (30d) expiry, `SESSION_COOKIE = "rama_session"` httponly.
- `rama-platform/backend/rama_server/security.py` — `Principal` resolution
  (cookie → session → CSRF check on mutations), `cookie_kwargs`, CORS policy.
- `rama-platform/backend/rama_server/settings.py` — `guest_chat`,
  `require_email_verification`, `registration_open`, rate limits, session TTLs.
- Frontend: `rama-platform/frontend/src/auth.tsx` + `src/api.ts` (csrf token
  plumbing, `X-Rama-Client: web`).

## 3. V5 requirements (master plan)
Rama identity separate from website/browser identity; server-side ownership +
workspace/project scope; supported Google/Apple or other IdP; session lifecycle.

## 4. Recommended decision
**Keep `AccountStore` + cookie-session model as canonical identity.** Add
federated login as an *optional additive provider adapter* behind the same
`Principal` contract — never a parallel user table. Email/password + recovery
remain first-class. `guest_chat` stays a flag, off by default.

## 5. Alternatives
- **A. New IdP-first identity (Keycloak/Auth0/custom OIDC):** rejected —
  duplicates working auth, adds ops burden, breaks local-first/offline story.
- **B. Token/JWT-only auth:** rejected — loses httponly-cookie XSS resistance
  and server-side revocation we already have.
- **C. Extend AccountStore (chosen):** minimal surface, proven, test-covered.

## 6. Trade-offs
+ Zero migration of existing users; + preserves audit-verified auth hardening;
− federated linking requires new `identity_links` table + email-verify gate;
− Google/Apple secrets need vault entries (v4/secrets.py pattern exists).

## 7. Security/migration/compat
- New `accounts.identity_links(provider, provider_sub, user_id, email_verified)`
  — additive table, idempotent migration.
- Federated callback must verify email ownership before linking; unverified
  IdP emails → account-claim flow, never silent merge.
- CSRF/session rules unchanged; `Principal.via` gains `"oidc"` value only.

## 8. Dependencies & sequence
Depends on: nothing (Phase 1 Workstream A first task).
Enables: orgs/visibility checks, workspace scoping, Phase 4+ sharing.
Sequence: (1) contract freeze → (2) identity_links migration → (3) provider
adapter (Google first) → (4) account settings UI → (5) tests.

## 9. Acceptance criteria
- Existing login/session/recovery tests stay green (605 baseline).
- New: OIDC roundtrip test (mock provider), linking + unverified-email claim
  test, session-invalidation-on-unlink test, CSRF regression test.
- `/api/auth/me` returns `via: "oidc"` principals identically shaped.

## 10. Status
**Proposed — validated.** Only open sub-decision: whether federated login is
committed for V5 Phase 1 or deferred (user question Q-01).

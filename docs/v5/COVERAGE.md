# V5 Monolith — Proposal & ADR Coverage Map

Ensures the five monolith steps encompass all of `RAMA_V5_COMPLETED_PROPOSAL.md` (restored at `docs/v5/`) and `docs/plans/ADRS.md`.

## Step → proposal sections

| Step | Proposal §§ |
|---|---|
| 1 | 1, 2.1, 3, 4.1–4.8, 4.15–4.18, 5.1–5.2, 5.4–5.6, 6, 7, 11, 13 |
| 2 | 2.2–2.8, 3.1–3.8, 4.5–4.10, 5.2–5.4 |
| 3 | 2.2 (Home), 2.4, 2.9–2.11, 3.3–3.5, 4.3, 4.11–4.12, 4.16 |
| 4 | 2.12–2.16, 3, 4.12–4.15, 5, 6–8 |
| 5 | 2–13 verification, §9 gates, §10 non-goals, §12 catalog, §13 standard |

## Step → §12 capability domains (20)

- **Step 1:** Application shell, Security, Privacy, Platform operations, Integrations (contract)
- **Step 2:** Home*, Chat, Projects*, Sources, Library, Research, Shelf (*knowledge side; durable workspace in Step 3)
- **Step 3:** Home cockpit, Projects durable, Missions, Agents, Activity
- **Step 4:** Compute, Engineering, Studio, Multimodal, Personalization, Integrations (impl)
- **Step 5:** verifies all 20

## Step → ADRs (10)

- **Step 1 owns:** ADR-01, 03, 04, 05, 07
- **Step 3 owns:** ADR-06, 08, 10 (10 = contract gate only)
- **Step 4 consumes:** ADR-02 (gated), 03, 09, 10
- **Step 5 verifies:** all 10

## Status note (2026-11-29)

Step 1 substantially done (canonical platform live). Step 2 ~70–80% (SSRF P0, document versions, message scope history, unified scope, cross-domain links, claim-verification UI, exact-SHA journey, negative-authz suite, provider/retention decisions open). Steps 3–5 not started.

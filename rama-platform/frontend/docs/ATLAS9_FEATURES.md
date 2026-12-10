# Atlas 9 — Great & Substantial Upgrade

Atlas 9 is built on the `atlas_studio_refined` base and adds four new workspace areas plus a platform slice, following the Atlas 9 upgrade list (Phase 1–3 highlights).

## New areas

### Studio (`✦ Studio`)
- **Research studio**: citation-coverage meter, highlight/insight/conversation stats, tag cloud with apply.
- **Knowledge graph**: SVG graph of sources, projects and deliverables (edges illustrative in preview).
- **Memory**: persistent facts, preferences, decisions and context with pin/delete.
- **Reports**: four report generators that create real artifacts into Deliverables.
- **Missions**: multi-step goals with progress tracking and completion states.

### Operations (`⚙ Operations`)
- **Workflows**: trigger/condition/action rules with run counters; notify, create-task, tag and export actions fire for real.
- **Monitors**: metric watchers with threshold statuses and a check-all sweep.
- **Agent runs**: simulated multi-step agents (plan → gather → draft → review) with live step badges.
- **Eval lab**: eval cases with run-all scoring (simulated in preview).
- **Models**: model registry with context, cost, speed and enable/disable.

### Admin (`⛨ Admin`)
- **Integrations**: five connectable services (Slack, Drive, Notion, GitHub, Calendar) as preview stubs.
- **Plugins**: three plugins with enable/disable.
- **Audit log**: severity-tagged event trail recorded automatically for workflow runs, exports, model toggles and data operations.
- **Diagnostics**: per-key localStorage usage scan with totals and workspace counters.
- **Data**: full workspace JSON export/import (all `atlas.*` keys).

### Search (`⌕ Search`)
- Global search across chats, messages, sources, deliverables, projects, tasks, decisions and risks — all in-browser.

## Platform

- New `atlas.a9` persistence slice (workflows, monitors, agents, evals, models, memories, missions, reports, audit, integrations, plugins, tags).
- Audit events recorded automatically for sensitive actions.
- All new pages inherit the base's motion system and Day/Graphite tokens.
- Existing features (chat, composer, projects, sources, exports, accessibility) are unchanged.

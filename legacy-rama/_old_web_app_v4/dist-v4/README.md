# `_old_web_app_v4/dist-v4/`

**Status:** Retained V4 legacy build; not the primary web UI.

**Purpose:** Static V4 build served at `http://127.0.0.1:8798/` by the local
Rama backend when `RAMA_FRONTEND_DIST` points here. Rama Launchpad opens this
URL only when the user selects **Old Frontends → Rama V4 — Legacy**; it does
not start a server or open the page automatically.

**API boundary:** The V4 build uses same-origin `/api` and `/v1` requests to
the backend on port `8798`. The V5 development UI at port `5173` also uses
that backend for its API.

**Repository map:** [../../README.md](../../README.md)

---

*Last updated: 2026-11-28*

# Rama Platform — canonical web frontend

This directory is the repository's **canonical V5 web frontend** and the main
Rama web experience. It is the React/Vite single-page application served with
the V5 API in [`../backend/`](../backend/README.md). The package is
currently named `atlas-thinking-workspace` in `package.json`; that package name is not a
separate production product.

The retained V4 design is a legacy frontend, available separately at
`http://127.0.0.1:8798/` when the local backend is configured to serve it. It
is listed under **Old Frontends** in Rama Launchpad as an open-only link; it
does not start or restart the backend. See
[`archive/legacy-rama/_old_web_app_v4/`](../../archive/legacy-rama/_old_web_app_v4/README.md). The V5 UI runs at
`http://localhost:5173/` and is the primary product. Its Vite development
server forwards `/api` requests to the V5 backend at
`http://127.0.0.1:8798` using `VITE_API_PROXY_TARGET`. In the local Launchpad
setup, the backend's `/` route serves the retained V4 build; V5 remains at
`http://localhost:5173/`.

## What this UI contains

The route/surface registry in `src/lib/navigation/` and `src/App.tsx` composes
the current screens, including:

- sign-in and account/admin surfaces;
- chat, streaming Markdown, and typed rich blocks;
- Sources and source preview;
- Research and mission/report links;
- Projects Workbench;
- Home, Find, Studio, Settings, Logs, and operations views.

The exact set available at runtime depends on backend routes, account
permissions, and feature flags. A design brief or disabled navigation item is
not proof that its backend contract is available.

## API and state boundaries

- `src/lib/api/client.ts`, `ramaAdapter.ts`, and `result.ts` define the typed
  client boundary and API-result handling.
- `src/lib/navigation/` owns route/surface registration.
- `src/lib/store/AppStore.tsx` provides UI state; it is not the durable
  database.
- `src/lib/rich/protocol.ts` and `components/chat/RichBlocks.tsx` consume the
  shared rich-response protocol. Do not introduce a parallel stream format or
  renderer.
- The backend owns authentication, authorization, project/tenant scope,
  documents, jobs, and durable records. Do not treat browser state as an
  authorization boundary.

## Develop and verify

```bash
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
npm run typecheck
npm run build
npx playwright test
```

`npm run test:e2e` builds the frontend before starting Playwright. E2E tests
that require the backend use the repository's isolated test server/config;
read the relevant spec before assuming a production service or model is
needed.

## Historical resources

`additional_resources/` contains design and contract material from an earlier
prototype/scaffold. Some descriptions there predate this integrated API
client. Treat it as historical guidance, not a feature inventory; verify
claims against `src/`, the backend OpenAPI/routes, flags, and tests.

---

*Last updated: 2026-11-28*

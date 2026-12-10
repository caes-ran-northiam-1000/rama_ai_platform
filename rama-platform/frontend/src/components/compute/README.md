# components/compute

V5 Compute page — reproducible dataset analysis surface.

- `ComputePage.tsx` — dataset list/profile, operation runner, result/provenance
  inspector, export. Wired to `/api/v5/compute` via `lib/compute/compute.ts`.
- `ComputePage.test.tsx` — component tests.

Backend authority: `rama-platform/backend/rama_server/routers/` compute routes;
operations run bounded/closed server-side with manifests.

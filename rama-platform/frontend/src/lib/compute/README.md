# lib/compute

Typed frontend seam for V5 Compute (`/api/v5/compute`).

- `compute.ts` — dataset list/get, schema/profile inspection,
  operation execution, run history, export. All calls return
  `ApiResult` — callers classify 404/403/network distinctly.

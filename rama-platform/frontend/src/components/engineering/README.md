# components/engineering

V5 Engineering page — repository intelligence and governed patch workflow.

- `EngineeringPage.tsx` — repo registration/selection, structure search,
  patch proposal → review → approval → bounded test → apply/reject.
  Wired via `lib/engineering/engineering.ts` to `/api/v5/eng`.
- `EngineeringPage.test.tsx` — component tests.

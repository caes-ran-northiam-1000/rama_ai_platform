# components/missions

V5 Missions page — durable mission lifecycle surface.

- `MissionsPage.tsx` — mission list/create/inspect, scope editing,
  run/pause/cancel, approval handoffs, progress + evidence.
  Wired via `lib/missions/missions.ts` to `api.missions.*`
  (`/api/v5/missions`, `/api/v3` mission routes).
- `HandoffReview.tsx` + test — approval/handoff decision UI.

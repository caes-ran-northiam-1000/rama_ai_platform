# Near-Future Capability Register

**Planning register only.** Nothing here authorizes implementation. The active Master Build Prompt remains the sole implementation authority.

## Roadmap-aligned
| Capability | Roadmap home | Gate |
|---|---|---|
| Rich code/math/table/chart/diagram/image/document rendering | RG-R | Versioned contract, secure renderer, corpus |
| Streaming excellence/replay | RG-R R3 | Backend event IDs/replay/dedup/auth |
| Why-this-answer and citation fidelity | RG-Q | Real source/action and claim-support evidence |
| Editable artifacts/change tracking | RG-Q + FE-07 | Backend versions, permissions, lineage |
| Dry-run/confirmation/undo | RG-Q + FE-01/06 | Real preview and reversible-operation contract |
| Recurring missions | FE-01 | Reuse existing mission progression; no second scheduler |
| Project-scoped sources/notes/missions | FE-05/FE-01 | Real project/domain contracts |
| Tool/plugin registry | RG-Q | Reuse one runtime and real permissions |
| Low-bandwidth/PWA/offline | FE-08/RG-Q | Explicit offline policy; no private API cache |

## Candidate enhancements
| Candidate | Value | Required discovery |
|---|---|---|
| One-click block conversion | Reuse content in another form | Typed source/target schemas, preserve provenance/data |
| Explain-this-block | Contextual explanation | Selection context and safe prompt boundary |
| OCR/image annotation | Understand scans/screenshots | Intake/OCR contract, coordinates, privacy/retention |
| Side-by-side answer/branch comparison | Compare alternatives | Stable answer/branch identity and persistence |
| Output templates | Reusable report formats | Ownership/versioning and safe variables |
| Workflow recipes | Repeat multi-step work | Existing orchestration, parameter schema, permissions |
| Sharing/collaboration | Controlled sharing | ACL, expiry, revocation, roles and audit |
| Cost/usage transparency | Understand consumption | Authoritative usage events, units/time window |
| Audit/export/deletion | User control | Backend policy and completion evidence |
| Push notifications | Mission updates | Existing notification service, consent and revocation |

## Explicit exclusions and constraints
Video/audio playback, recording and generation remain out of scope. No second scheduler/runtime/worker/queue/asset store; no frontend-only durable memory/recipe/collaboration; no share links without ACL; no arbitrary privileged remote fetch; no code execution in app origin; no fabricated progress/health/cost/verification.

## Promotion gate
Before proposing a work package: user outcome measurable; existing code searched; owning service/state identified; API/auth/scope/failure/lifecycle documented; privacy/security reviewed; dependencies/cost/operations known; smallest vertical slice and rollback defined; acceptance evidence measurable; MA explicitly prioritizes.

Status: Proposed / Discovery needed / Contract blocked / Ready for MA prioritization / Deferred / Rejected.

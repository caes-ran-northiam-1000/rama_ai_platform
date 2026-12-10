# 02 — Frontend React and State

Build in the canonical V5 app without parallel state or API architectures.

## 1. Discover first
Inspect route/surface registry and shell; trace current state owner; inspect API adapter/domain seams; confirm installed versions/scripts; search consumers before extracting store methods. Never target frozen V4 or recreate removed scaffolds.

## 2. Thin view and explicit states
~~~tsx
type LoadState<T> =
  | { kind: "loading" }
  | { kind: "empty" }
  | { kind: "success"; data: T }
  | { kind: "refreshing"; data: T }
  | { kind: "error"; message: string };

function ExamplePanel() {
  const [state, setState] = useState<LoadState<Item[]>>({ kind: "loading" });
  // Load through the existing domain seam; inspect ApiResult.ok.
  return <ExampleView state={state} />;
}
~~~
Illustrates state semantics, not a request for a new state library.

## 3. Request race protection
~~~ts
let requestVersion = 0;
async function loadSelected(id: string) {
  const version = ++requestVersion;
  const result = await domain.get(id);
  if (version !== requestVersion) return;
  applyResult(result);
}
function invalidatePendingLoads() { requestVersion += 1; }
~~~
Prefer AbortController where supported. A sequence guard prevents stale UI commits; it does not cancel backend work or implement replay.

## 4. URL and view state
URL is authoritative for navigable surfaces/deep-linked identity. Local storage may migrate preferences but must not override explicit URL. Recover malformed/inaccessible IDs safely. Test back/forward and aliases.

## 5. Read and mutation behavior
Distinguish loading, empty success, data, refreshing, forbidden, unavailable, unsupported and transient error. Never turn failed reads into empty arrays.

For mutations: validate; preview if supported; confirm consequential actions; submit through canonical client; prevent duplicates; reconcile after authoritative response; preserve input on failure. Optimistic UI requires reliable rollback and acceptable consequences.

## 6. Account/scope changes
Invalidate pending requests, clear principal-scoped state, apply draft-retention policy, prevent stale requests repopulating old account data, and load only after new session resolution. Hiding a component is not access control.

## 7. Forms and composer
Respect IME composition; preserve text/attachments on recoverable failure; keep shortcuts out of editable controls; provide labels/validation; announce milestones rather than every token. Stop means cancellation requested until backend confirmation.

## 8. Streaming
Use existing stream adapter and rich reducer. Keep accumulators operation-scoped; preserve block IDs/message identity; do not build another SSE client, retry loop or event vocabulary. Batch presentation updates only after measurement and never delay terminal/error events.

## 9. Acceptance
Route/history; loading/empty/partial/forbidden/error/success; responsive/keyboard; stale request/account-switch protection; authoritative mutation reconciliation; accessibility; focused real-backend tests; no duplicate API/state abstraction.

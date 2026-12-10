# 10 — Deep Recipe: Frontend Domain Boundary and Reconciliation

**Status:** repository-adapted teaching recipe. Current ApiResult, conversations and activityLog files are the source anchors. Recheck current shapes before copying.

## 1. Desired shape

~~~text
Component / AppStore → domain seam → canonical api client
 → FastAPI contract → durable backend owner
~~~

The seam classifies transport outcomes. It does not own UI state, cache, authorization or persistence.

## 2. Typed result consumption

The current frontend uses ApiResult with success value or explicit failure kind/message. A caller must inspect the discriminant because callApi resolves failures as values.

~~~ts
type ApiResult<T> =
  | { ok: true; value: T }
  | { ok: false; kind: ApiErrorKind; message: string };

async function loadActivity() {
  const result = await activityLog.list();
  if (!result.ok) {
    setActivityState(previous =>
      previous.kind === "success"
        ? { kind: "stale", rows: previous.rows, error: result }
        : { kind: "error", error: result }
    );
    return;
  }
  setActivityState(
    result.value.length
      ? { kind: "success", rows: result.value }
      : { kind: "empty" }
  );
}
~~~

Use current AppStore/view conventions rather than creating a new state framework.

## 3. Read reconciliation

~~~ts
type CollectionState<T> =
  | { kind: "loading" }
  | { kind: "empty" }
  | { kind: "ready"; value: T }
  | { kind: "refreshing"; value: T }
  | { kind: "stale"; value: T; error: ApiResult<never> }
  | { kind: "failed"; error: ApiResult<never> };
~~~

A failed refresh should not erase last known-good data. Stale data plus refresh error is distinct from empty successful result.

## 4. Mutation reconciliation

~~~ts
async function clearOwnLogs() {
  setClearState({ kind: "submitting" });
  const result = await activityLog.clear();
  if (!result.ok) {
    setClearState({ kind: "failed", error: result });
    return; // Existing rows remain visible.
  }
  setClearState({ kind: "completed", removed: result.value.removed });
  const refreshed = await activityLog.list();
  if (refreshed.ok) setRows(refreshed.value);
  else setRefreshState({ kind: "unavailable" });
}
~~~

A refresh failure must not rewrite a successful mutation as failed. Confirm the current activityLog return type before adapting.

## 5. Request race protection

~~~ts
let sequence = 0;
async function openConversation(threadId: string) {
  const mine = ++sequence;
  const result = await conversations.messages(threadId);
  if (mine !== sequence) return;
  if (!result.ok) {
    handleConversationReadFailure(result);
    return;
  }
  setMessages(result.value);
}
function abandonPendingRead() { sequence += 1; }
~~~

This prevents stale UI commits; it does not cancel backend work or implement replay.

## 6. Browser proof

~~~ts
test("failed clear preserves visible activity", async ({ page }) => {
  await signInAsMember(page);
  await openLogs(page);
  await expect(page.getByTestId("activity-row").first()).toBeVisible();
  await page.route("**/api/logs?scope=own", route =>
    route.fulfill({ status: 500, body: "temporary failure" })
  );
  await page.getByRole("button", { name: /clear my activity/i }).click();
  await expect(page.getByTestId("activity-row").first()).toBeVisible();
  await expect(page.getByRole("alert")).toContainText(/could not/i);
});
~~~

Selectors/helpers are examples; match the actual UI. Use the existing Playwright setup.

## 7. Review checklist

- Thin typed seam; canonical auth/CSRF client.
- Caller inspects ApiResult.ok.
- Empty distinct from failure.
- Read failure preserves prior data.
- Mutation failure preserves visible state.
- Success only after authoritative response.
- Refresh failure distinct from mutation failure.
- Account/scope changes reject stale commits.
- Browser test proves the user-visible invariant.

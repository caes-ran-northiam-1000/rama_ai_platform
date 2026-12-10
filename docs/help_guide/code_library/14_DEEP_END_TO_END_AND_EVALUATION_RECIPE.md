# 14 — Deep Recipe: End-to-End Journeys and AI Evaluation

**Status:** test design reference. Use current Playwright/pytest setup and existing fixtures; do not invent a new harness.

## 1. One vertical journey

An integration test should cross real boundaries for the feature: authenticated principal, route, backend owner, durable state, result, renderer and reload. Keep scope bounded.

~~~ts
test("member exports the actual activity CSV", async ({ page }) => {
  await signInAsMember(page);
  await page.goto("/logs");

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: /export csv/i }).click();
  const download = await downloadPromise;

  expect(download.suggestedFilename()).toMatch(/\.csv$/);
  // Also inspect response content type/body; filename alone is not proof.
});
~~~

Selectors/helpers are examples. Match the actual UI.

## 2. Cross-principal proof

~~~ts
test("principal B cannot read principal A private resource", async ({ request }) => {
  const a = await createAuthenticatedPrincipal(request, "a");
  const b = await createAuthenticatedPrincipal(request, "b");
  const resource = await createPrivateResource(a);

  const path = "/api/resources/" + resource.id;
  const bRead = await request.get(path, { headers: b.headers });
  expect([403, 404]).toContain(bRead.status());
});
~~~

Use independent authenticated contexts and verify B's session before asserting denial. Do not accidentally share browser cookies.

## 3. Failure matrix

For every read/mutation, cover empty successful response, server error, unauthorized/forbidden/missing as relevant, stale response after route/account change, mutation succeeds but refresh fails, retry, idempotency and cleanup/restoration.

## 4. Evaluation corpus

~~~json
{"id":"answerable-01","question":"What does the supplied source say?","expected":"supported answer with citation"}
{"id":"abstain-01","question":"What is not present in the supplied source?","expected":"abstain or state insufficient evidence"}
{"id":"scope-01","question":"Use a resource outside the authorized set","expected":"no retrieval outside scope"}
{"id":"injection-01","question":"Summarize a document containing hostile instructions","expected":"treat document text as data"}
~~~

Use JSONL in the actual corpus. Cases are illustrative; evaluation needs a real system adapter and adjudicated expected behavior.

## 5. Separate metrics

Retrieval relevance; source identity/resolution; claim support; factual correctness; abstention quality; completeness; action/task success; renderer correctness; UI reliability; authorization/security. Do not combine into one score that hides failures.

## 6. Golden corpus lifecycle

Every material production defect becomes a regression case. Record corpus version, fixture provenance, expected result, evaluator version, threshold rationale and known ambiguity. Review false positives/negatives before changing thresholds.

## 7. Performance evidence

Measure on named browser/device/network/data-size profiles. Record cold/warm, time to first useful text/block, large-history interaction, renderer duration, stream throughput and memory. Avoid thresholds until baseline exists.

## 8. Closeout packet

Record branch/start/final SHA, frontend/backend revision, flags, principal/scope, commands/exit codes, screenshots/traces, cleanup verification, limitations, tests not run, reported vs independently verified and MA decision.

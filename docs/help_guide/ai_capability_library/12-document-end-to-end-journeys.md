# Document E2E journeys

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
Two-tab sync, idempotent retries, stale suggestion and cross-principal tests.

## Rama integration review
Adapt to canonical V5 routes and CSRF. Use isolated fixtures; never weaken assertions. Test real FastAPI plus production frontend.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
2. Playwright journeys: two-tab sync, idempotency, stale accept

The stale-accept case needs a suggestion without calling an LLM. This env-gated seeding endpoint is the ADR-009 pattern. It must never exist in production.

python
# router.py, mounted only when the test harness sets the flag
import os
if os.environ.get("RAMA_TEST_ENDPOINTS") == "1":
    class SeedIn(BaseModel):
        block_id: str
        text: str
        base_rev: int

    @router.post("/api/v5/test/docs/{doc_id}/suggest", status_code=201)
    def _seed_suggestion(doc_id: str, body: SeedIn, user: User = Depends(current_user)):
        from .model import Replace
        from .service import store_suggestion
        ops = [Replace(op="replace", id=body.block_id, text=body.text, base_rev=body.base_rev)]
        return {"id": store_suggestion(doc_id, user.id, ops, author="rama", rationale="seed")}
ts
// e2e/docs.spec.ts   ⚠ adapt fixtures, the CSRF header on request calls, and the route that opens a doc
import { test, expect } from './fixtures'
import type { APIRequestContext } from '@playwright/test'

async function makeDoc(request: APIRequestContext, text: string) {
  const { id } = await (await request.post('/api/v5/docs', { data: { title: 'E2E doc' } })).json()
  const ops = [{ op: 'insert', block: { id: 'b1', type: 'paragraph', text, author: 'user', rev: 0 }, after: null }]
  expect((await request.post(`/api/v5/docs/${id}/ops`, { data: { ops } })).ok()).toBeTruthy()
  return id as string
}

test('an edit in one tab appears in another', async ({ context, page }) => {
  const id = await makeDoc(page.request, 'start')
  const other = await context.newPage()
  await page.goto(`/studio/${id}`); await other.goto(`/studio/${id}`)
  const box = page.getByRole('textbox', { name: /paragraph by/ })
  await box.fill('Hello from tab A')
  await box.blur()
  await expect(other.getByText('Hello from tab A')).toBeVisible()
})

test('a retried batch with the same idempotency key applies once', async ({ page }) => {
  const id = await makeDoc(page.request, 'x')
  const doc = await (await page.request.get(`/api/v5/docs/${id}`)).json()
  const body = { ops: [{ op: 'replace', id: 'b1', text: 'y', base_rev: doc.blocks[0].rev }], idem_key: 'k-1' }
  const a = await (await page.request.post(`/api/v5/docs/${id}/ops`, { data: body })).json()
  const b = await (await page.request.post(`/api/v5/docs/${id}/ops`, { data: body })).json()
  expect(b.version).toBe(a.version)
})

test('accepting a stale suggestion returns 409 and changes nothing', async ({ page }) => {
  const id = await makeDoc(page.request, 'original')
  const doc = await (await page.request.get(`/api/v5/docs/${id}`)).json()
  const rev = doc.blocks[0].rev
  const sug = await (await page.request.post(`/api/v5/test/docs/${id}/suggest`,
    { data: { block_id: 'b1', text: 'AI text', base_rev: rev } })).json()
  await page.request.post(`/api/v5/docs/${id}/ops`,
    { data: { ops: [{ op: 'replace', id: 'b1', text: 'human text', base_rev: rev }] } })
  const res = await page.request.post(`/api/v5/docs/${id}/suggestions/${sug.id}/accept`)
  expect(res.status()).toBe(409)
  expect((await res.json()).error.code).toBe('conflict')
  const after = await (await page.request.get(`/api/v5/docs/${id}`)).json()
  expect(after.blocks[0].text).toBe('human text')
})

Keep your two-principal negative-authorisation proof as it is. Add one case to it: user B gets 404 on GET /api/v5/docs/{A's doc} and on its /events stream.
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.

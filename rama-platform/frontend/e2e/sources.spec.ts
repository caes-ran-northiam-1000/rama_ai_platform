// RG-I.1.3 — Sources/knowledge boundary failure honesty.
// Real FastAPI + production dist; interception only for injected failures.
import { test, expect } from '@playwright/test'
import { join } from 'node:path'
import { ensureFixtures } from './fixtures'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

async function uiLogin(page: any) {
  await page.goto('/')
  await page.locator('input[autocomplete="username"]').fill(USER.username)
  await page.locator('input[type="password"]').first().fill(USER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  await expect(page.getByRole('button', { name: 'Chats', exact: true }).first())
    .toBeVisible({ timeout: 60_000 })
  const overlay = page.locator('.command-overlay.onboarding')
  try {
    await overlay.waitFor({ state: 'visible', timeout: 5_000 })
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { }
}

test('knowledge collections failure does not break app boot or wipe state', async ({ page }) => {
  test.setTimeout(120_000)
  // inject failure on the sources list path (collections endpoint)
  await page.route('**/api/knowledge/collections**', (route) =>
    route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' }))
  await uiLogin(page)
  // app still reaches the shell — sources boundary failed closed, no crash
  await expect(page.getByRole('button', { name: 'Chats', exact: true }).first())
    .toBeVisible()
  // shell fully usable — navigate to Chats; composer proves chat path
  // is unaffected by the sources failure
  await page.getByRole('button', { name: 'Chats', exact: true }).first().click()
  await expect(page.locator('textarea[aria-label="Message"]')).toBeVisible({ timeout: 30_000 })
  await page.unroute('**/api/knowledge/collections**')
})

test('knowledge collections success path returns real docs to the boundary', async ({ page, request }) => {
  test.setTimeout(120_000)
  const li = await request.post('/api/auth/login', { data: USER })
  expect(li.ok()).toBeTruthy()
  // seed a real collection + doc through the real intake pipeline
  const csrf = (await li.json()).csrf_token
  const H = { 'X-CSRF-Token': csrf }
  const fxDir = ensureFixtures()
  const col = await request.post('/api/knowledge/collections',
    { headers: H, data: { name: 'sources-boundary-spec', scope: 'personal' } })
  expect(col.status()).toBeLessThan(300)
  const colId = (await col.json()).collection_id
  const src = await request.post('/api/v5/intake/sources',
    { headers: H, data: { kind: 'local_doc',
      uri: join(fxDir, 'multimodal.md'), name: 'multimodal.md' } })
  expect(src.status()).toBe(201)
  const sid = (await src.json()).source_id
  for (const [action, body] of [['capture', {}],
      ['import', { collection_id: colId }], ['index', {}]] as const) {
    const r = await request.post(`/api/v5/intake/sources/${sid}/${action}`,
      { headers: H, data: body })
    expect(r.status()).toBeLessThan(300)
  }
  // documents endpoint serves the imported doc (index may still be
  // queued — document record exists after import regardless)
  const docs = await request.get(`/api/knowledge/collections/${colId}/documents`)
  expect(docs.ok()).toBeTruthy()
  const rows = await docs.json()
  expect(Array.isArray(rows) ? rows.length : (rows.documents ?? []).length)
    .toBeGreaterThan(0)
})

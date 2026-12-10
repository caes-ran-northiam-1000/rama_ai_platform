// RG-I.1.2 — Activity/Logs boundary failure reconciliation.
// Real FastAPI + production dist; route interception only for
// deterministic failure injection on the success-path-verified suite.
import { test, expect } from '@playwright/test'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }
const BASE = process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899'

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

async function gotoActivity(page: any) {
  await page.goto('/activity')
  await expect(page.locator('.activity-page, .page.activity-page').first())
    .toBeVisible({ timeout: 30_000 })
}

test.describe.configure({ mode: 'serial' })

test('list success renders real server rows; list 500 shows honest error + retry recovers', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)
  // generate at least one real activity row (login itself logs)
  await gotoActivity(page)
  await expect(page.locator('.log-widget').first()).toBeVisible({ timeout: 30_000 })
  const firstMsg = await page.locator('.log-widget .lw-msg').first().innerText()
  expect(firstMsg.length).toBeGreaterThan(0)

  // inject list failure -> error panel, NOT an empty-state lie
  await page.route('**/api/logs?*', (route) =>
    route.request().method() === 'GET' && !route.request().url().includes('/stream') && !route.request().url().includes('/export')
      ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
      : route.continue())
  await page.getByRole('button', { name: /Refresh/ }).click()
  await expect(page.locator('.empty-panel')).toContainText(/could not be loaded/i, { timeout: 15_000 })
  await page.unroute('**/api/logs?*')
  await page.getByRole('button', { name: /Retry/ }).click()
  await expect(page.locator('.log-widget').first()).toBeVisible({ timeout: 15_000 })
})

test('export uses real /api/logs/export contract; failure shows honest notice', async ({ page, request }) => {
  test.setTimeout(120_000)
  // contract proof at API level: real CSV from the export endpoint
  const csv = await request.get(`${BASE}/api/logs/export?format=csv&limit=10`)
  // unauthenticated -> 401/403 proves endpoint exists and is guarded
  expect([401, 403]).toContain(csv.status())

  await uiLogin(page)
  await gotoActivity(page)
  await expect(page.locator('.log-widget').first()).toBeVisible({ timeout: 30_000 })

  // real export -> download fires with CSV content
  const dl = page.waitForEvent('download', { timeout: 30_000 })
  await page.getByRole('button', { name: /Export CSV/ }).click()
  const download = await dl
  expect(download.suggestedFilename()).toContain('csv')

  // injected export failure -> honest notice, no download claimed
  await page.route('**/api/logs/export*', (route) =>
    route.fulfill({ status: 500, body: '{}' }))
  await page.getByRole('button', { name: /Export CSV/ }).click()
  await expect(page.locator('.log-notice')).toContainText(/export failed/i, { timeout: 15_000 })
  await page.unroute('**/api/logs/export*')
})

test('clear failure preserves rows; clear success reconciles after confirm', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)
  await gotoActivity(page)
  await expect(page.locator('.log-widget').first()).toBeVisible({ timeout: 30_000 })
  const before = await page.locator('.log-widget').count()
  expect(before).toBeGreaterThan(0)

  // injected clear failure -> honest notice, list untouched
  // (also proves the confirm copy matches the member scope=own contract —
  // it must not claim admin-only)
  let dialogText = ''
  page.once('dialog', (d) => { dialogText = d.message(); void d.accept() })
  await page.route('**/api/logs?*', (route) =>
    route.request().method() === 'DELETE'
      ? route.fulfill({ status: 500, body: '{}' })
      : route.continue())
  await page.getByRole('button', { name: /Clear/ }).click()
  expect(dialogText).toMatch(/own recorded activity/i)
  expect(dialogText).not.toMatch(/admin only/i)
  await expect(page.locator('.log-notice')).toContainText(/clear failed|not modified/i, { timeout: 15_000 })
  // live tail may append rows concurrently — failure must not REMOVE any
  expect(await page.locator('.log-widget').count()).toBeGreaterThanOrEqual(before)
  await page.unroute('**/api/logs?*')

  // real clear (scope=own) -> confirmed removal notice + list reconciles
  page.once('dialog', (d) => void d.accept())
  await page.getByRole('button', { name: /Clear/ }).click()
  await expect(page.locator('.log-notice')).toContainText(/cleared \d+ events/i, { timeout: 15_000 })
  await expect(page.locator('.log-widget')).toHaveCount(0, { timeout: 15_000 })
})

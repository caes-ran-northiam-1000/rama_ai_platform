// RG-I.1.2 — V5 workspace activity feed journeys.
// Real FastAPI + production dist; route interception only for failure injection.
import { test, expect } from '@playwright/test'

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

const activityFixture = {
  items: [
    { id: 'activity-1', ts: '2026-12-15T00:00:00Z', kind: 'job',
      type: 'document_ingestion', subject: 'report.pdf', status: 'succeeded', meta: {} },
    { id: 'activity-2', ts: '2026-12-15T00:01:00Z', kind: 'domain_event',
      type: 'v5.mission.created', subject: 'Research mission', status: 'created', meta: {} },
  ],
}

async function mockActivity(page: any) {
  await page.route('**/api/v5/activity?*', route =>
    route.request().method() === 'GET'
      ? route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(activityFixture) })
      : route.continue())
}

async function gotoActivity(page: any) {
  await page.goto('/activity')
  await expect(page.locator('.activity-center').first())
    .toBeVisible({ timeout: 30_000 })
}

test.describe.configure({ mode: 'serial' })

test('activity feed renders server rows and recovers from a failed refresh', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)
  await mockActivity(page)
  await gotoActivity(page)
  await expect(page.getByRole('heading', { name: 'Activity & jobs' })).toBeVisible()
  await expect(page.locator('.activity-feed-row').first()).toBeVisible({ timeout: 30_000 })

  const activityError = page.locator('.activity-center .notice.error')
  await page.route('**/api/v5/activity?*', route =>
    route.request().method() === 'GET'
      ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"activity probe failed"}' })
      : route.continue())
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(activityError).toContainText(/activity probe failed|could not/i, { timeout: 15_000 })
  await page.unroute('**/api/v5/activity?*')
  await mockActivity(page)
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(activityError).toHaveCount(0, { timeout: 15_000 })
  await expect(page.locator('.activity-feed-row').first()).toBeVisible({ timeout: 15_000 })
})

test('activity filters and search operate on the rendered feed', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)
  await mockActivity(page)
  await gotoActivity(page)
  await expect(page.locator('.activity-feed-row').first()).toBeVisible({ timeout: 30_000 })
  const allCount = await page.locator('.activity-feed-row').count()
  await page.getByRole('tab', { name: 'Jobs' }).click()
  await expect(page.getByRole('tab', { name: 'Jobs' })).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('tab', { name: 'All' }).click()
  await expect(page.locator('.activity-feed-row')).toHaveCount(allCount)
  await page.getByRole('searchbox', { name: 'Search activity' }).fill('a query with no matching activity')
  await expect(page.getByText('No matching activity.')).toBeVisible()
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(page.locator('.activity-feed-row').first()).toBeVisible()
})

test('activity feed retains last known rows while refresh errors are surfaced', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)
  await mockActivity(page)
  await gotoActivity(page)
  await expect(page.locator('.activity-feed-row').first()).toBeVisible({ timeout: 30_000 })
  const before = await page.locator('.activity-feed-row').count()
  const activityError = page.locator('.activity-center .notice.error')
  await page.route('**/api/v5/activity?*', route =>
    route.request().method() === 'GET'
      ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"temporary failure"}' })
      : route.continue())
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(activityError).toContainText(/temporary failure|could not/i, { timeout: 15_000 })
  expect(await page.locator('.activity-feed-row').count()).toBe(before)
  await page.unroute('**/api/v5/activity?*')
})

// RG-I.1.2 — Activity & jobs page contract.
// Exercise the current V5 activity feed, its filters, and honest error recovery.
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
  } catch { /* onboarding is optional */ }
}

async function gotoActivity(page: any) {
  await page.goto('/activity')
  await expect(page.locator('.page.activity-center')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('heading', { name: 'Activity & jobs' })).toBeVisible()
}

test.describe.configure({ mode: 'serial' })

test('activity feed renders and filters the current V5 event model', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)
  await gotoActivity(page)
  await expect(page.getByRole('region', { name: 'Activity filters' })).toBeVisible()
  const jobs = page.getByRole('tab', { name: 'Jobs' })
  await jobs.click()
  await expect(jobs).toHaveAttribute('aria-selected', 'true')
  const all = page.getByRole('tab', { name: 'All' })
  await all.click()
  await expect(all).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(page.locator('.page.activity-center')).toBeVisible()
})

test('activity feed failure is honest and retry recovers', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)
  await page.route('**/api/v5/activity*', route =>
    route.request().method() === 'GET'
      ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"activity unavailable"}' })
      : route.continue())
  await gotoActivity(page)
  const activityError = page.locator('.activity-center .notice.error')
  await expect(activityError).toContainText(/activity unavailable|could not/i, { timeout: 15_000 })
  await page.unroute('**/api/v5/activity*')
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(activityError).toHaveCount(0, { timeout: 15_000 })
})

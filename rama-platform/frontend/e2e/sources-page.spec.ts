// FE-03.1 — Sources & Library slice: nav, register, list, detail.
// Real FastAPI backend; no mocks. URL registration does not fetch —
// browse/capture need a reachable public URL (environment-dependent).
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

test('sources page: nav, register URL, list and detail from real backend', async ({ page }) => {
  test.setTimeout(120_000)
  await uiLogin(page)

  // sidebar nav entry + canonical route
  await page.getByRole('button', { name: 'Rama library', exact: true }).first().click()
  await expect(page).toHaveURL(/\/sources$/)
  await expect(page.locator('.page-title')).toHaveText('Rama library')

  await page.getByRole('tab', { name: 'Sources' }).click()

  // register a public URL through the real backend
  const url = `https://example.com/fe03-spec-${Date.now()}`
  await page.locator('input[aria-label="Source URL"]').fill(url)
  await page.locator('input[aria-label="Source name"]').fill('FE-03 spec source')
  await page.locator('button[type="submit"]:has-text("Register source")').click()

  // registered source appears in the real list
  const item = page.locator('.src-item', { hasText: 'FE-03 spec source' })
  await expect(item).toBeVisible({ timeout: 30_000 })
  await expect(item.locator('.src-item-status')).toContainText('proposed')

  // detail inspector shows backend record + lifecycle steps
  await item.click()
  await expect(page.locator('.src-detail-head h2')).toHaveText('FE-03 spec source')
  await expect(page.locator('.src-meta')).toContainText(url)
  await expect(page.locator('.src-steps .src-step').first()).toHaveClass(/done/)

  // transient actions exist and are labelled transient; capture is a
  // real durable action (may legitimately fail on unreachable URL —
  // failure must surface honestly, not fake success)
  await expect(page.locator('button:has-text("Browse (transient)")')).toBeVisible()
  await expect(page.locator('button:has-text("Inspect (transient)")')).toBeVisible()
  await expect(page.locator('button:has-text("Capture snapshot")')).toBeVisible()

  // file upload -> durable intake source via /sources/upload
  await page.locator('input[aria-label="Upload source file"]').setInputFiles({
    name: 'upload-fixture.md', mimeType: 'text/markdown',
    buffer: Buffer.from('# Upload fixture\n\nNewton uploaded via multipart.')
  })
  const upItem = page.locator('.src-item', { hasText: 'upload-fixture.md' })
  await expect(upItem).toBeVisible({ timeout: 30_000 })
  await expect(upItem.locator('.src-item-meta')).toContainText('local_doc')
})

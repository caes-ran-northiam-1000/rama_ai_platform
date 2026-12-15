// FE-03.2 — Rama Library: collection creation, upload, indexing and detail.
// Exercise the current Library contract rather than the retired Sources form.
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

test('Rama Library: create collection, upload a document and open its record', async ({ page }) => {
  test.setTimeout(180_000)
  await uiLogin(page)
  await page.getByRole('button', { name: 'Rama library', exact: true }).first().click()
  await expect(page).toHaveURL(/\\/sources$/)
  await expect(page.getByRole('heading', { name: 'Library', exact: true })).toBeVisible()

  const collectionName = `FE-03 library ${Date.now()}`
  const collectionInput = page.getByRole('textbox', { name: 'New collection name' })
  await collectionInput.fill(collectionName)
  await collectionInput.press('Enter')
  const collection = page.getByRole('button', { name: new RegExp(collectionName) })
  await expect(collection).toBeVisible({ timeout: 30_000 })
  await collection.click()

  await page.getByRole('button', { name: 'Choose files' }).click()
  await page.locator('input[type="file"]').setInputFiles({
    name: 'library-fixture.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('# Rama Library fixture\\n\\nA durable knowledge record for browser regression.'),
  })
  const row = page.getByRole('row').filter({ hasText: 'library-fixture.md' })
  await expect(row).toBeVisible({ timeout: 60_000 })
  await expect(row).toContainText(/indexing|indexed/i)

  await row.click()
  await expect(page.locator('.lv2-detail').getByRole('heading', { name: 'library-fixture.md' }))
    .toBeVisible({ timeout: 15_000 })
  await expect(page.locator('.lv2-detail')).toContainText(collectionName)
})

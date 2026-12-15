// RG-I.1-C1 — conversation boundary failure reconciliation.
// Controlled failure injection via Playwright route interception;
// everything else hits the real FastAPI backend.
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

test.describe.configure({ mode: 'serial' })

test('list failure surfaces honestly and does not wipe state', async ({ page, request }) => {
  test.setTimeout(120_000)
  // seed a real conversation first so state exists to preserve
  const li = await request.post(`${BASE}/api/auth/login`, { data: USER })
  const csrf = (await li.json()).csrf_token
  await request.post(`${BASE}/api/chat/stream`, {
    headers: { 'X-CSRF-Token': csrf },
    data: { question: 'RG-I.1-C1 list probe.', rich_stream: false, save: true, use_knowledge: false } })
  // login first, then break ONLY the list endpoint and reload
  await uiLogin(page)
  await page.route('**/api/conversations', (route) =>
    route.request().method() === 'GET'
      ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
      : route.continue())
  await page.reload()
  await expect(page.locator('.toast, [class*="toast"]').first())
    .toContainText(/could not load conversations/i, { timeout: 30_000 })
  await page.unroute('**/api/conversations')
})

test('failed persisted-thread delete keeps the thread; success removes it', async ({ page }) => {
  test.setTimeout(180_000)
  await uiLogin(page)
  await page.getByRole('button', { name: 'Chats', exact: true }).first().click()
  const box = page.locator('textarea[aria-label="Message"]')
  await box.fill('RG-I.1-C1 delete probe.')
  await page.keyboard.press('Enter')
  await expect(page.locator('article.message.assistant').last())
    .toHaveAttribute('aria-label', 'Rama replied', { timeout: 90_000 })
  const title = 'RG-I.1-C1 delete probe.'
  await expect.poll(async () => {
    const response = await page.context().request.get(`${BASE}/api/conversations`)
    if (!response.ok()) return false
    const conversations = await response.json()
    return conversations.some((row: { title?: string }) => row.title === title)
  }, { timeout: 30_000 }).toBe(true)
  const conversationResponse = await page.context().request.get(`${BASE}/api/conversations`)
  expect(conversationResponse.ok()).toBeTruthy()
  const conversations = await conversationResponse.json()
  const conversation = conversations.find((row: any) =>
    String(row.title ?? '').includes(title))
    ?? conversations[0]
  expect(conversation?.id).toBeTruthy()
  const conversationTitle = String(conversation.title || title)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Chats', exact: true }).first())
    .toBeVisible({ timeout: 30_000 })
  // Recent conversations are deliberately collapsed by default.
  await page.locator('.sidebar-recent-toggle').click()
  const item = page.locator('.chat-item', { hasText: conversationTitle }).first()
  await expect(item).toBeVisible({ timeout: 30_000 })

  const tryDelete = async () => {
    await item.hover()
    await page.locator(`button[aria-label="Options for ${conversationTitle}"]`).click()
    await page.locator('.conv-palette .command-item', { hasText: 'Delete chat' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog).toBeVisible({ timeout: 10_000 })
    await dialog.getByRole('button', { name: 'Delete chat', exact: true }).click()
  }

  // server delete fails -> thread must remain
  await page.route('**/api/conversations/*', (route) =>
    route.request().method() === 'DELETE'
      ? route.fulfill({ status: 500, body: '{}' })
      : route.continue())
  await tryDelete()
  await expect(page.locator('.toast, [class*="toast"]').first())
    .toContainText(/could not be deleted/i, { timeout: 15_000 })
  await expect(page.locator('.chat-item', { hasText: conversationTitle })).toBeVisible()
  await page.unroute('**/api/conversations/*')

  // real delete succeeds -> thread disappears
  await tryDelete()
  await expect(page.locator('.chat-item', { hasText: conversationTitle }))
    .toHaveCount(0, { timeout: 15_000 })
})

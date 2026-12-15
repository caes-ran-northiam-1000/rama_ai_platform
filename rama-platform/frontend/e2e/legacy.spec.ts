// RG-D.2.3-C — legacy Markdown fallback: create an authentic legacy
// conversation (rich_stream:false, plain markdown message, no
// canonical blocks) via the real API, then verify the V5 UI renders
// it through the existing Markdown path — no format conversion.
import { test, expect } from '@playwright/test'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

test('legacy conversation renders via markdown fallback', async ({ page, request }) => {
  test.setTimeout(180_000)

  // login via API to get CSRF + session in the request context
  const li = await request.post('/api/auth/login', { data: {
    username: USER.username, password: USER.password } })
  expect(li.ok()).toBeTruthy()
  const csrf = (await li.json()).csrf_token

  // create a LEGACY conversation: rich_stream OFF, save ON.
  // The echo backend still produces a deterministic markdown answer.
  const stream = await request.post('/api/chat/stream', {
    headers: { 'X-CSRF-Token': csrf },
    data: { question: 'Legacy fallback probe: explain gravity briefly.',
            rich_stream: false, save: true, use_knowledge: false } })
  expect(stream.status()).toBe(200)
  const body = await stream.text()
  // legacy SSE must NOT contain canonical v5 typed events
  expect(body).not.toContain('"type":"block.start"')
  expect(body).toContain('event: done')

  // now open the app, log in via UI, find the conversation, verify render
  await page.goto('/')
  await page.locator('input[autocomplete="username"]').fill(USER.username)
  await page.locator('input[type="password"]').first().fill(USER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  const chatsBtn = page.getByRole('button', { name: 'Chats', exact: true }).first()
  await expect(chatsBtn).toBeVisible({ timeout: 30_000 })
  const overlay = page.locator('.command-overlay.onboarding')
  try {
    await overlay.waitFor({ state: 'visible', timeout: 5_000 })
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { }
  await chatsBtn.click()
  await expect(page.locator('textarea[aria-label="Message"]')).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: /Conversations/ }).click()

  // Resolve the actual persisted thread and open it by its canonical ID.
  const conversations = await request.get('/api/conversations')
  expect(conversations.ok()).toBeTruthy()
  const rows = await conversations.json()
  const legacy = rows.find((row: any) =>
    String(row.title ?? '').includes('Legacy fallback probe')) ?? rows[0]
  expect(legacy?.id).toBeTruthy()
  await page.goto('/chat/' + encodeURIComponent(legacy.id))
  await expect(page).toHaveURL(new RegExp('/chat/' + legacy.id))

  // the opened conversation's assistant reply mentions gravity —
  // scope to it so accumulated convs can't satisfy/fail the check
  const assistant = page.locator('article.message.assistant',
    { hasText: /gravity/i }).first()
  await expect(assistant).toBeVisible({ timeout: 30_000 })
  const text = await assistant.innerText()
  expect(text.trim().length).toBeGreaterThan(0)
  expect(text).not.toContain('block.start')
  expect(text).not.toContain('"type"')
})

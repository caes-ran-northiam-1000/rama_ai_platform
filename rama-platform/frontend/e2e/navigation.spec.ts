// RG-I.0 — URL-driven surface registry + conversation deep links.
// Real FastAPI + production dist; no mocks.
import { test, expect } from '@playwright/test'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }
const BASE = process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899'

async function uiLogin(page: any, startPath = '/') {
  // Do NOT navigate away if the auth form is already showing — a deep
  // link must survive login (the URL is the preserved destination).
  const userInput = page.locator('input[autocomplete="username"]')
  if (!(await userInput.isVisible().catch(() => false))) await page.goto(startPath)
  await userInput.fill(USER.username)
  await page.locator('input[type="password"]').first().fill(USER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  const chatsBtn = page.getByRole('button', { name: 'Chats', exact: true }).first()
  await expect(chatsBtn).toBeVisible({ timeout: 60_000 })
  const overlay = page.locator('.command-overlay.onboarding')
  try {
    await overlay.waitFor({ state: 'visible', timeout: 5_000 })
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { }
}

test.describe.configure({ mode: 'serial' })

test('registry surfaces resolve via URL: direct nav, refresh, back/forward', async ({ page }) => {
  test.setTimeout(180_000)
  await uiLogin(page)
  const cases: [string, string][] = [
    ['/chat', 'Chats'], ['/projects', 'Projects'], ['/activity', 'Activity'],
    ['/settings', 'Settings'], ['/studio', 'Studio'], ['/operations', 'Operations'],
    ['/admin', 'Users, trust & admin'], ['/files', 'Files & Attachments'], ['/repository-hub', 'Repository Hub'], ['/','Home'],
  ]
  for (const [path, crumb] of cases) {
    await page.goto(path)
    await expect(page).toHaveURL(new RegExp(path === '/' ? '/$' : path))
    await expect(page.locator('.topbar')).toContainText(crumb, { timeout: 15_000 })
  }
  // refresh preserves surface
  await page.goto('/studio'); await page.reload()
  await expect(page.locator('.topbar')).toContainText('Studio', { timeout: 15_000 })
  // back/forward
  await page.goto('/projects'); await page.goto('/settings')
  await page.goBack(); await expect(page).toHaveURL(/\/projects$/)
  await page.goForward(); await expect(page).toHaveURL(/\/settings$/)
  // unknown path recovers to home
  await page.goto('/definitely-not-a-surface')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.locator('.topbar')).toContainText('Home', { timeout: 15_000 })

  // Repository Hub is a first-class URL surface and should render the full
  // collaboration + local Git intelligence workbench after a direct visit.
  await page.goto('/repository-hub')
  await expect(page.locator('h1.page-title')).toHaveText('Repository Hub')
  for (const heading of [
    'Multi-Forge Integration Platform',
    'AI Repository Copilot',
    'Worktree Task Orchestrator',
    'Git Bisect and Regression Investigation',
    'Three-Way Merge Workbench',
    'Release Management and Updates',
  ]) {
    await expect(page.getByRole('heading', { name: heading, exact: true }))
      .toBeVisible({ timeout: 30_000 })
  }
  await page.reload()
  await expect(page.locator('h1.page-title')).toHaveText('Repository Hub')
})

test('chat deep link /chat/:threadId opens the conversation; invalid id recovers', async ({ page, request }) => {
  test.setTimeout(180_000)
  // seed a real conversation through the API (rich_stream off, save on)
  const li = await request.post(`${BASE}/api/auth/login`, { data: USER })
  const csrf = (await li.json()).csrf_token
  const stream = await request.post(`${BASE}/api/chat/stream`, {
    headers: { 'X-CSRF-Token': csrf },
    data: { question: 'RG-I.0 deep-link probe.', rich_stream: false, save: true, use_knowledge: false } })
  expect(stream.status()).toBe(200)
  await stream.text()
  const convs = await (await request.get(`${BASE}/api/conversations`)).json()
  const conv = convs.find((c: any) => (c.title ?? '').includes('RG-I.0 deep-link probe'))
    ?? convs[0]
  expect(conv?.id).toBeTruthy()

  await uiLogin(page)
  await page.goto(`/chat/${conv.id}`)
  await expect(page).toHaveURL(new RegExp(`/chat/${conv.id}`))
  await expect(page.locator('article.message.assistant').last())
    .toBeVisible({ timeout: 30_000 })
  // refresh restores the deep-linked conversation
  await page.reload()
  await expect(page.locator('article.message.assistant').last())
    .toBeVisible({ timeout: 30_000 })
  // Expand the intentionally collapsed recent-conversation drawer before
  // selecting a row; hidden rows are not mounted in the DOM.
  await page.locator('.sidebar-recent-toggle').click()
  const item = page.locator('.chat-item').first()
  await expect(item).toBeVisible({ timeout: 15_000 })
  await item.click()
  await expect(page).toHaveURL(/\/chat\//)
  // invalid thread id -> URL recovered to /chat, honest state, no leak
  await page.goto('/chat/does-not-exist-000')
  await expect(page).toHaveURL(/\/chat$/, { timeout: 30_000 })
  await expect(page.locator('.topbar')).toContainText('Chats', { timeout: 15_000 })
  const bodyText = await page.locator('body').innerText()
  expect(bodyText).not.toContain('does-not-exist-000')
  // back must not loop through the known-invalid destination
  await page.goBack()
  await expect(page).not.toHaveURL(/does-not-exist-000/)
  // malformed percent-encoding -> controlled recovery, no uncaught error
  await page.goto('/chat/%E0%A4%A')
  await expect(page).toHaveURL(/\/(chat)?$/, { timeout: 30_000 })
})

test('cross-principal conversation isolation: B cannot open A thread', async ({ page, browser, request }) => {
  test.setTimeout(180_000)
  // principal A creates a real conversation via the API
  const liA = await request.post(`${BASE}/api/auth/login`, { data: USER })
  const csrfA = (await liA.json()).csrf_token
  const stream = await request.post(`${BASE}/api/chat/stream`, {
    headers: { 'X-CSRF-Token': csrfA },
    data: { question: 'RG-I.0-C1 private probe ZQX-991.', rich_stream: false, save: true, use_knowledge: false } })
  expect(stream.status()).toBe(200)
  await stream.text()
  const convsA = await (await request.get(`${BASE}/api/conversations`)).json()
  const convA = convsA.find((c: any) => (c.title ?? '').includes('RG-I.0-C1 private probe'))
    ?? convsA[0]
  expect(convA?.id).toBeTruthy()

  // principal B: API-level denial first (real backend semantics)
  const liB = await request.post(`${BASE}/api/auth/login`,
    { data: { username: 'e2e-user2', password: 'e2e-pass-456' } })
  expect(liB.status()).toBe(200)
  const getB = await request.get(`${BASE}/api/conversations/${convA.id}`)
  expect([403, 404]).toContain(getB.status())

  // principal B in a real browser context: deep link must recover safely
  const ctxB = await browser.newContext()
  const pageB = await ctxB.newPage()
  await pageB.goto('/')
  await pageB.locator('input[autocomplete="username"]').fill('e2e-user2')
  await pageB.locator('input[type="password"]').first().fill('e2e-pass-456')
  await pageB.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  await expect(pageB.getByRole('button', { name: 'Chats', exact: true }).first())
    .toBeVisible({ timeout: 60_000 })
  const ob = pageB.locator('.command-overlay.onboarding')
  try {
    await ob.waitFor({ state: 'visible', timeout: 5_000 })
    const skip = pageB.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await ob.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { }
  await pageB.goto(`/chat/${convA.id}`)
  await expect(pageB).toHaveURL(/\/chat$/, { timeout: 30_000 })
  const bText = await pageB.locator('body').innerText()
  expect(bText).not.toContain('RG-I.0-C1 private probe')
  expect(bText).not.toContain(convA.id)
  await ctxB.close()

  // principal A still opens the conversation normally
  await uiLogin(page)
  await page.goto(`/chat/${convA.id}`)
  await expect(page.locator('article.message.assistant').last())
    .toBeVisible({ timeout: 30_000 })
})

test('unauthenticated deep link survives login and restores destination', async ({ page }) => {
  test.setTimeout(120_000)
  await page.goto('/settings')
  await expect(page.locator('input[autocomplete="username"]')).toBeVisible({ timeout: 30_000 })
  await uiLogin(page)
  await expect(page).toHaveURL(/\/settings$/, { timeout: 30_000 })
})

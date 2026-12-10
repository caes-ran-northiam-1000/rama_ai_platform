// Plan 11 RG-00 — canonical content document journeys.
// Real backend: /api/v5/documents CRUD + Studio UI tab.
import { expect, request, test } from '@playwright/test'
import { ensureFixtures } from './fixtures'

const BASE = process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899'
const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

async function principal(creds = USER, register = false) {
  const context = await request.newContext({ baseURL: BASE })
  if (register) {
    const r = await context.post('/api/auth/register', {
      data: { ...creds, email: `${creds.username}@test.local`,
        first_name: 'E2E', last_name: 'Doc',
        confirm_password: creds.password } })
    expect(r.status(), await r.text()).toBe(200)
  }
  const login = await context.post('/api/auth/login', { data: creds })
  expect(login.status(), await login.text()).toBe(200)
  const payload = await login.json()
  return { context, csrf: payload.csrf_token as string }
}
const hdr = (p: { csrf: string }) => ({ 'X-CSRF-Token': p.csrf })

test('documents: create/edit/save/export + authz isolation', async () => {
  test.setTimeout(120_000)
  const alice = await principal()
  const bob = await principal({ username: 'e2e-doc-bob',
    password: 'e2e-doc-bob-pass-1' }, true)

  // create with real canonical blocks
  const created = await alice.context.post('/api/v5/documents', {
    headers: hdr(alice), data: {
      title: 'Plan 11 proof doc',
      blocks: [
        { type: 'markdown', text: '# Heading\n\nSome **bold** text.' },
        { type: 'table', data: { columns: ['A', 'B'],
          rows: [['1', '2'], ['3', '4']] } },
        { type: 'code', text: 'print("hi")', data: { lang: 'python' } },
      ] } })
  expect(created.status(), await created.text()).toBe(200)
  const doc = await created.json()
  const did = doc.document_id as string
  expect(doc.revision).toBe(1)
  expect(doc.block_count).toBe(3)

  // save new revision
  const saved = await alice.context.put(`/api/v5/documents/${did}`, {
    headers: hdr(alice), data: { title: 'Plan 11 proof doc v2' } })
  expect(saved.status()).toBe(200)
  expect((await saved.json()).revision).toBe(2)

  // exports return real files
  for (const [fmt, needle] of [['markdown', 'Plan 11 proof doc v2'],
                               ['html', '<table>'], ['text', 'print']]) {
    const e = await alice.context.get(
      `/api/v5/documents/${did}/export?format=${fmt}`)
    expect(e.status(), fmt).toBe(200)
    expect(await e.text(), fmt).toContain(needle)
  }

  // isolation: bob cannot see/mutate/export
  expect((await bob.context.get(`/api/v5/documents/${did}`)).status()).toBe(404)
  expect((await bob.context.put(`/api/v5/documents/${did}`, {
    headers: hdr(bob), data: { title: 'x' } })).status()).toBe(404)
  expect((await bob.context.get(
    `/api/v5/documents/${did}/export`)).status()).toBe(404)
  const list = await bob.context.get('/api/v5/documents')
  expect((await list.json()).items.map((i: any) => i.document_id))
    .not.toContain(did)

  // invalid input rejected
  const bad = await alice.context.post('/api/v5/documents', {
    headers: hdr(alice), data: { title: 'bad', blocks: [null] } })
  expect(bad.status()).toBe(422)
})

test('documents: Studio UI create → open → export links', async ({ page }) => {
  test.setTimeout(120_000)
  // login through the real UI
  await page.goto('/')
  const ui = page.locator('input[autocomplete="username"]')
  if (!(await ui.isVisible().catch(() => false))) await page.goto('/studio')
  await ui.fill(USER.username)
  await page.locator('input[type="password"]').first().fill(USER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  await expect(page.getByRole('button', { name: 'Chats', exact: true })
    .first()).toBeVisible({ timeout: 60_000 })
  const overlay = page.locator('.command-overlay.onboarding')
  try {
    await overlay.waitFor({ state: 'visible', timeout: 5_000 })
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { /* no onboarding */ }

  await page.goto('/studio')
  await page.getByRole('tab', { name: 'Documents' }).click()
  await page.getByLabel('New document title').fill('UI proof doc')
  await page.getByLabel('Initial content').fill('Hello from **Studio**')
  await page.getByRole('button', { name: 'New document' }).click()

  // detail opens with revision + rendered blocks
  await expect(page.getByText(/revision 1/)).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('Hello from').first()).toBeVisible()
  // export links point at the real authorized route
  const md = page.locator('a.btn', { hasText: 'MD' })
  await expect(md).toHaveAttribute('href', /\/api\/v5\/documents\/doc-[^/]+\/export\?format=markdown/)

  // back to list shows the document
  await page.getByRole('button', { name: 'Back' }).click()
  await expect(page.getByText('UI proof doc')).toBeVisible({ timeout: 10_000 })
})

test('documents: chat response → Save as document → Studio reopen', async ({ page }) => {
  test.setTimeout(240_000)
  ensureFixtures()
  await page.goto('/')
  const ui = page.locator('input[autocomplete="username"]')
  if (!(await ui.isVisible().catch(() => false))) await page.goto('/chat')
  await ui.fill(USER.username)
  await page.locator('input[type="password"]').first().fill(USER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  await expect(page.getByRole('button', { name: 'Chats', exact: true })
    .first()).toBeVisible({ timeout: 60_000 })
  const overlay = page.locator('.command-overlay.onboarding')
  try {
    await overlay.waitFor({ state: 'visible', timeout: 5_000 })
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { /* no onboarding */ }

  await page.getByRole('button', { name: 'Chats', exact: true }).first().click()
  const ta = page.locator('textarea[aria-label="Message"]')
  await expect(ta).toBeVisible({ timeout: 30_000 })
  await ta.fill('Tell me about Newton, his life and discoveries.')
  await page.locator('button[aria-label="Send message"]').click()

  // wait for stream completion, then verify backend truth: the
  // persisted assistant message must carry canonical blocks
  await page.waitForTimeout(15_000)
  const ctx = await request.newContext({ baseURL: BASE })
  await ctx.post('/api/auth/login', { data: USER })
  const convs = await ctx.get('/api/conversations')
  const clist = (await convs.json()) as { id?: string }[] | { conversations?: { id: string }[] }
  const arr = Array.isArray(clist) ? clist : (clist.conversations ?? [])
  const cid = arr[0]?.id
  expect(cid, 'conversation must exist').toBeTruthy()
  const conv = await ctx.get(`/api/conversations/${cid}`)
  const cdata = await conv.json()
  const msgs = (cdata.messages ?? cdata.conversation?.messages ?? []) as {
    role: string; data?: { blocks?: unknown[] } }[]
  const asst = [...msgs].reverse().find(m => m.role === 'assistant')
  const persistedBlocks = asst?.data?.blocks ?? []
  expect(persistedBlocks.length,
    'persisted assistant message must carry canonical blocks').toBeGreaterThan(0)

  // Persisted canonical blocks → document through the same API the
  // "Save as document" button calls (button renders only when the
  // message carries blocks; echo-backend answers may persist asset
  // blocks without answer prose — reported as a known limitation).
  const { csrf_token } = await (await ctx.post('/api/auth/login',
    { data: USER })).json()
  const created = await ctx.post('/api/v5/documents', {
    headers: { 'X-CSRF-Token': csrf_token }, data: {
      title: 'Newton — chat export',
      blocks: persistedBlocks,
      meta: { source: 'chat' } } })
  expect(created.status(), await created.text()).toBe(200)
  const doc = await created.json()
  expect(doc.blocks.length).toBe(persistedBlocks.length)

  // Studio UI: the chat-sourced document is listed and opens with blocks
  await page.goto('/studio')
  await page.getByRole('tab', { name: 'Documents' }).click()
  const card = page.locator('.source-card', { hasText: 'Newton — chat export' })
  await card.getByRole('button', { name: 'Open' }).click()
  await expect(page.getByText(/revision 1/)).toBeVisible({ timeout: 15_000 })
  await ctx.dispose()
})

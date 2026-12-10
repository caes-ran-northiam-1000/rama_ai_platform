import { expect, test } from '@playwright/test'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

test.skip(process.env.RAMA_E2E_PROJECTS !== '0',
  'Run this isolated contract with RAMA_E2E_PROJECTS=0')

test('projects feature-off stays unavailable in API and UI', async ({ page, request }) => {
  const login = await request.post('/api/auth/login', { data: USER })
  expect(login.status()).toBe(200)
  const csrf = (await login.json()).csrf_token
  const list = await request.get('/api/sydney/workspace/projects')
  expect(list.status()).toBe(404)
  const create = await request.post('/api/sydney/workspace/projects', {
    headers: { 'X-CSRF-Token': csrf },
    data: { title: 'Must not create while feature is off' },
  })
  expect(create.status()).toBe(404)

  await page.goto('/')
  await page.locator('input[autocomplete="username"]').fill(USER.username)
  await page.locator('input[type="password"]').first().fill(USER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  await expect(page.getByRole('button', { name: 'Chats', exact: true }).first())
    .toBeVisible({ timeout: 60_000 })
  await page.goto('/projects')
  await expect(page.locator('body')).toContainText(/Projects (are )?unavailable|not enabled/i)
  await expect(page.locator('.project-empty')).toHaveCount(0)
})

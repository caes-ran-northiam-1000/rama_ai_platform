// RG-D.2.3-A Slice A smoke — real FastAPI-served V5 app loads.
import { test, expect } from '@playwright/test'

test('fastapi serves V5 app shell', async ({ page }) => {
  const resp = await page.goto('/')
  expect(resp?.status()).toBe(200)
  await expect(page.locator('body')).toBeVisible()
  // API route must NOT be swallowed by SPA fallback
  const api = await page.request.get('/api/auth/config')
  expect(api.ok()).toBeTruthy()
})

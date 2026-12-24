// Repository Hub provider controls — real app/backend with a narrowly stubbed forge API.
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

test('GitLab pipeline retry and cancellation use provider-native controls', async ({ page }) => {
  test.setTimeout(120_000)
  const actions: string[] = []

  await page.route('**/api/v6/repository/forges**', async route => {
    const request = route.request()
    const method = request.method()
    const path = new URL(request.url()).pathname

    if (method === 'GET' && path === '/api/v6/repository/forges') {
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [
          { id: 'github', name: 'GitHub', connected: false },
          { id: 'gitlab', name: 'GitLab', connected: true,
            base_url: 'https://gitlab.com/api/v4' },
        ] }),
      })
    }
    if (method === 'GET' && path === '/api/v6/repository/forges/gitlab/repositories') {
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ count: 1, items: [
          { id: 'project-1', full_name: 'group/subgroup/demo', name: 'demo',
            default_branch: 'main', html_url: 'https://gitlab.com/group/subgroup/demo' },
        ] }),
      })
    }
    if (method === 'GET' && path.endsWith('/pull-requests')) {
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ count: 0, items: [] }),
      })
    }
    if (method === 'GET' && path.endsWith('/pipelines')) {
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ count: 2, items: [
          { id: 42, name: 'Build and test', status: 'failed',
            conclusion: 'failed', branch: 'main', url: 'https://gitlab.com/group/subgroup/demo/-/pipelines/42' },
          { id: 43, name: 'Production deployment', status: 'running',
            branch: 'main', url: 'https://gitlab.com/group/subgroup/demo/-/pipelines/43' },
          { id: 44, name: 'Previous successful run', status: 'success',
            branch: 'main', url: 'https://gitlab.com/group/subgroup/demo/-/pipelines/44' },
        ] }),
      })
    }
    if (method === 'POST' && /\/pipelines\/42\/rerun-failed$/.test(path)) {
      actions.push(method + ' ' + path)
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ ok: true, action: 'rerun-failed', run_id: 42 }),
      })
    }
    if (method === 'POST' && /\/pipelines\/43\/cancel$/.test(path)) {
      actions.push(method + ' ' + path)
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ ok: true, action: 'cancel', run_id: 43 }),
      })
    }
    return route.continue()
  })

  // Release metadata is unrelated to this collaboration journey.
  await page.route('**/api/v6/repository/releases/latest**', route =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ available: false, message: 'No release in E2E fixture.' }),
    }))

  await uiLogin(page)
  await page.goto('/repository-hub')
  await expect(page.locator('h1.page-title')).toHaveText('Repository Hub')

  await page.getByLabel('Forge').selectOption('gitlab')
  await expect(page.getByText('Connected', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Load repositories' }).click()
  await page.getByLabel('Repository').selectOption('group/subgroup/demo')
  await page.getByRole('button', { name: 'Open collaboration activity' }).click()

  await expect(page.getByRole('heading', { name: 'CI/CD Pipeline Control Center' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry failed/canceled jobs' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cancel', exact: true })).toBeVisible()
  await expect(page.getByText('Previous successful run')).toBeVisible()

  await page.getByRole('button', { name: 'Retry failed/canceled jobs' }).click()
  await expect(page.locator('.notice[role="status"]')).toContainText('Workflow action sent', { timeout: 15_000 })
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.locator('.notice[role="status"]')).toContainText('Workflow action sent', { timeout: 15_000 })

  expect(actions).toEqual([
    'POST /api/v6/repository/forges/gitlab/repositories/group/subgroup/demo/pipelines/42/rerun-failed',
    'POST /api/v6/repository/forges/gitlab/repositories/group/subgroup/demo/pipelines/43/cancel',
  ])
})


test('Gitea, Forgejo and Bitbucket expose only provider-native pipeline actions', async ({ page }) => {
  test.setTimeout(180_000)
  const actions: string[] = []
  const bitbucketId = '{12345678-1234-4234-8234-123456789abc}'

  await page.route('**/api/v6/repository/forges**', async route => {
    const request = route.request()
    const method = request.method()
    const path = new URL(request.url()).pathname

    if (method === 'GET' && path === '/api/v6/repository/forges') {
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ items: [
          { id: 'github', name: 'GitHub', connected: false },
          { id: 'gitlab', name: 'GitLab', connected: false },
          { id: 'bitbucket', name: 'Bitbucket Cloud', connected: true,
            base_url: 'https://api.bitbucket.org/2.0' },
          { id: 'gitea', name: 'Gitea', connected: true,
            base_url: 'https://gitea.example/api/v1' },
          { id: 'forgejo', name: 'Forgejo', connected: true,
            base_url: 'https://forgejo.example/api/v1' },
        ] }),
      })
    }

    const provider = path.match(/\/forges\/(gitea|forgejo|bitbucket)\//)?.[1]
    if (method === 'GET' && provider && path.endsWith('/repositories')) {
      const fullName = provider === 'bitbucket' ? 'workspace/demo' : 'team/demo'
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ count: 1, items: [
          { id: fullName, full_name: fullName, name: 'demo', default_branch: 'main' },
        ] }),
      })
    }
    if (method === 'GET' && provider && path.endsWith('/pull-requests')) {
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ count: 0, items: [] }),
      })
    }
    if (method === 'GET' && provider && path.endsWith('/pipelines')) {
      const id = provider === 'bitbucket' ? bitbucketId : 51
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ count: 1, items: [
          { id, name: 'Deployment pipeline', status: 'in_progress',
            branch: 'main', url: 'https://example.test/pipeline/51' },
        ] }),
      })
    }
    if (method === 'POST' && provider && path.endsWith('/cancel')) {
      actions.push(method + ' ' + path)
      return route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ ok: true, action: 'cancel' }),
      })
    }
    return route.continue()
  })

  await page.route('**/api/v6/repository/releases/latest**', route =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ available: false, message: 'No release in E2E fixture.' }),
    }))

  await uiLogin(page)
  await page.goto('/repository-hub')
  await expect(page.locator('h1.page-title')).toHaveText('Repository Hub')

  for (const [provider, repository] of [
    ['gitea', 'team/demo'],
    ['forgejo', 'team/demo'],
    ['bitbucket', 'workspace/demo'],
  ] as const) {
    await page.getByLabel('Forge').selectOption(provider)
    await page.getByRole('button', { name: 'Load repositories' }).click()
    await page.getByLabel('Repository').selectOption(repository)
    await page.getByRole('button', { name: 'Open collaboration activity' }).click()
    await expect(page.getByRole('heading', { name: 'CI/CD Pipeline Control Center' })).toBeVisible()
    await page.getByRole('button', { name: 'Stop', exact: true }).click()
    await expect(page.locator('.notice[role="status"]'))
      .toContainText('Workflow action sent', { timeout: 15_000 })
  }

  expect(actions).toEqual([
    'POST /api/v6/repository/forges/gitea/repositories/team/demo/pipelines/51/cancel',
    'POST /api/v6/repository/forges/forgejo/repositories/team/demo/pipelines/51/cancel',
    'POST /api/v6/repository/forges/bitbucket/repositories/workspace/demo/pipelines/%7B12345678-1234-4234-8234-123456789abc%7D/cancel',
  ])
})

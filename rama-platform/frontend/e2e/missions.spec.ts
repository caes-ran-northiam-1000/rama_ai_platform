// Prompt 10.1 — Mission & Execution Workbench real journeys.
// Real backend (global-setup boots FastAPI + dist build), real auth,
// real persisted mission/job state. No mocked API responses.
import { expect, request, test, type APIRequestContext,
  type BrowserContext, type Page } from '@playwright/test'

const BASE = process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899'
const USER = { username: 'e2e-user', password: 'e2e-pass-123' }
const USER2 = { username: 'e2e-user2', password: 'e2e-pass-456' }

interface Principal {
  context: APIRequestContext
  csrf: string
  userId: string
  username: string
}

async function principal(creds: { username: string; password: string },
                        register = false): Promise<Principal> {
  const context = await request.newContext({ baseURL: BASE })
  if (register) {
    const r = await context.post('/api/auth/register', {
      data: { ...creds,
        email: `${creds.username}@test.local`,
        first_name: 'E2E', last_name: 'Mission',
        confirm_password: creds.password } })
    expect(r.status(), await r.text()).toBe(200)
  }
  const login = await context.post('/api/auth/login', { data: creds })
  expect(login.status(), await login.text()).toBe(200)
  const payload = await login.json()
  const me = await context.get('/api/auth/me')
  expect(me.ok()).toBeTruthy()
  return { context, csrf: payload.csrf_token as string,
    userId: String((await me.json()).user.user_id),
    username: creds.username }
}

const hdr = (p: Principal) => ({ 'X-CSRF-Token': p.csrf })

async function capabilities(p: Principal) {
  const r = await p.context.get('/api/v5/missions/capabilities')
  expect(r.status(), await r.text()).toBe(200)
  return (await r.json()).items as {
    ref: string; available: boolean }[]
}

async function createMission(p: Principal, body: Record<string, unknown>) {
  const r = await p.context.post('/api/v5/missions',
    { headers: hdr(p), data: body })
  return r
}

function missionBody(cap: string, extra: Record<string, unknown> = {}) {
  return {
    title: 'E2E workbench mission',
    objective: 'prove the mission workbench end to end',
    capability_ref: cap,
    tasks: [
      { id: 'step-1', objective: 'gather the evidence' },
      { id: 'step-2', objective: 'draft the result', dependencies: ['step-1'] },
    ],
    ...extra,
  }
}

async function uiLogin(page: Page, creds = USER) {
  // proven pattern from navigation.spec.ts — wait for shell nav as the
  // login-complete signal, then dismiss the onboarding overlay.
  const userInput = page.locator('input[autocomplete="username"]')
  if (!(await userInput.isVisible().catch(() => false))) await page.goto('/missions')
  await userInput.fill(creds.username)
  await page.locator('input[type="password"]').first().fill(creds.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  const chatsBtn = page.getByRole('button', { name: 'Chats', exact: true }).first()
  await expect(chatsBtn).toBeVisible({ timeout: 60_000 })
  const overlay = page.locator('.command-overlay.onboarding')
  try {
    await overlay.waitFor({ state: 'visible', timeout: 5_000 })
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
  } catch { /* no onboarding */ }
}

// ------------------------------------------------------------- Journey A

test('Journey A — personal mission lifecycle through the real UI', async ({ page }) => {
  test.setTimeout(180_000)
  // create via API first so the UI journey has a real persisted mission
  const owner = await principal(USER)
  const capList = await capabilities(owner)
  const cap = capList.find(c => c.available)
  expect(cap, 'at least one available capability must exist').toBeTruthy()

  const created = await createMission(owner, missionBody(cap!.ref))
  expect(created.status(), await created.text()).toBe(200)
  const snap = await created.json()
  const mid = snap.mission_id as string
  expect(snap.scope_type).toBe('personal')

  // UI: login, open /missions, find the mission, open detail
  await uiLogin(page)
  await page.goto('/missions')
  await expect(page.getByText('Workbench mission').first()).toBeVisible({ timeout: 15_000 })
  await page.getByText('Workbench mission').first().click()
  await expect(page).toHaveURL(new RegExp(`/missions/${mid}`))
  await expect(page.getByText('step-1').first()).toBeVisible()
  await expect(page.getByText('step-2').first()).toBeVisible()
  await expect(page.getByText('depends on: step-1')).toBeVisible()

  // reload recovers persisted state
  await page.reload()
  await expect(page.getByText('step-1').first()).toBeVisible({ timeout: 15_000 })

  // cancel through the UI if still active
  const cancelBtn = page.getByRole('button', { name: 'Cancel mission' })
  if (await cancelBtn.isVisible().catch(() => false)) {
    // The detail panel disables actions while its latest persisted state loads.
    await expect(cancelBtn).toBeEnabled({ timeout: 30_000 })
    await cancelBtn.click()
    const dialog = page.getByRole('alertdialog')
    const confirm = dialog.getByRole('button', { name: 'Cancel mission', exact: true })
    await expect(dialog).toBeVisible({ timeout: 15_000 })
    await expect(confirm).toBeVisible()
    const [cancellation] = await Promise.all([
      page.waitForResponse(response =>
        response.url().includes('/api/v5/missions/' + mid + '/cancel')
        && response.request().method() === 'POST'),
      confirm.click(),
    ])
    expect(cancellation.ok()).toBeTruthy()
    expect((await cancellation.json()).cancel_requested).toBe(true)
  }
  const final = await owner.context.get(`/api/v5/missions/${mid}`)
  expect(final.ok()).toBeTruthy()
  const fin = await final.json()
  expect(fin.tasks.length).toBe(2)
})

// ------------------------------------------------------------- Journey B

test('Journey B — project-linked mission + project activity', async () => {
  test.setTimeout(180_000)
  const owner = await principal(USER)
  const capList = await capabilities(owner)
  const cap = capList.find(c => c.available)
  expect(cap).toBeTruthy()

  // real project via the workspace API
  const pr = await owner.context.post('/api/sydney/workspace/projects', {
    headers: hdr(owner), data: { title: 'Mission E2E project' } })
  expect(pr.status(), await pr.text()).toBe(200)
  const project = await pr.json()
  const pid = project.project_id as string

  const created = await createMission(owner, missionBody(cap!.ref, {
    scope: { type: 'project', project_id: pid } }))
  expect(created.status(), await created.text()).toBe(200)
  const snap = await created.json()
  const mid = snap.mission_id as string
  expect(snap.project_id).toBe(pid)
  expect(snap.scope_type).toBe('project')

  // project activity feed contains the mission event with real actor
  const act = await owner.context.get(
    `/api/sydney/workspace/projects/${pid}/activity`)
  expect(act.ok()).toBeTruthy()
  const events = (await act.json()).events as {
    action: string; detail: string; actor: string }[]
  const missionEvents = events.filter(e =>
    e.action.startsWith('mission.') || e.detail.includes(mid))
  expect(missionEvents.length, JSON.stringify(events.slice(0, 10))).toBeGreaterThan(0)
  expect(missionEvents[0].actor).toBe(owner.userId)

  // project-scoped list returns it; detail readable
  const pl = await owner.context.get('/api/v5/missions',
    { params: { project_id: pid } })
  expect(pl.ok()).toBeTruthy()
  expect((await pl.json()).items.map((i: any) => i.mission_id)).toContain(mid)
})

// ------------------------------------------------------------- Journey C

test('Journey C — two-principal authorization + cross-project attack', async () => {
  test.setTimeout(180_000)
  const owner = await principal(USER)
  const capList = await capabilities(owner)
  const cap = capList.find(c => c.available)!

  // org + org-visible project A; member (read-only) + stranger
  const orgR = await owner.context.post('/api/sydney/orgs', {
    headers: hdr(owner), data: { name: 'Mission Org' } })
  expect(orgR.status(), await orgR.text()).toBeLessThan(300)
  const org = await orgR.json()
  const orgId = org.org_id as string

  const member = await principal({
    username: 'e2e-mission-member', password: 'e2e-mission-member-1' }, true)
  const stranger = await principal({
    username: 'e2e-mission-stranger', password: 'e2e-mission-stranger-1' }, true)

  const addM = await owner.context.post(
    `/api/sydney/orgs/${orgId}/members`, {
      headers: hdr(owner),
      data: { user_id: member.userId, role: 'member' } })
  expect([200, 201], await addM.text()).toContain(addM.status())

  const projA = await owner.context.post('/api/sydney/workspace/projects', {
    headers: hdr(owner),
    data: { title: 'Mission proj A', org_id: orgId, visibility: 'org' } })
  expect(projA.status(), await projA.text()).toBe(200)
  const pidA = (await projA.json()).project_id as string
  const projB = await owner.context.post('/api/sydney/workspace/projects', {
    headers: hdr(owner),
    data: { title: 'Mission proj B' } })
  const pidB = (await projB.json()).project_id as string

  // owner creates mission on A
  const ca = await createMission(owner, missionBody(cap.ref, {
    scope: { type: 'project', project_id: pidA } }))
  expect(ca.status(), await ca.text()).toBe(200)
  const midA = (await ca.json()).mission_id as string

  // member can view, cannot mutate
  expect((await member.context.get(`/api/v5/missions/${midA}`)).status()).toBe(200)
  for (const [m, s] of [['POST', `/advance`], ['POST', `/cancel`]] as const) {
    const r = await member.context.fetch(`/api/v5/missions/${midA}${s}`,
      { method: m, headers: hdr(member), data: {} })
    expect(r.status(), `${s} by read-only member`).toBe(403)
  }
  const mc = await createMission(member, missionBody(cap.ref, {
    scope: { type: 'project', project_id: pidA } }))
  expect(mc.status()).toBe(403)

  // stranger: nothing visible, guessed id → 404
  expect((await stranger.context.get(`/api/v5/missions/${midA}`)).status()).toBe(404)
  const sl = await stranger.context.get('/api/v5/missions',
    { params: { project_id: pidA } })
  expect((await sl.json()).items.map((i: any) => i.mission_id))
    .not.toContain(midA)

  // CROSS-PROJECT ATTACK: owner (has write on A and B) supplies A's
  // mission_id while scoped to B → must be rejected, mission unchanged
  const atk = await createMission(owner, missionBody(cap.ref, {
    mission_id: midA,
    scope: { type: 'project', project_id: pidB } }))
  expect(atk.status(), await atk.text()).toBe(409)
  const after = await owner.context.get(`/api/v5/missions/${midA}`)
  expect((await after.json()).project_id).toBe(pidA)

  // revocation: remove member → immediate 404
  const rm = await owner.context.delete(
    `/api/sydney/orgs/${orgId}/members/${member.userId}`,
    { headers: hdr(owner) })
  expect([200, 204], await rm.text()).toContain(rm.status())
  expect((await member.context.get(`/api/v5/missions/${midA}`)).status()).toBe(404)
})

// ------------------------------------------------------------- Journey D

test('Journey D — truthful unavailable/invalid capability handling', async () => {
  test.setTimeout(120_000)
  const p = await principal(USER2)
  const caps = await capabilities(p)
  // every advertised capability reports real availability
  for (const c of caps) expect(typeof c.available).toBe('boolean')

  // unknown capability → honest 422, no phantom mission
  const bad = await createMission(p, missionBody('definitely-not-a-capability'))
  expect(bad.status()).toBe(422)
  const lb = await p.context.get('/api/v5/missions')
  const items = (await lb.json()).items as { title: string }[]
  expect(items.filter(i => i.title === 'E2E workbench mission')).toHaveLength(0)

  // invalid plan (self-dependency) rejected before dispatch
  const badPlan = await createMission(p, missionBody(caps.find(c => c.available)!.ref, {
    tasks: [{ id: 'x', objective: 'o', dependencies: ['x'] }] }))
  expect(badPlan.status()).toBe(422)
})

// ------------------------------------------------------------- Journey E

test('Journey E — deep link, reload, back/forward recovery', async ({ page }) => {
  test.setTimeout(120_000)
  const owner = await principal(USER)
  const cap = (await capabilities(owner)).find(c => c.available)!
  const created = await createMission(owner, missionBody(cap.ref))
  expect(created.status()).toBe(200)
  const mid = (await created.json()).mission_id as string

  await uiLogin(page)
  await page.goto(`/missions/${mid}`)
  await expect(page.getByText('step-1').first()).toBeVisible({ timeout: 15_000 })
  await page.reload()
  await expect(page.getByText('step-1').first()).toBeVisible({ timeout: 15_000 })
  await page.goto('/missions')
  await expect(page.getByText('Workbench mission').first()).toBeVisible({ timeout: 15_000 })
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`/missions/${mid}`))
})

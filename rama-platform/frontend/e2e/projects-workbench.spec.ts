import { expect, request, test, type APIRequestContext } from '@playwright/test'

const BASE = process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899'
const OWNER = { username: 'e2e-user', password: 'e2e-pass-123' }
const ADMIN = { username: 'e2e-user2', password: 'e2e-pass-456' }

async function principal(credentials: { username: string; password: string },
                         register = false) {
  const context = await request.newContext({ baseURL: BASE })
  if (register) {
    const response = await context.post('/api/auth/register', {
      data: { ...credentials, email: `${credentials.username}@test.local`,
        first_name: 'E2E', last_name: 'Project Member',
        confirm_password: credentials.password },
    })
    expect(response.status(), await response.text()).toBe(200)
  }
  const login = await context.post('/api/auth/login', { data: credentials })
  expect(login.status(), await login.text()).toBe(200)
  const payload = await login.json()
  const me = await context.get('/api/auth/me')
  expect(me.ok()).toBeTruthy()
  return {
    context,
    csrf: payload.csrf_token as string,
    userId: String((await me.json()).user.user_id),
  }
}

const headers = (csrf: string) => ({ 'X-CSRF-Token': csrf })

test('project HTTP lifecycle, role authorization, research links and activity', async () => {
  test.setTimeout(180_000)
  const owner = await principal(OWNER)
  const admin = await principal(ADMIN)
  const member = await principal({
    username: 'e2e-project-member',
    password: 'e2e-project-member-123',
  }, true)
  try {
    const projectsPath = '/api/sydney/workspace/projects'
    const createProject = async (
      context: APIRequestContext, csrf: string, title: string,
      extra: Record<string, unknown> = {},
    ) => {
      const response = await context.post(projectsPath, {
        headers: headers(csrf), data: { title, ...extra },
      })
      expect(response.status(), await response.text()).toBe(200)
      return await response.json() as { project_id: string; org_id?: string }
    }
    const activity = async (context: APIRequestContext, projectId: string) => {
      const response = await context.get(`${projectsPath}/${projectId}/activity`)
      expect(response.status(), await response.text()).toBe(200)
      return (await response.json()).events as {
        action: string; detail: string; actor: string
      }[]
    }

    const projectA = await createProject(owner.context, owner.csrf, 'Prompt 09.1 private A')
    const projectB = await createProject(owner.context, owner.csrf, 'Prompt 09.1 private B')

    const hidden = await admin.context.get(`${projectsPath}/${projectA.project_id}`)
    expect(hidden.status()).toBe(404)
    const hiddenUpdate = await admin.context.patch(`${projectsPath}/${projectA.project_id}`, {
      headers: headers(admin.csrf), data: { objective: 'unauthorized' },
    })
    expect(hiddenUpdate.status()).toBe(404)

    const overviewUpdate = await owner.context.patch(`${projectsPath}/${projectA.project_id}`, {
      headers: headers(owner.csrf),
      data: {
        objective: 'Verify durable work',
        status: 'active',
        next_milestone: 'Review',
        key_questions: ['Does persistence survive reload?'],
      },
    })
    expect(overviewUpdate.status()).toBe(200)

    const create = async (domain: string, body: Record<string, unknown>) => {
      const response = await owner.context.post(
        `${projectsPath}/${projectA.project_id}/${domain}`,
        { headers: headers(owner.csrf), data: body },
      )
      expect(response.status(), await response.text()).toBe(200)
      return await response.json() as Record<string, unknown>
    }
    const task = await create('tasks', { title: 'Test cross-project task' })
    const decision = await create('decisions', { title: 'Test cross-project decision', rationale: 'Evidence' })
    const risk = await create('risks', { title: 'Test cross-project risk', severity: 'high', likelihood: 'medium' })
    const milestone = await create('milestones', { title: 'Test cross-project milestone', target_date: '2026-12-01' })

    const update = async (domain: string, idField: string, record: Record<string, unknown>,
                         body: Record<string, unknown>) => {
      const response = await owner.context.patch(
        `${projectsPath}/${projectA.project_id}/${domain}/${record[idField]}`,
        { headers: headers(owner.csrf), data: body },
      )
      expect(response.status(), await response.text()).toBe(200)
      return await response.json() as Record<string, unknown>
    }
    expect((await update('tasks', 'task_id', task, { status: 'doing' })).status).toBe('doing')
    expect((await update('decisions', 'decision_id', decision, { status: 'decided' })).status).toBe('decided')
    expect((await update('risks', 'risk_id', risk, { status: 'mitigating' })).status).toBe('mitigating')
    expect((await update('milestones', 'milestone_id', milestone, { done: true })).done).toBe(1)

    for (const [domain, record, field, body] of [
      ['tasks', task, 'task_id', { status: 'done' }],
      ['decisions', decision, 'decision_id', { status: 'superseded' }],
      ['risks', risk, 'risk_id', { status: 'closed' }],
      ['milestones', milestone, 'milestone_id', { done: false }],
    ] as const) {
      const response = await owner.context.patch(
        `${projectsPath}/${projectB.project_id}/${domain}/${record[field]}`,
        { headers: headers(owner.csrf), data: body },
      )
      expect(response.status(), `${domain} ID crossed project boundary`).toBe(404)
    }

    const detail = await owner.context.get(`${projectsPath}/${projectA.project_id}`)
    expect(detail.status()).toBe(200)
    const snapshot = await detail.json()
    expect(snapshot.objective).toBe('Verify durable work')
    expect(snapshot.tasks).toHaveLength(1)
    expect(snapshot.decisions).toHaveLength(1)
    expect(snapshot.risks).toHaveLength(1)
    expect(snapshot.milestones[0].done).toBe(1)

    const events = await activity(owner.context, projectA.project_id)
    expect(events.filter(event => event.action === 'project.created')).toHaveLength(1)
    expect(events.filter(event => event.action === 'project.updated')).toHaveLength(1)
    expect(events.find(event => event.action === 'project.created')?.actor).toBe(owner.userId)
    expect(events.find(event => event.action === 'project.updated')?.actor).toBe(owner.userId)
    for (const action of ['task.created', 'decision.created', 'risk.created', 'milestone.created']) {
      expect(events.some(event => event.action === action), `missing ${action}`).toBeTruthy()
      expect(events.find(event => event.action === action)?.actor).toBe(owner.userId)
    }
    for (const [action, record] of [
      ['task.updated', task], ['decision.updated', decision],
      ['risk.updated', risk], ['milestone.completed', milestone],
    ] as const) {
      const event = events.find(candidate =>
        candidate.action === action && candidate.detail === String(
          record.task_id ?? record.decision_id ?? record.risk_id ?? record.milestone_id))
      expect(event?.actor, `${action} must identify the owner`).toBe(owner.userId)
    }

    const orgResponse = await owner.context.post('/api/sydney/orgs', {
      headers: headers(owner.csrf), data: { name: 'Prompt 09.1 roles' },
    })
    expect(orgResponse.status()).toBe(200)
    const org = await orgResponse.json() as { org_id: string }
    for (const [principalInfo, role] of [[admin, 'admin'], [member, 'member']] as const) {
      const added = await owner.context.post(`/api/sydney/orgs/${org.org_id}/members`, {
        headers: headers(owner.csrf),
        data: { user_id: principalInfo.userId, role },
      })
      expect(added.status(), await added.text()).toBe(200)
    }
    const shared = await createProject(owner.context, owner.csrf, 'Prompt 09.1 shared', {
      org_id: org.org_id, visibility: 'org',
    })
    const adminRead = await admin.context.get(`${projectsPath}/${shared.project_id}`)
    expect(adminRead.status()).toBe(200)
    const ownerSharedWrite = await owner.context.patch(`${projectsPath}/${shared.project_id}`, {
      headers: headers(owner.csrf), data: { objective: 'Owner update first' },
    })
    expect(ownerSharedWrite.status()).toBe(200)
    const ownerSharedEvents = await activity(owner.context, shared.project_id)
    expect(ownerSharedEvents.find(event => event.action === 'project.updated')?.actor)
      .toBe(owner.userId)
    const adminWrite = await admin.context.patch(`${projectsPath}/${shared.project_id}`, {
      headers: headers(admin.csrf),
      data: { objective: 'Admin update', actor_id: owner.userId },
    })
    expect(adminWrite.status()).toBe(200)
    const ownerTaskResponse = await owner.context.post(
      `${projectsPath}/${shared.project_id}/tasks`,
      { headers: headers(owner.csrf), data: { title: 'Owner-created shared task' } },
    )
    expect(ownerTaskResponse.status()).toBe(200)
    const ownerTask = await ownerTaskResponse.json() as { task_id: string }
    const memberRead = await member.context.get(`${projectsPath}/${shared.project_id}`)
    expect(memberRead.status()).toBe(200)
    const memberWrite = await member.context.patch(`${projectsPath}/${shared.project_id}`, {
      headers: headers(member.csrf), data: { objective: 'Must not persist' },
    })
    expect(memberWrite.status()).toBe(403)
    const adminTaskResponse = await admin.context.post(`${projectsPath}/${shared.project_id}/tasks`, {
      headers: headers(admin.csrf),
      data: { title: 'Admin can write shared child', actor_id: owner.userId },
    })
    expect(adminTaskResponse.status()).toBe(200)
    const adminTask = await adminTaskResponse.json() as { task_id: string }
    const eventsBeforeDeniedWrites = await activity(admin.context, shared.project_id)
    const memberChildCreate = await member.context.post(`${projectsPath}/${shared.project_id}/tasks`, {
      headers: headers(member.csrf), data: { title: 'Read-only member cannot write' },
    })
    expect(memberChildCreate.status()).toBe(403)
    const memberChildUpdate = await member.context.patch(
      `${projectsPath}/${shared.project_id}/tasks/${adminTask.task_id}`,
      { headers: headers(member.csrf), data: { status: 'done' } },
    )
    expect(memberChildUpdate.status()).toBe(403)
    expect(await activity(admin.context, shared.project_id)).toEqual(eventsBeforeDeniedWrites)

    const adminTaskUpdate = await admin.context.patch(
      `${projectsPath}/${shared.project_id}/tasks/${adminTask.task_id}`,
      { headers: headers(admin.csrf), data: { status: 'doing' } },
    )
    expect(adminTaskUpdate.status()).toBe(200)
    const adminDecisionResponse = await admin.context.post(
      `${projectsPath}/${shared.project_id}/decisions`,
      { headers: headers(admin.csrf), data: { title: 'Admin decision' } },
    )
    expect(adminDecisionResponse.status()).toBe(200)
    const adminDecision = await adminDecisionResponse.json() as { decision_id: string }
    const adminDecisionUpdate = await admin.context.patch(
      `${projectsPath}/${shared.project_id}/decisions/${adminDecision.decision_id}`,
      { headers: headers(admin.csrf), data: { status: 'decided' } },
    )
    expect(adminDecisionUpdate.status()).toBe(200)
    const adminRiskResponse = await admin.context.post(
      `${projectsPath}/${shared.project_id}/risks`,
      { headers: headers(admin.csrf), data: { title: 'Admin risk' } },
    )
    expect(adminRiskResponse.status()).toBe(200)
    const adminRisk = await adminRiskResponse.json() as { risk_id: string }
    const adminRiskUpdate = await admin.context.patch(
      `${projectsPath}/${shared.project_id}/risks/${adminRisk.risk_id}`,
      { headers: headers(admin.csrf), data: { status: 'mitigating' } },
    )
    expect(adminRiskUpdate.status()).toBe(200)
    const adminMilestoneResponse = await admin.context.post(
      `${projectsPath}/${shared.project_id}/milestones`,
      { headers: headers(admin.csrf), data: { title: 'Admin milestone' } },
    )
    expect(adminMilestoneResponse.status()).toBe(200)
    const adminMilestone = await adminMilestoneResponse.json() as { milestone_id: string }
    const adminMilestoneUpdate = await admin.context.patch(
      `${projectsPath}/${shared.project_id}/milestones/${adminMilestone.milestone_id}`,
      { headers: headers(admin.csrf), data: { done: true } },
    )
    expect(adminMilestoneUpdate.status()).toBe(200)

    const sharedEvents = await activity(admin.context, shared.project_id)
    expect(sharedEvents.filter(event => event.action === 'project.created')).toHaveLength(1)
    expect(sharedEvents.filter(event => event.action === 'project.updated')).toHaveLength(1)
    expect(sharedEvents.find(event => event.action === 'project.created')?.actor).toBe(owner.userId)
    expect(sharedEvents.find(event => event.action === 'project.updated')?.actor).toBe(admin.userId)
    for (const [action, id] of [
      ['task.created', ownerTask.task_id],
      ['task.created', adminTask.task_id],
      ['task.updated', adminTask.task_id],
      ['decision.created', adminDecision.decision_id],
      ['decision.updated', adminDecision.decision_id],
      ['risk.created', adminRisk.risk_id],
      ['risk.updated', adminRisk.risk_id],
      ['milestone.created', adminMilestone.milestone_id],
      ['milestone.completed', adminMilestone.milestone_id],
    ]) {
      const event = sharedEvents.find(candidate =>
        candidate.action === action && candidate.detail === id)
      const expectedActor = id === ownerTask.task_id ? owner.userId : admin.userId
      expect(event?.actor, `${action} for ${id}`).toBe(expectedActor)
    }

    const invalidProjectMission = await admin.context.post('/api/v5/research/missions', {
      headers: headers(admin.csrf),
      data: { question: 'Must reject private project', project_id: projectA.project_id },
    })
    expect(invalidProjectMission.status()).toBe(404)

    const createdMission = await admin.context.post('/api/v5/research/missions', {
      headers: headers(admin.csrf),
      data: { question: 'Verify project linkage', project_id: shared.project_id },
    })
    expect(createdMission.status(), await createdMission.text()).toBe(201)
    const mission = ((await createdMission.json()).mission) as { id?: string; mission_id?: string; project_id?: string }
    const missionId = String(mission.mission_id ?? mission.id)
    expect(mission.project_id).toBe(shared.project_id)
    const missionRead = await admin.context.get(`/api/v5/research/missions/${missionId}`)
    expect((await missionRead.json()).mission.project_id).toBe(shared.project_id)

    const nonOwnerLink = await member.context.patch(`/api/v5/research/missions/${missionId}/project`, {
      headers: headers(member.csrf), data: { project_id: shared.project_id },
    })
    expect([403, 404]).toContain(nonOwnerLink.status())
    const relink = await admin.context.patch(`/api/v5/research/missions/${missionId}/project`, {
      headers: headers(admin.csrf), data: { project_id: projectA.project_id },
    })
    expect(relink.status()).toBe(404)
    const unlink = await admin.context.patch(`/api/v5/research/missions/${missionId}/project`, {
      headers: headers(admin.csrf), data: { project_id: null },
    })
    expect(unlink.status()).toBe(200)
    expect((await unlink.json()).mission.project_id).toBeNull()
  } finally {
    await Promise.all([owner.context.dispose(), admin.context.dispose(), member.context.dispose()])
  }
})

test('browser project drafts save, reopen, and retain child forms on write failure', async ({ page }) => {
  test.setTimeout(90_000)
  await page.goto('/projects')
  await page.locator('input[autocomplete="username"]').fill(OWNER.username)
  await page.locator('input[type="password"]').first().fill(OWNER.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  await expect(page.getByRole('heading', { name: 'Projects', exact: true })).toBeVisible({ timeout: 60_000 })
  const onboarding = page.locator('.command-overlay.onboarding')
  if (await onboarding.isVisible().catch(() => false)) {
    const skip = page.locator('.onboarding-actions button:has-text("Skip")')
    if (await skip.count()) await skip.first().click()
    await expect(onboarding).toBeHidden({ timeout: 10_000 })
  }

  const projectName = `Prompt 09.1 browser ${Date.now()}`
  await page.getByLabel('Project name').fill(projectName)
  await page.getByLabel('Project description').fill('Browser acceptance journey')
  await page.getByRole('button', { name: 'Create project' }).click()
  await expect(page.locator('.workspace-heading h2')).toHaveText(projectName)

  await page.getByLabel('Objective').fill('Keep overview edits responsive')
  const projectStatus = page.locator('.workspace-overview-grid').getByLabel('Project status')
  await projectStatus.selectOption('active')
  await page.getByLabel('Next milestone').fill('Acceptance')
  await page.getByLabel('One question per line').fill('Does reload preserve this?\nCan failure be retried?')
  const projectResponse = await page.request.get('/api/sydney/workspace/projects')
  const projectId = ((await projectResponse.json()).projects as {
    project_id: string; title: string
  }[]).find(project => project.title === projectName)?.project_id
  expect(projectId).toBeTruthy()
  const projectPatch = new RegExp(`/api/sydney/workspace/projects/${projectId}$`)
  const failProjectSave = async (route: any) => {
    if (route.request().method() === 'PATCH') {
      await route.fulfill({ status: 503, contentType: 'application/json',
        body: JSON.stringify({ detail: 'Simulated overview save failure' }) })
    } else await route.continue()
  }
  await page.route(projectPatch, failProjectSave)
  await page.getByRole('button', { name: 'Save project overview' }).click()
  await expect(page.getByLabel('Objective')).toHaveValue('Keep overview edits responsive')
  await expect(page.getByText('Save failed. Your changes are still here.')).toBeVisible()
  await page.unroute(projectPatch, failProjectSave)
  await page.getByRole('button', { name: 'Save project overview' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Close project workspace' }).click()
  await page.reload()
  const card = page.locator('.project-card').filter({ hasText: projectName })
  await expect(card).toBeVisible()
  await card.getByRole('button', { name: /Open workspace/ }).click()
  await expect(page.getByLabel('Objective')).toHaveValue('Keep overview edits responsive')
  await expect(page.locator('.workspace-overview-grid').getByLabel('Project status')).toHaveValue('active')
  await expect(page.getByLabel('Next milestone')).toHaveValue('Acceptance')
  await expect(page.getByLabel('One question per line')).toHaveValue(
    'Does reload preserve this?\nCan failure be retried?',
  )

  const failNextPost = async (suffix: string) => {
    const matcher = new RegExp(`${suffix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`)
    const handler = async (route: any) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({ status: 503, contentType: 'application/json',
          body: JSON.stringify({ detail: 'Simulated acceptance failure' }) })
      } else {
        await route.continue()
      }
    }
    await page.route(matcher, handler)
    return async () => page.unroute(matcher, handler)
  }
  const failNextPatch = async (suffix: string) => {
    const matcher = new RegExp(`${suffix}$`)
    const handler = async (route: any) => {
      if (route.request().method() === 'PATCH') {
        await route.fulfill({ status: 503, contentType: 'application/json',
          body: JSON.stringify({ detail: 'Simulated update failure' }) })
      } else {
        await route.continue()
      }
    }
    await page.route(matcher, handler)
    return async () => page.unroute(matcher, handler)
  }

  await page.getByRole('tab', { name: /Board/ }).click()
  const taskInput = page.getByLabel('New task title')
  await taskInput.fill('Retry this task after failure')
  let removeFailure = await failNextPost('/tasks')
  await page.getByRole('button', { name: 'Add task' }).click()
  await expect(taskInput).toHaveValue('Retry this task after failure')
  await removeFailure()
  await page.getByRole('button', { name: 'Add task' }).click()
  await expect(page.locator('.board-card-title')).toContainText('Retry this task after failure')
  const taskStatus = page.getByLabel('Move Retry this task after failure')
  removeFailure = await failNextPatch('/tasks/[^/]+')
  await taskStatus.selectOption('done')
  await expect(taskStatus).toHaveValue('todo')
  await removeFailure()
  await taskStatus.selectOption('doing')
  await expect(taskStatus).toHaveValue('doing')

  await page.getByRole('tab', { name: /Decisions/ }).click()
  const decisionInput = page.getByLabel('Decision or question')
  await decisionInput.fill('Keep this decision draft')
  const rationaleInput = page.getByLabel('Rationale / context')
  await rationaleInput.fill('Retry after the service recovers')
  removeFailure = await failNextPost('/decisions')
  await page.getByRole('button', { name: 'Log decision' }).click()
  await expect(decisionInput).toHaveValue('Keep this decision draft')
  await expect(rationaleInput).toHaveValue('Retry after the service recovers')
  await removeFailure()
  await page.getByRole('button', { name: 'Log decision' }).click()
  await expect(page.locator('.record-card')).toContainText('Keep this decision draft')

  await page.getByRole('tab', { name: /Risks/ }).click()
  const riskInput = page.getByLabel('Risk')
  await riskInput.fill('Keep this risk draft')
  const mitigationInput = page.getByLabel('Mitigation')
  await mitigationInput.fill('Retain mitigation text')
  removeFailure = await failNextPost('/risks')
  await page.getByRole('button', { name: 'Add risk' }).click()
  await expect(riskInput).toHaveValue('Keep this risk draft')
  await expect(mitigationInput).toHaveValue('Retain mitigation text')
  await removeFailure()
  await page.getByRole('button', { name: 'Add risk' }).click()
  await expect(page.locator('.record-card')).toContainText('Keep this risk draft')

  await page.getByRole('tab', { name: /Timeline/ }).click()
  const milestoneInput = page.getByLabel('Checkpoint')
  await milestoneInput.fill('Keep this milestone draft')
  const dateInput = page.getByLabel('Target date')
  await dateInput.fill('2026-12-10')
  removeFailure = await failNextPost('/milestones')
  await page.getByRole('button', { name: 'Add milestone' }).click()
  await expect(milestoneInput).toHaveValue('Keep this milestone draft')
  await expect(dateInput).toHaveValue('2026-12-10')
  await removeFailure()
  await page.getByRole('button', { name: 'Add milestone' }).click()
  await expect(page.locator('.milestone-list')).toContainText('Keep this milestone draft')

  await page.reload()
  const persistedCard = page.locator('.project-card').filter({ hasText: projectName })
  await persistedCard.getByRole('button', { name: /Open workspace/ }).click()
  await page.getByRole('tab', { name: /Board/ }).click()
  await expect(page.locator('.board-card-title')).toContainText('Retry this task after failure')
  await page.getByRole('tab', { name: /Decisions/ }).click()
  await expect(page.locator('.record-card')).toContainText('Keep this decision draft')
  await page.getByRole('tab', { name: /Risks/ }).click()
  await expect(page.locator('.record-card')).toContainText('Keep this risk draft')
  await page.getByRole('tab', { name: /Timeline/ }).click()
  await expect(page.locator('.milestone-list')).toContainText('Keep this milestone draft')

  const projectListResponse = await page.request.get('/api/sydney/workspace/projects')
  const projects = (await projectListResponse.json()).projects as {
    project_id: string; title: string
  }[]
  const savedProject = projects.find(project => project.title === projectName)
  expect(savedProject).toBeTruthy()
  const meResponse = await page.request.get('/api/auth/me')
  const csrf = (await meResponse.json()).csrf_token as string
  const missionResponse = await page.request.post('/api/v5/research/missions', {
    headers: { 'X-CSRF-Token': csrf },
    data: { question: 'Verify the Research UI project link', title: 'Prompt 09.1 research UI link' },
  })
  expect(missionResponse.status(), await missionResponse.text()).toBe(201)
  await page.goto('/research')
  await expect(page.getByRole('heading', { name: 'Research', exact: true })).toBeVisible()
  await page.getByRole('button', { name: /Prompt 09.1 research UI link/ }).click()
  const missionProject = page.locator('.src-meta dd').nth(2)
  await expect(missionProject).toHaveText('Not linked')
  await page.getByLabel('Link mission to project').selectOption(savedProject!.project_id)
  await expect(missionProject).toHaveText(projectName)
  await page.reload()
  await page.getByRole('button', { name: /Prompt 09.1 research UI link/ }).click()
  await expect(page.locator('.src-meta dd').nth(2)).toHaveText(projectName)
  expect(await page.evaluate(() => [
    'atlas.projects', 'atlas.tasks', 'atlas.decisions', 'atlas.risks', 'atlas.milestones',
  ].some(key => localStorage.getItem(key) !== null))).toBe(false)

  await page.request.post('/api/auth/logout')
  await page.goto('/projects')
  await expect(page.locator('input[autocomplete="username"]')).toBeVisible()
  await page.locator('input[autocomplete="username"]').fill(ADMIN.username)
  await page.locator('input[type="password"]').first().fill(ADMIN.password)
  await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
  await expect(page.getByRole('heading', { name: 'Projects', exact: true })).toBeVisible()
  await expect(page.locator('.project-card')).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText(projectName)
})

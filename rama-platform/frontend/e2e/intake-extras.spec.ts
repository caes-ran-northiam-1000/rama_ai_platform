// Intake extras — rename, archive, list filter, snapshot content,
// flat documents endpoint. Real FastAPI backend via request context.
import { test, expect } from '@playwright/test'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

let CSRF = ''
const H = () => ({ 'X-CSRF-Token': CSRF })

async function login(request: any) {
  const li = await request.post('/api/auth/login', { data: {
    username: USER.username, password: USER.password } })
  expect(li.status(), await li.text()).toBeLessThan(300)
  CSRF = (await li.json()).csrf_token ?? ''
  expect(CSRF).toBeTruthy()
}

test.describe.configure({ mode: 'serial' })

test('intake extras: rename, q filter, archive, content, flat documents', async ({ request }) => {
  test.setTimeout(120_000)
  await login(request)

  // register two api-kind sources (no fetch needed)
  const mk = async (name: string, uri: string) => {
    const r = await request.post('/api/v5/intake/sources', {
      data: { kind: 'api', uri, name, visibility: 'private' }, headers: H() })
    expect(r.status(), `${name}: ${await r.text()}`).toBe(201)
    return (await r.json()).source_id as string
  }
  const idA = await mk(`extras-a-${Date.now()}`, 'api://extras/a')
  const idB = await mk(`extras-b-${Date.now()}`, 'api://extras/b')

  // PATCH rename
  const rn = await request.patch(`/api/v5/intake/sources/${idA}`,
    { data: { name: 'extras-renamed' }, headers: H() })
  expect(rn.status(), await rn.text()).toBe(200)
  expect((await rn.json()).name).toBe('extras-renamed')

  // ?q= server-side filter
  const q = await request.get('/api/v5/intake/sources?q=extras-renamed')
  expect(q.ok()).toBeTruthy()
  const qNames = JSON.stringify(await q.json())
  expect(qNames).toContain('extras-renamed')
  expect(qNames).not.toContain(idB.slice(0, 12))

  // phase field present
  const one = await request.get(`/api/v5/intake/sources/${idA}`)
  expect((await one.json()).phase).toBe('registered')

  // content on api kind -> honest unsupported (non-http uri)
  const ct = await request.get(`/api/v5/intake/sources/${idA}/content`)
  expect(ct.ok()).toBeTruthy()
  expect((await ct.json()).status).toBe('unsupported')

  // archive hides from default list, restores with prior status
  const ar = await request.post(`/api/v5/intake/sources/${idA}/archive`,
    { data: { archived: true }, headers: H() })
  expect(ar.status(), await ar.text()).toBe(200)
  const list = await (await request.get('/api/v5/intake/sources')).json()
  expect(JSON.stringify(list)).not.toContain(idA)
  const un = await request.post(`/api/v5/intake/sources/${idA}/archive`,
    { data: { archived: false }, headers: H() })
  expect(un.status()).toBe(200)
  expect((await un.json()).status).toBe('proposed')

  // flat documents endpoint exists and is a list
  const docs = await request.get('/api/knowledge/documents')
  expect(docs.ok(), await docs.text()).toBeTruthy()
  expect(Array.isArray(await docs.json())).toBeTruthy()

  // cleanup
  for (const id of [idA, idB])
    await request.delete(`/api/v5/intake/sources/${id}`, { headers: H() })
})

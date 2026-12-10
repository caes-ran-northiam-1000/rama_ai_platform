// RG-D.2.3-B — real two-principal authorization against KNOWN resources.
import { test, expect, request as apiRequest } from '@playwright/test'
import { ensureFixtures } from './fixtures'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
const __dirname = dirname(fileURLToPath(import.meta.url))

const A = { username: 'e2e-user', password: 'e2e-pass-123' }
const B = { username: 'e2e-user2', email: 'e2e2@test.local',
            password: 'e2e-pass-456' }

async function session(request: any, u: any) {
  const r = await request.post('/api/auth/login', { data: {
    username: u.username, password: u.password } })
  if (r.status() >= 300) return null
  return (await r.json()).csrf_token ?? ''
}

test('slice F: principal B denied principal A asset metadata + bytes',
     async ({ request }) => {
  test.setTimeout(300_000)
  ensureFixtures()
  const fx = process.env.RAMA_E2E_DATA
    ? join(process.env.RAMA_E2E_DATA, 'fixtures')
    : join(__dirname, '..', '..', 'e2e-data', 'fixtures')

  // --- principal A: login, collection, ingest md fixture ---
  const csrfA = await session(request, A)
  expect(csrfA).toBeTruthy()
  const H = { 'X-CSRF-Token': csrfA }
  const col = await request.post('/api/knowledge/collections', {
    headers: H, data: { name: 'Authz E2E', scope: 'personal' } })
  const colId = (await col.json()).collection_id
    ?? (await col.clone().json()).collection?.collection_id
  const src = await request.post('/api/v5/intake/sources', {
    headers: H,
    data: { kind: 'local_doc', uri: join(fx, 'multimodal.md'),
            name: 'multimodal.md' } })
  const sid = (await src.json()).source_id
    ?? (await src.clone().json()).source?.source_id
  for (const [action, body] of [
      ['capture', {}], ['import', { collection_id: colId }], ['index', {}]]) {
    const r = await request.post(
      `/api/v5/intake/sources/${sid}/${action}`, { headers: H, data: body })
    expect(r.status(), await r.text()).toBeLessThan(300)
  }
  // discover A's real document_id + asset_id + url
  const docs = await request.get(
    `/api/knowledge/collections/${colId}/documents`)
  const docsBody = await docs.json()
  const docId = docsBody.documents?.[0]?.document_id
    ?? docsBody[0]?.document_id
  expect(docId).toBeTruthy()
  // /index only enqueues the job — poll until assets actually land
  const { waitForDocumentAssets } = await import('./fixtures')
  const ab = { assets: await waitForDocumentAssets(request, docId) }
  const assetId = ab.assets[0].asset_id
  const assetUrl = ab.assets[0].url

  // --- principal B: independent session ---
  const browser2 = await apiRequest.newContext({ baseURL: process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899' })
  // B registers/logs in on its own context (fresh cookies)
  const reg = await browser2.post('/api/auth/register', { data: {
    first_name: 'E2E', last_name: 'Two', username: B.username,
    email: B.email, password: B.password,
    confirm_password: B.password } })
  let loginResp = reg
  if (reg.status() >= 300) {
    loginResp = await browser2.post('/api/auth/login', { data: {
      username: B.username, password: B.password } })
  }
  expect(loginResp.status(), 'principal B auth must succeed').toBeLessThan(300)
  // PROVE B is authenticated BEFORE any denial assertion — an
  // unauthenticated 404 is not authorization evidence.
  const bMe = await browser2.get('/api/auth/me')
  expect(bMe.ok(), 'principal B must be authenticated').toBeTruthy()
  const bMeBody = await bMe.json()
  const bName = bMeBody.user?.username ?? bMeBody.username
  expect(bName).toBe(B.username)

  // B must NOT see A's document assets nor fetch A's asset bytes
  const bDocs = await browser2.get(`/api/v5/documents/${docId}/assets`)
  expect([403, 404]).toContain(bDocs.status())
  const bBytes = await browser2.get(assetUrl)
  expect([403, 404]).toContain(bBytes.status())
  const bMeta = await browser2.get(`/api/v5/assets/${assetId}/meta`)
  expect([403, 404]).toContain(bMeta.status())
  await browser2.dispose()
})

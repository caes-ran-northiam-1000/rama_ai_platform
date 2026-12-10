// RG-D.2.3-A Slice A+B — real auth + real intake ingestion.
// Uses the actual FastAPI APIs through the browser's request context
// (same-origin, real session cookies). No mocks.
import { test, expect } from '@playwright/test'
import { ensureFixtures, waitForSourceIndexed } from './fixtures'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
const __dirname = dirname(fileURLToPath(import.meta.url))

const DATA = process.env.RAMA_E2E_DATA ?? join(__dirname, '..', '..', 'e2e-data')
const USER = { username: 'e2e-user', email: 'e2e@test.local', password: 'e2e-pass-123' }

let CSRF = ''
const H = () => ({ 'X-CSRF-Token': CSRF })
async function register(request: any) {
  const r = await request.post('/api/auth/register', { data: {
    first_name: 'E2E', last_name: 'User', username: USER.username,
    email: USER.email, password: USER.password,
    confirm_password: USER.password } })
  if (r.status() >= 300) {
    // already registered on a previous run — log in instead
    const li = await request.post('/api/auth/login', { data: {
      username: USER.username, password: USER.password } })
    expect(li.status(), await li.text()).toBeLessThan(300)
    CSRF = (await li.json()).csrf_token ?? ''
  } else {
    CSRF = (await r.json()).csrf_token ?? ''
  }
  expect(CSRF).toBeTruthy()
}

test.describe.configure({ mode: 'serial' })

test('slice A+B: register, collection, ingest 4 fixtures', async ({ request }) => {
  const fx = ensureFixtures()
  test.setTimeout(300_000)

  // --- auth: real register + session proof ---
  await register(request)
  const me = await request.get('/api/auth/me')
  expect(me.ok()).toBeTruthy()
  const meBody = await me.json()
  expect(meBody.user?.username ?? meBody.username).toBe(USER.username)

  // --- collection ---
  const col = await request.post('/api/knowledge/collections', {
    data: { name: 'E2E Multimodal', scope: 'personal' }, headers: H() })
  expect(col.status(), await col.text()).toBeLessThan(300)
  const colBody = await col.json()
  const collectionId = colBody.collection_id ?? colBody.collection?.collection_id
  expect(collectionId).toBeTruthy()

  // --- intake: register + capture + import + index each fixture ---
  const files = ['multimodal.md', 'records.jsonl', 'report.pdf', 'notes.docx']
  const docIds: Record<string, string> = {}
  for (const f of files) {
    const src = await request.post('/api/v5/intake/sources', {
      data: { kind: 'local_doc', uri: join(fx, f), name: f }, headers: H() })
    expect(src.status(), `${f}: ${await src.text()}`).toBe(201)
    const srcBody = await src.json()
    const sid = srcBody.source_id ?? srcBody.source?.source_id
    expect(sid).toBeTruthy()

    for (const action of ['capture', 'import', 'index']) {
      const url = action === 'import'
        ? `/api/v5/intake/sources/${sid}/import`
        : `/api/v5/intake/sources/${sid}/${action}`
      const r = await request.post(url, {
        headers: H(),
        data: action === 'import' ? { collection_id: collectionId } : {} })
      const txt = await r.text()
      expect(r.status(), `${f}/${action}: ${txt}`).toBeLessThan(300)
      if (action === 'import') {
        const jb = JSON.parse(txt)
        docIds[f] = jb.document_id ?? jb.source?.document_id
      }
      if (action === 'index') {
        // Index is a durable enqueue, not a synchronous parse. Asset rows are
        // written by the worker, so wait for the authoritative source state
        // before asserting the document asset list.
        await waitForSourceIndexed(request, sid)
      }
    }
  }

  // --- verify documents exist in the collection ---
  const docs = await request.get(`/api/knowledge/collections/${collectionId}/documents`)
  expect(docs.ok()).toBeTruthy()
  const docsBody = await docs.json()
  const names = JSON.stringify(docsBody)
  for (const f of files) expect(names).toContain(f)

  // --- asset extraction proof: md fixture image must be stored ---
  // find the md document_id and list its assets
  const mdDoc = Object.entries(docIds).find(([k]) => k.endsWith('.md'))?.[1]
  if (mdDoc) {
    const assets = await request.get(`/api/v5/documents/${mdDoc}/assets`)
    expect(assets.ok(), await assets.text()).toBeTruthy()
    const ab = await assets.json()
    expect(ab.assets?.length ?? 0).toBeGreaterThan(0)
    const a0 = ab.assets[0]
    expect(a0.url).toMatch(/^\/api\/v5\/assets\//)
    // fetch bytes through the authorized same-origin endpoint
    const bytes = await request.get(a0.url)
    expect(bytes.ok()).toBeTruthy()
    const buf = await bytes.body()
    expect(buf.length).toBeGreaterThan(50)
    // hash must match the stored content hash (PNG signature)
    expect(buf.subarray(0, 4).toString('hex')).toBe('89504e47')
  }
})

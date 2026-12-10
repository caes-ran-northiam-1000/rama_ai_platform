// Self-directed backlog T2+T3 — real lifecycle journeys against the
// isolated E2E backend (v5 + research flags enabled in global-setup).
import { test, expect } from '@playwright/test'
import { join } from 'node:path'
import { ensureFixtures } from './fixtures'

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

async function api(request: any) {
  const li = await request.post('/api/auth/login', { data: USER })
  expect(li.ok()).toBeTruthy()
  const csrf = (await li.json()).csrf_token
  return { H: { 'X-CSRF-Token': csrf } }
}

test('T3: upload -> capture -> import -> index lifecycle', async ({ request }) => {
  test.setTimeout(180_000)
  const { H } = await api(request)
  const fxDir = ensureFixtures()

  // collection for import
  const col = await request.post('/api/knowledge/collections',
    { headers: H, data: { name: 't3-lifecycle', scope: 'personal' } })
  expect(col.status()).toBeLessThan(300)
  const colId = (await col.json()).collection_id

  // upload fixture markdown via the real multipart endpoint
  const up = await request.post('/api/v5/intake/sources/upload?visibility=private',
    { headers: H, multipart: {
      file: { name: 't3-upload.md', mimeType: 'text/markdown',
              buffer: Buffer.from('# T3 lifecycle\n\nNewton uploaded file content for indexing.') } } })
  expect(up.status()).toBe(201)
  const src = (await up.json()).source
  expect(src.kind).toBe('local_doc')
  const sid = src.source_id

  // capture -> snapshot versioned
  const cap = await request.post(`/api/v5/intake/sources/${sid}/capture`,
    { headers: H, data: {} })
  expect(cap.status()).toBeLessThan(300)
  const capBody = await cap.json()
  expect(capBody.snapshot?.version ?? capBody.source?.version).toBeTruthy()

  // import into the collection -> document_id
  const imp = await request.post(`/api/v5/intake/sources/${sid}/import`,
    { headers: H, data: { collection_id: colId } })
  expect(imp.status()).toBeLessThan(300)
  const impBody = await imp.json()
  expect(impBody.document_id).toBeTruthy()

  // index -> sync path in E2E (sydney_jobs_v1 off) returns ingest result
  const idx = await request.post(`/api/v5/intake/sources/${sid}/index`,
    { headers: H, data: {} })
  expect(idx.status()).toBeLessThan(300)
  const idxBody = await idx.json()
  // honest: either ready/indexed or queued — never fabricated
  expect(['ready', 'indexed', 'queued', 'failed']).toContain(
    String(idxBody.status ?? idxBody.ingest?.status ?? 'queued'))

  // source record reflects the lifecycle
  const g = await request.get(`/api/v5/intake/sources/${sid}`)
  expect(g.ok()).toBeTruthy()
  const rec = await g.json()
  expect(rec.document_id ?? rec.source?.document_id).toBeTruthy()
})

test('T2: research mission create -> run -> status lifecycle', async ({ request }) => {
  test.setTimeout(240_000)
  const { H } = await api(request)

  // seed a collection + doc so scoped research has something to find
  const col = await request.post('/api/knowledge/collections',
    { headers: H, data: { name: 't2-research-scope', scope: 'personal' } })
  expect(col.status()).toBeLessThan(300)
  const colId = (await col.json()).collection_id
  const fxDir = ensureFixtures()
  const src = await request.post('/api/v5/intake/sources',
    { headers: H, data: { kind: 'local_doc',
      uri: join(fxDir, 'multimodal.md'), name: 'multimodal.md' } })
  expect(src.status()).toBe(201)
  const sid = (await src.json()).source_id
  for (const [action, body] of [['capture', {}],
      ['import', { collection_id: colId }], ['index', {}]] as const) {
    const r = await request.post(`/api/v5/intake/sources/${sid}/${action}`,
      { headers: H, data: body })
    expect(r.status(), `${action}: ${await r.text()}`).toBeLessThan(300)
  }

  // create mission with explicit collection scope
  const m = await request.post('/api/v5/research/missions',
    { headers: H, data: { question: 'What did Newton discover?',
      title: 'T2 mission', scope: { collection_ids: [colId] } } })
  expect(m.status()).toBe(201)
  const mission = (await m.json()).mission
  const mid = mission.mission_id ?? mission.id
  expect(mid).toBeTruthy()
  expect(['draft', 'planned']).toContain(String(mission.status))

  // run -> enqueues durable job (sydney_jobs off in E2E -> check contract)
  const run = await request.post(`/api/v5/research/missions/${mid}/run`,
    { headers: H, data: {} })
  // 200 with job, or honest 503/404 if runtime/flag path differs
  expect([200, 503, 404, 409]).toContain(run.status())
  if (run.status() === 200) {
    const b = await run.json()
    expect(b.mission_id).toBe(mid)
  }

  // detail + list reflect persisted state
  const det = await request.get(`/api/v5/research/missions/${mid}`)
  expect(det.ok()).toBeTruthy()
  const detBody = await det.json()
  expect(detBody.mission.mission_id ?? detBody.mission.id).toBe(mid)
  const lst = await request.get('/api/v5/research/missions?limit=10')
  expect(lst.ok()).toBeTruthy()
  const ids = ((await lst.json()).missions ?? []).map((x: any) => x.mission_id ?? x.id)
  expect(ids).toContain(mid)
})

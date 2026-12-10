// Plan 11 RG-00 — Universal Content Engine journeys (real backend).
// J1: intake source → canonical document (provenance survives reload)
// J4: transform contract → new revision, honest failure
// J5: production exports PDF/DOCX/XLSX are real files
// J6: renderer coverage — every protocol type has a disposition
// J7: authz isolation on documents + from-source
import { expect, request, test } from '@playwright/test'
import { writeFileSync, mkdirSync, readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
const __dirname = dirname(fileURLToPath(import.meta.url))
const DATA = process.env.RAMA_E2E_DATA ??
  join(__dirname, '..', '..', 'e2e-data')

const BASE = process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899'
const USER = { username: 'e2e-user', password: 'e2e-pass-123' }

async function principal(creds = USER, register = false) {
  const context = await request.newContext({ baseURL: BASE })
  if (register) {
    const r = await context.post('/api/auth/register', {
      data: { ...creds, email: `${creds.username}@test.local`,
        first_name: 'E2E', last_name: 'CE',
        confirm_password: creds.password } })
    expect(r.status(), await r.text()).toBe(200)
  }
  const login = await context.post('/api/auth/login', { data: creds })
  expect(login.status(), await login.text()).toBe(200)
  const payload = await login.json()
  return { context, csrf: payload.csrf_token as string }
}
const hdr = (p: { csrf: string }) => ({ 'X-CSRF-Token': p.csrf })

test('J1: source → extraction → canonical document → reload provenance', async () => {
  test.setTimeout(120_000)
  const alice = await principal()
  // real intake: upload markdown → capture → from-source document
  const md = '# Spec\n\nBody text here.\n\n- one\n- two\n\n| A | B |\n|---|---|\n| 1 | 2 |\n'
  const fxDir = join(DATA, 'fixtures')
  mkdirSync(fxDir, { recursive: true })
  const fpath = join(fxDir, 'ce-spec.md')
  writeFileSync(fpath, md)
  const up = await alice.context.post('/api/v5/intake/sources', {
    headers: hdr(alice),
    data: { kind: 'local_doc', uri: fpath, name: 'ce-spec.md' } })
  expect(up.status(), await up.text()).toBe(201)
  const uj = await up.json()
  const sid = (uj.source_id ?? uj.source?.source_id) as string
  const cap = await alice.context.post(
    `/api/v5/intake/sources/${sid}/capture`, { headers: hdr(alice) })
  expect(cap.status(), await cap.text()).toBe(200)

  const doc = await alice.context.post('/api/v5/documents/from-source', {
    headers: hdr(alice), data: { source_id: sid, title: 'Spec doc' } })
  expect(doc.status(), await doc.text()).toBe(200)
  const d = await doc.json()
  const types = d.blocks.map((b: any) => b.type)
  expect(types).toContain('heading')
  expect(types).toContain('list')
  expect(types).toContain('table')
  // provenance on every block
  for (const b of d.blocks) {
    expect(b.provenance?.origin).toBe('extraction')
    expect(b.provenance?.source_id).toBe(sid)
    expect(b.provenance?.extraction?.method).toBeTruthy()
  }
  // reload → identical blocks (persistence roundtrip)
  const g = await alice.context.get(`/api/v5/documents/${d.document_id}`)
  expect((await g.json()).blocks).toEqual(d.blocks)
})

test('J4: transform → new revision; unsupported → honest, doc intact', async () => {
  test.setTimeout(60_000)
  const alice = await principal()
  const c = await alice.context.post('/api/v5/documents', {
    headers: hdr(alice), data: { title: 'T', blocks: [
      { type: 'paragraph', text: 'keep me' },
      { type: 'table', data: { columns: ['A'], rows: [['1']] } },
    ] } })
  const did = (await c.json()).document_id as string

  const ops = await alice.context.get('/api/v5/documents/transforms')
  expect((await ops.json()).operations).toContain('to_text')

  const t = await alice.context.post(
    `/api/v5/documents/${did}/transform`,
    { headers: hdr(alice), data: { operation: 'to_text' } })
  const tj = await t.json()
  expect(tj.status).toBe('partial')
  expect(tj.lossy).toBe(true)
  expect(tj.revision).toBe(2)
  const after = await (await alice.context.get(
    `/api/v5/documents/${did}`)).json()
  expect(after.blocks.every((b: any) => b.type !== 'table')).toBe(true)
  // lineage recorded
  expect(after.blocks[0].provenance.transform_chain?.length).toBeGreaterThan(0)

  const bad = await alice.context.post(
    `/api/v5/documents/${did}/transform`,
    { headers: hdr(alice), data: { operation: 'bogus' } })
  expect((await bad.json()).status).toBe('unsupported')
  const still = await (await alice.context.get(
    `/api/v5/documents/${did}`)).json()
  expect(still.revision).toBe(2) // untouched
})

test('J5: PDF/DOCX/XLSX exports are real parseable files', async () => {
  test.setTimeout(60_000)
  const alice = await principal()
  const c = await alice.context.post('/api/v5/documents', {
    headers: hdr(alice), data: { title: 'Export', blocks: [
      { type: 'heading', text: 'H', data: { level: 1 } },
      { type: 'paragraph', text: 'Body text.' },
      { type: 'table', data: { columns: ['K', 'V'],
        rows: [['a', '1'], ['b', '2']] } },
    ] } })
  const did = (await c.json()).document_id as string
  for (const [fmt, magic] of [['pdf', '%PDF'], ['docx', 'PK'],
                              ['xlsx', 'PK']]) {
    const e = await alice.context.get(
      `/api/v5/documents/${did}/export?format=${fmt}`)
    expect(e.status(), fmt).toBe(200)
    const body = await e.body()
    expect(body.subarray(0, magic.length).toString(), fmt)
      .toBe(magic)
    expect(e.headers()['content-disposition']).toContain('attachment')
  }
})

test('J6: renderer coverage — protocol types all have dispositions', async () => {
  // backend truth: BLOCK_TYPES inventory vs frontend registry is a
  // source-level contract; assert the registry covers the full set by
  // checking the built artifact contains every type's renderer marker.
  const proto = readFileSync(join(__dirname, '../../backend/rama_server/v5/content/protocol.py'), 'utf8')
  const m = proto.match(/BLOCK_TYPES = frozenset\(\{([\s\S]*?)\}\)/)
  expect(m, 'BLOCK_TYPES found').toBeTruthy()
  const types = [...m![1].matchAll(/"([a-z_]+)"/g)].map(x => x[1])
  expect(types.length).toBeGreaterThan(40)
  const rb = readFileSync(join(__dirname, '../src/components/chat/RichBlocks.tsx'), 'utf8')
  // every type must appear as a registry key or be handled by the
  // unknown fallback — explicit dispositions added in RG-C
  const registry = rb.match(/const REGISTRY[^]*?= \{([\s\S]*?)\n\}/)
  expect(registry).toBeTruthy()
  const keys = new Set([...registry![1].matchAll(/^\s*([a-z_]+):/gm)]
    .map(x => x[1]))
  const missing = types.filter(t => !keys.has(t) && t !== 'unknown')
  expect(missing, `types without explicit renderer: ${missing}`)
    .toEqual([])
})

test('J7: authz — bob cannot see/mutate alice documents or sources', async () => {
  test.setTimeout(60_000)
  const alice = await principal()
  const bob = await principal({ username: 'e2e-ce-bob',
    password: 'e2e-ce-bob-pass-1' }, true)
  const c = await alice.context.post('/api/v5/documents', {
    headers: hdr(alice), data: { title: 'Private', blocks: [
      { type: 'paragraph', text: 'secret' } ] } })
  const did = (await c.json()).document_id as string
  for (const [method, url] of [
    ['GET', `/api/v5/documents/${did}`],
    ['PUT', `/api/v5/documents/${did}`],
    ['DELETE', `/api/v5/documents/${did}`],
    ['GET', `/api/v5/documents/${did}/export?format=pdf`],
    ['POST', `/api/v5/documents/${did}/transform`],
  ] as const) {
    const r = await bob.context.fetch(url, {
      method, headers: { ...hdr(bob), 'Content-Type': 'application/json' },
      data: method === 'PUT' ? { title: 'x' }
        : method === 'POST' ? { operation: 'to_text' } : undefined })
    expect(r.status(), `${method} ${url}`).toBe(404)
  }
  const list = await (await bob.context.get('/api/v5/documents')).json()
  expect(list.items.map((i: any) => i.document_id)).not.toContain(did)
})

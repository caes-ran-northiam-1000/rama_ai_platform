// Plan 12 J8 — claim→evidence inspector contract journey (real backend).
// Mission→claims linkage uses the existing research_artifact_id filter;
// evidence resolution uses the real LineageService. UI inspector loads
// only for completed missions — the API contract is verified directly
// here, UI coverage rides on the existing ResearchPage inspector.
import { expect, request, test } from '@playwright/test'

const BASE = process.env.RAMA_E2E_BASE_URL ?? 'http://127.0.0.1:8899'
const USER = { username: 'e2e-ri', password: 'e2e-ri-pass-123' }

async function principal(creds = USER, register = false) {
  const context = await request.newContext({ baseURL: BASE })
  if (register) {
    const r = await context.post('/api/auth/register', {
      data: { ...creds, email: `${creds.username}@test.local`,
        first_name: 'E2E', last_name: 'RI',
        confirm_password: creds.password } })
    expect(r.status(), await r.text()).toBe(200)
  }
  const login = await context.post('/api/auth/login', { data: creds })
  expect(login.status(), await login.text()).toBe(200)
  const payload = await login.json()
  return { context, csrf: payload.csrf_token as string }
}
const hdr = (p: { csrf: string }) => ({ 'X-CSRF-Token': p.csrf })

test('J8: claim→evidence lineage — resolve, unresolved, authz, persistence', async () => {
  test.setTimeout(90_000)
  const alice = await principal(USER, true)
  const bob = await principal({ username: 'e2e-ri-bob',
    password: 'e2e-ri-bob-pass-1' }, true)

  // 1. real research mission (draft is enough — claims attach by
  //    research_artifact_id, the same id the synthesis bridge writes)
  const m = await alice.context.post('/api/v5/research/missions', {
    headers: hdr(alice),
    data: { question: 'Does the inspector resolve evidence?',
      title: 'RI mission' } })
  expect(m.status(), await m.text()).toBe(201)
  const mj = await m.json()
  const mid = (mj.mission.mission_id ?? mj.mission.id) as string

  // 2. persisted claim scoped to the mission (research domain)
  const c = await alice.context.post('/api/v5/claims', {
    headers: hdr(alice), data: {
      text: 'The claim ledger records claim-to-evidence links.',
      claim_type: 'fact', origin: 'model_synthesis',
      research_artifact_id: mid, materiality: 'material' } })
  expect(c.status(), await c.text()).toBe(200)
  const claim = (await c.json()).claim
  const cid = claim.claim_id as string
  expect(claim.status).toBe('asserted') // never auto-promoted

  // 3. evidence links: one resolvable-ish reference, one bogus → honest
  //    unresolved/no_resolver (no fabricated resolution)
  for (const [eid, kind, rel] of [
    ['src:nonexistent-source-xyz', 'source_record', 'supports'],
    ['not-a-real-ref-123', 'external_record', 'insufficient'],
  ] as const) {
    const l = await alice.context.post(`/api/v5/claims/${cid}/links`, {
      headers: hdr(alice), data: { evidence_id: eid,
        evidence_kind: kind, relation: rel } })
    expect(l.status(), await l.text()).toBeLessThan(300)
  }

  // 4. claims filtered by research_artifact_id — the mission scope
  const list = await alice.context.get(
    `/api/v5/claims?research_artifact_id=${mid}`)
  const claims = (await list.json()).claims as any[]
  expect(claims.map(x => x.claim_id)).toContain(cid)

  // 5. lineage: honest resolution vocabulary, bounded summary
  const lin = await alice.context.get(`/api/v5/claims/${cid}/lineage`)
  expect(lin.status(), await lin.text()).toBe(200)
  const lj = await lin.json()
  expect(lj.claim.claim_id).toBe(cid)
  expect(lj.links.length).toBe(2)
  const resolutions = lj.links.map((l: any) => l.resolution)
  expect(resolutions).toContain('unresolved') // missing source
  expect(['no_resolver', 'unresolved', 'invalid_urn']).toContain(resolutions[1])
  expect(lj.summary.total).toBe(2)
  // no fabricated "verified" — resolution is per-link data
  for (const l of lj.links) {
    expect(['resolved', 'unresolved', 'no_resolver',
      'invalid_urn']).toContain(l.resolution)
  }

  // 6. persistence: re-GET returns identical lineage (reload-equivalent)
  const lin2 = await alice.context.get(`/api/v5/claims/${cid}/lineage`)
  expect((await lin2.json()).links).toEqual(lj.links)

  // 7. two-principal isolation: bob gets 404 on alice's claim lineage
  const stolen = await bob.context.get(`/api/v5/claims/${cid}/lineage`)
  expect(stolen.status()).toBe(404)
  const stolenLinks = await bob.context.get(`/api/v5/claims/${cid}/links`)
  expect(stolenLinks.status()).toBe(404)
  // and bob's artifact-scoped list does not contain alice's claim
  const bl = await bob.context.get(
    `/api/v5/claims?research_artifact_id=${mid}`)
  expect(((await bl.json()).claims as any[])
    .map(x => x.claim_id)).not.toContain(cid)
})

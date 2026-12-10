// RG-D.2.6/2.8 — missing-asset resilience: delete the stored blob after
// ingestion, then verify the image card degrades to an honest missing
// state while the textual answer stays intact.
//
// RG-D.2.8 fixes:
//  - restoration is verified AFTER it actually runs (the old code checked
//    restoreError before finally ever executed it — dead check);
//  - cleanup failures propagate and never mask the primary test failure;
//  - restoration regenerates the EXACT deleted content-addressed blob set
//    (re-ingest of the deterministic fixtures rewrites identical hashes)
//    and asserts every deleted filename is present again.
import { test, expect } from '@playwright/test'
import { existsSync, readdirSync, unlinkSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { ensureFixtures, waitForSourceIndexed } from './fixtures'
import { fileURLToPath } from 'node:url'
const __dirname = dirname(fileURLToPath(import.meta.url))

const USER = { username: 'e2e-user', password: 'e2e-pass-123' }
const DATA = process.env.RAMA_E2E_DATA ??
  join(__dirname, '..', '..', 'e2e-data')
const BLOB_DIR = join(DATA, 'assets', 'sha256')

const blobFiles = () => (existsSync(BLOB_DIR) ? readdirSync(BLOB_DIR) : [])

// sha256 filenames of the fixture images — the ONLY blobs this test
// may delete. Anything else in the shared dir is another fixture's
// asset and deleting it would be a hidden cross-test dependency.
function expectedBlobHashes(): Set<string> {
  const fxDir = ensureFixtures()
  const imgDir = join(fxDir, 'img')
  const out = new Set<string>()
  for (const f of readdirSync(imgDir)) {
    out.add(createHash('sha256')
      .update(readFileSync(join(imgDir, f))).digest('hex'))
  }
  return out
}

// Ingest one fixture file through the real intake pipeline. Content-
// addressed asset put is idempotent — re-ingesting the deterministic
// fixtures regenerates byte-identical blobs (same sha256 filenames).
async function ingestFixture(request: any, csrf: string,
                             collectionId: string, fxDir: string,
                             file: string) {
  const H = { 'X-CSRF-Token': csrf }
  const src = await request.post('/api/v5/intake/sources',
    { headers: H, data: { kind: 'local_doc',
      uri: join(fxDir, file), name: file } })
  expect(src.status(), `${file} source: ${await src.text()}`).toBe(201)
  const srcBody = await src.json()
  const sid = srcBody.source_id ?? srcBody.source?.source_id
  let documentId: string | null = null
  for (const [action, body] of [
      ['capture', {}], ['import', { collection_id: collectionId }],
      ['index', {}]] as const) {
    const r = await request.post(
      `/api/v5/intake/sources/${sid}/${action}`,
      { headers: H, data: body })
    expect(r.status(), `${file}/${action}: ${await r.text()}`)
      .toBeLessThan(300)
    if (action === 'import') {
      const b = await r.json().catch(() => ({}))
      documentId = b.document_id ?? b.document?.document_id ?? null
    }
  }
  // /index only enqueues v5.intake_index — assets/blobs land when the
  // job completes; wait for the real indexed state, not the enqueue.
  await waitForSourceIndexed(request, sid)
  return { sid, documentId }
}

// Deterministic precondition (RG-I.1.x): POST /index only ENQUEUES
// v5.intake_index when sydney_jobs_v1 is on — it does not mean the
// document is indexed. Poll the real retrieval contract
// (POST /api/v3/knowledge/search) scoped to OUR collection until the
// fixture content is actually retrievable, or fail loudly with
// diagnostics. This replaces the old "any blob exists" heuristic,
// which proved nothing about this fixture's index state.
async function waitForRetrieval(request: any, csrf: string,
                                collectionId: string, query: string,
                                label: string, expectedDocId: string | null) {
  const H = { 'X-CSRF-Token': csrf }
  const deadline = Date.now() + 120_000
  let last: unknown = null
  while (Date.now() < deadline) {
    const r = await request.post('/api/v3/knowledge/search',
      { headers: H, data: { query, collection_ids: [collectionId],
                            limit: 5 } })
    if (r.ok()) {
      const body = await r.json()
      last = { count: (body.results ?? []).length,
               retrieval: body.retrieval }
      const results = body.results ?? []
      const hit = results.some(
        (r: any) => r.document_id === expectedDocId)
      if (results.length > 0 && hit) {
        console.log(`retrieval-precondition OK [${label}]:`,
          JSON.stringify({ ...last,
            doc_ids: results.map((r: any) => r.document_id) }))
        return results
      }
      last = { ...last as object, waiting_for_doc: expectedDocId,
               seen: results.map((r: any) => r.document_id) }
    } else {
      last = { status: r.status(), body: (await r.text()).slice(0, 200) }
    }
    await new Promise(res => setTimeout(res, 2_000))
  }
  throw new Error(
    `retrieval precondition failed for ${label} — query="${query}" ` +
    `collection=${collectionId} last=${JSON.stringify(last)}`)
}

async function restoreAllBlobs(request: any, csrf: string) {
  const fxDir = ensureFixtures()
  const H = { 'X-CSRF-Token': csrf }
  const col = await request.post('/api/knowledge/collections',
    { headers: H, data: { name: `missing-restore-${Date.now()}`,
      scope: 'personal' } })
  expect(col.status(), `restore collection: ${await col.text()}`)
    .toBeLessThan(300)
  const colBody = await col.json()
  const collectionId = colBody.collection_id ?? colBody.collection?.collection_id
  expect(collectionId).toBeTruthy()
  // every image-bearing fixture — records.jsonl alone covers both PNGs,
  // the rest guarantee the full content-addressed set is regenerated
  for (const f of ['multimodal.md', 'records.jsonl', 'report.pdf', 'notes.docx']) {
    await ingestFixture(request, csrf, collectionId, fxDir, f)
  }
  return collectionId
}

test('missing asset degrades honestly, answer survives', async ({ page, request }) => {
  test.setTimeout(300_000)
  const li = await request.post('/api/auth/login', { data: USER })
  expect(li.ok()).toBeTruthy()
  const csrf = (await li.json()).csrf_token

  // ALWAYS ingest our own dedicated fixture — the old "any blob
  // exists" check proved nothing about THIS fixture's source/document/
  // index state, which is exactly the nondeterminism MA flagged.
  const fxDir = ensureFixtures()
  const H = { 'X-CSRF-Token': csrf }
  const col = await request.post('/api/knowledge/collections',
    { headers: H, data: { name: `missing-asset-fixture-${Date.now()}`,
      scope: 'personal' } })
  expect(col.status(), await col.text()).toBeLessThan(300)
  const colBody = await col.json()
  const collectionId = colBody.collection_id ?? colBody.collection?.collection_id
  expect(collectionId).toBeTruthy()
  const ingested = await ingestFixture(request, csrf, collectionId, fxDir, 'multimodal.md')

  // Prove the document is indexed AND retrievable through the real
  // search contract BEFORE deleting anything. The Newton question the
  // UI asks must correspond to this fixture's actual content.
  expect(ingested.documentId,
    'import must return a document_id for the retrieval precondition')
    .toBeTruthy()
  const retrieved = await waitForRetrieval(request, csrf, collectionId,
    'Newton laws of motion gravitation discoveries', 'multimodal.md',
    ingested.documentId!)
  console.log('precondition retrieved:', JSON.stringify(retrieved).slice(0, 400))

  // Ownership-scoped deletion INSIDE the cleanup-protected region:
  // delete ONLY the content-addressed blob(s) for images embedded in
  // OUR multimodal.md fixture. Unrelated blobs are snapshotted and
  // must remain byte-identical; restoration verifies content hashes.
  const expected = expectedBlobHashes()
  const present = blobFiles()
  const unrelated = present.filter(f => !expected.has(f))
  const unrelatedBefore = new Map(unrelated.map(f =>
    [f, createHash('sha256').update(readFileSync(join(BLOB_DIR, f)))
      .digest('hex')]))
  const owned = present.filter(f => expected.has(f))
  expect(owned.length,
    `expected fixture blob(s) present, got: ${present.join(', ')}`)
    .toBeGreaterThan(0)

  let journeyError: unknown = null
  let deleted: string[] = []
  try {
    deleted = owned
    for (const b of deleted) unlinkSync(join(BLOB_DIR, b))
    // prove the intended asset is genuinely gone before the UI journey
    for (const b of deleted) {
      expect(existsSync(join(BLOB_DIR, b)), `${b} still present`)
        .toBe(false)
    }
    // unrelated blobs must be byte-identical after our deletion
    for (const [f, h] of unrelatedBefore) {
      const now = createHash('sha256')
        .update(readFileSync(join(BLOB_DIR, f))).digest('hex')
      expect(now, `unrelated blob ${f} changed`).toBe(h)
    }
    // ask the question in the real UI — card must show missing state,
    // text answer must remain
    await page.goto('/')
    await page.locator('input[autocomplete="username"]').fill(USER.username)
    await page.locator('input[type="password"]').first().fill(USER.password)
    await page.locator('button[type="submit"], button:has-text("Sign in")').first().click()
    const chatsBtn = page.getByRole('button', { name: 'Chats', exact: true }).first()
    await expect(chatsBtn).toBeVisible({ timeout: 60_000 })
    const overlay = page.locator('.command-overlay.onboarding')
    try {
      await overlay.waitFor({ state: 'visible', timeout: 5_000 })
      const skip = page.locator('.onboarding-actions button:has-text("Skip")')
      if (await skip.count()) await skip.first().click()
      await overlay.waitFor({ state: 'hidden', timeout: 5_000 }).catch(() => {})
    } catch { }
    await chatsBtn.click()
    const v5t: string[] = []
    page.on('response', async res => {
      if (res.url().includes('/api/chat/stream')) {
        try { const b = await res.text()
          for (const m of b.matchAll(/event: v5\ndata: (.+)/g)) {
            try { const d = JSON.parse(m[1]); const e = d.event ?? d
              v5t.push(`${e.seq}:${e.type}:${e.data?.type ?? ''}`) } catch {}
          } } catch {}
      }
    })
    const ta = page.locator('textarea[aria-label="Message"]')
    await expect(ta).toBeVisible({ timeout: 30_000 })
    await ta.fill('Tell me about Newton, his life and discoveries.')
    await ta.press('Enter')
    // answer text completes
    await expect.poll(async () =>
      (await page.locator('article.message.assistant').last().innerText()).trim().length,
      { timeout: 90_000 }).toBeGreaterThan(0)
    console.log('V5:', v5t.join(' | '))
    console.log('rb-any:', await page.locator('.rb-image, .rb-image-missing, .rb-gallery').count())
    // The image card has two honest render paths: img mounts then 404s
    // into .rb-image-missing, OR the card resolves missing directly.
    // Both end at the same contract — an honest missing card, never a
    // fabricated image. Wait for either card form first (the old
    // toBeAttached-on-img raced the fast localhost 404 -> onError ->
    // unmount path and flaked in-suite).
    const card = page.locator('.rb-image, .rb-image-missing, .rb-gallery').first()
    await expect(card).toBeVisible({ timeout: 30_000 })
    const cardImg = page.locator('.rb-image img, .rb-gallery img').first()
    if (await cardImg.count()) {
      // force the lazy fetch deterministically — must 404 -> missing
      await cardImg.evaluate((el: HTMLImageElement) => {
        el.loading = 'eager'
        const src = el.src
        el.src = ''
        el.src = src
      })
    }
    // missing-state card appears (img 404 -> onError -> placeholder,
    // or direct missing resolution — same honest end state)
    await expect(page.locator('.rb-image-missing').first())
      .toBeVisible({ timeout: 30_000 })
    // and the text answer is still there
    const txt = await page.locator('article.message.assistant').last().innerText()
    expect(txt.trim().length).toBeGreaterThan(20)
  } catch (e) {
    journeyError = e
  } finally {
    // restore MUST run and MUST be verified — a cleanup failure is a
    // test failure, never a silent pass.
    let restoreError: unknown = null
    try {
      await restoreAllBlobs(request, csrf)
      const restored = blobFiles()
      const missing = deleted.filter(f => !restored.includes(f))
      if (missing.length) {
        throw new Error(
          `blob restoration incomplete — missing: ${missing.join(', ')}`)
      }
      // content-addressed proof: restored bytes must hash to filename
      for (const f of deleted) {
        const h = createHash('sha256')
          .update(readFileSync(join(BLOB_DIR, f))).digest('hex')
        expect(h, `restored blob ${f} content mismatch`).toBe(f)
      }
      // unrelated blobs still byte-identical after everything
      for (const [f, h] of unrelatedBefore) {
        const now = createHash('sha256')
          .update(readFileSync(join(BLOB_DIR, f))).digest('hex')
        expect(now, `unrelated blob ${f} changed post-restore`).toBe(h)
      }
    } catch (e) { restoreError = e }
    if (restoreError) {
      if (journeyError) {
        // preserve BOTH failures — annotate + rethrow the journey error
        // with the cleanup failure attached to the message.
        const msg = journeyError instanceof Error ? journeyError.message : String(journeyError)
        const rmsg = restoreError instanceof Error ? restoreError.message : String(restoreError)
        throw new Error(`${msg}\n[CLEANUP ALSO FAILED] ${rmsg}`)
      }
      throw restoreError
    }
  }
  if (journeyError) throw journeyError
})

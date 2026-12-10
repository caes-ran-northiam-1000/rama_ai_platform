// RG-D.2.3 — boots the REAL FastAPI backend serving the production
// frontend/dist build on an isolated test data root, waits for ready.
import { execFileSync, spawn, type ChildProcess } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { join, dirname, resolve } from 'node:path'
import { resolvePython } from './python'
import { fileURLToPath } from 'node:url'
const __dirname = dirname(fileURLToPath(import.meta.url))
import net from 'node:net'
import { tmpdir } from 'node:os'

const ROOT = join(__dirname, '..', '..')          // rama-platform/
const FRONTEND_DIST = join(ROOT, 'frontend', 'dist')
const BACKEND_DIR = join(ROOT, 'backend')
// portable resolution via e2e/python.ts: RAMA_PYTHON -> project .venv -> python3
const PY = resolvePython()
const PORT = Number(process.env.RAMA_E2E_PORT ?? 8899)
let DATA_ROOT = process.env.RAMA_E2E_DATA ?? ''
let createdTemporaryRoot = false

let server: ChildProcess | null = null

function portFree(port: number): Promise<boolean> {
  return new Promise(resolve => {
    const s = net.createServer()
    s.once('error', () => resolve(false))
    s.once('listening', () => s.close(() => resolve(true)))
    s.listen(port, '127.0.0.1')
  })
}

export default async function globalSetup() {
  if (!existsSync(join(FRONTEND_DIST, 'index.html'))) {
    throw new Error(
      'frontend/dist missing — run `npm run build` in rama-platform/frontend first')
  }
  // Default runs get a disposable OS-temp root. Never wipe a repo-local
  // data directory implicitly; explicit overrides require an ownership mark.
  if (!DATA_ROOT) {
    DATA_ROOT = mkdtempSync(join(tmpdir(), 'rama-v5-e2e-'))
    createdTemporaryRoot = true
    process.env.RAMA_E2E_DATA = DATA_ROOT
  }
  const resolved = resolve(DATA_ROOT)
  const marker = join(resolved, '.rama-e2e-owned')
  if (existsSync(resolved) && !createdTemporaryRoot && !existsSync(marker)) {
    throw new Error(
      `RAMA_E2E_DATA '${resolved}' is not a recognized disposable E2E ` +
      `root (missing .rama-e2e-owned marker) — refusing to delete it. ` +
      `Omit RAMA_E2E_DATA to use a fresh OS-temporary root, or pre-create the marker.`)
  }
  rmSync(resolved, { recursive: true, force: true })
  mkdirSync(resolved, { recursive: true })
  writeFileSync(marker, 'rama e2e disposable data root\n')
  if (createdTemporaryRoot) {
    writeFileSync(join(resolved, '.rama-e2e-temporary'), 'owned by Playwright global setup\n')
  }
  // isolated test config: echo backend, test data root, allowed hosts
  const cfg = {
    paths: {
      users_store: join(DATA_ROOT, 'users'),
      feedback_store: join(DATA_ROOT, 'feedback.tsv'),
      knowledge_store: join(DATA_ROOT, 'corpus'),
    },
    server: { allowed_hosts: ['127.0.0.1', 'localhost', 'testserver'],
              port: PORT, data_root: DATA_ROOT,
              // E2E does many auths per run — lift the per-IP login
              // rate limit for the isolated test backend only.
              login_rate_per_minute: 100000,
              // Isolated fixture users are created through the public
              // registration endpoint; production keeps its normal cap.
              registration_limit_per_hour: 1000,
              api_rate_per_minute: 100000 },
    sydney: {
      // Prompt 10.1: missions need the durable job store; the isolated
      // E2E backend always runs it (echo handlers, no real providers).
      sydney_jobs_v1: true,
      // Prompt 09 acceptance only: opt in for the isolated E2E backend.
      sydney_projects_v1: process.env.RAMA_E2E_PROJECTS !== '0',
      sydney_orgs_v1: process.env.RAMA_E2E_PROJECTS !== '0',
    },
    // model backend is infrastructure-only for deterministic E2E —
    // echo is NOT a genuine provider and is reported as such.
    model: { backend: 'echo', embedding_model: 'echo-hash-64' },
    // RG-D.2.3-A: enable the V5 intake pipeline for fixture ingestion
    v5: {
      source_intake_v1: true, intake_capture_v1: true,
      intake_import_v1: true, intake_index_v1: true,
      knowledge_index_v1: true,
      // FE-04.1: enable durable research missions for E2E (depends on
      // resource_contracts per FlagSpec).
      resource_contracts_v1: true, research_missions_v1: true,
      task_runtime_v2_v1: true, agent_runtime_v1: true,
      // Plan 11 RG-00: canonical content documents for Studio journeys
      content_documents_v1: true,
      // Plan 12: claim ledger + evidence lineage for inspector journeys
      claim_evidence_v1: true, citations_v1: true,
    },
  }
  const cfgPath = join(DATA_ROOT, 'config.json')
  writeFileSync(cfgPath, JSON.stringify(cfg, null, 2))

  // Prompt 10.1: seed one dispatchable agent so the member-facing
  // capability selector has a real, resolvable capability. Uses the real
  // supervisor store — the runtime rehydrates it into the catalog.
  execFileSync(PY, [join(__dirname, 'fixtures_py', 'make_agent_seed.py'),
    DATA_ROOT], { cwd: BACKEND_DIR, stdio: 'inherit' })

  if (!(await portFree(PORT))) {
    throw new Error(`port ${PORT} already in use — set RAMA_E2E_PORT`)
  }
  server = spawn(PY, ['-m', 'rama_server',
                      '--config', cfgPath,
                      'serve', '--host', '127.0.0.1',
                      '--port', String(PORT)],
                 { cwd: BACKEND_DIR, env: { ...process.env },
                   stdio: ['ignore', 'pipe', 'pipe'] })
  // record pid for guaranteed teardown across processes
  if (server.pid) {
    writeFileSync(join(DATA_ROOT, 'backend.pid'), String(server.pid))
  }
  server.stdout?.on('data', d => process.stdout.write(`[api] ${d}`))
  server.stderr?.on('data', d => process.stderr.write(`[api!] ${d}`))

  // wait for readiness
  const deadline = Date.now() + 60_000
  for (;;) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/api/auth/config`)
      if (r.ok) break
    } catch { /* not up yet */ }
    if (Date.now() > deadline) {
      server.kill('SIGKILL')
      throw new Error('backend did not become ready in 60s')
    }
    await new Promise(r => setTimeout(r, 500))
  }

  // cold data root means no users — seed the two E2E principals once per
  // run through the real register endpoint (idempotent: clean root).
  for (const u of [
    { username: 'e2e-user', email: 'e2e@test.local', password: 'e2e-pass-123',
      first_name: 'E2E', last_name: 'User' },
    { username: 'e2e-user2', email: 'e2e2@test.local', password: 'e2e-pass-456',
      first_name: 'E2E', last_name: 'Two' },
  ]) {
    const r = await fetch(`http://127.0.0.1:${PORT}/api/auth/register`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...u, confirm_password: u.password }) })
    if (!r.ok) {
      const txt = await r.text()
      throw new Error(`E2E user seed failed for ${u.username}: ${r.status} ${txt}`)
    }
  }
}

export async function globalTeardown() {
  server?.kill('SIGTERM')
}

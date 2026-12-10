// RG-D.2.3-A — guaranteed teardown: kill the backend spawned by
// global-setup even if setup partially failed or tests crashed.
import { readFileSync, existsSync, rmSync } from 'node:fs'
import { join, dirname, resolve, basename, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { tmpdir } from 'node:os'
const __dirname = dirname(fileURLToPath(import.meta.url))

const DATA_ROOT = process.env.RAMA_E2E_DATA
const PID_FILE = DATA_ROOT ? join(DATA_ROOT, 'backend.pid') : null

export default async function globalTeardown() {
  if (PID_FILE && existsSync(PID_FILE)) {
    try {
      const pid = Number(readFileSync(PID_FILE, 'utf8').trim())
      if (pid > 0) {
        try { process.kill(pid, 'SIGTERM') } catch { /* already gone */ }
        // give it a moment, then SIGKILL if needed
        await new Promise(r => setTimeout(r, 1500))
        try { process.kill(pid, 0); process.kill(pid, 'SIGKILL') } catch { }
      }
    } finally {
      try { rmSync(PID_FILE, { force: true }) } catch { }
    }
  }
  // Clean only the unique OS-temp root created by global setup. Explicit
  // RAMA_E2E_DATA directories remain for inspection and are never removed.
  if (DATA_ROOT && basename(DATA_ROOT).startsWith('rama-v5-e2e-') &&
      resolve(DATA_ROOT).startsWith(`${resolve(tmpdir())}${sep}`) &&
      existsSync(join(DATA_ROOT, '.rama-e2e-temporary'))) {
    rmSync(DATA_ROOT, { recursive: true, force: true })
  }
}

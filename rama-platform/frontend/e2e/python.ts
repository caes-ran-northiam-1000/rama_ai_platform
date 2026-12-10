// Shared portable Python resolution for E2E backend boot + fixtures.
// ONE interpreter satisfies ALL required deps (uvicorn, fastapi,
// fpdf, docx) and is used by both paths — no divergent selection.
// Order: RAMA_PYTHON env -> project .venv -> python3 on PATH.
// No machine-specific absolute paths.
import { existsSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'

const __dirname = dirname(fileURLToPath(import.meta.url))
const PLATFORM = join(__dirname, '..', '..')

const REQUIRED = 'uvicorn, fastapi, fpdf, docx'

function candidates(): string[] {
  return [
    process.env.RAMA_PYTHON,
    join(PLATFORM, '.venv', 'bin', 'python'),
    join(PLATFORM, '.venv', 'bin', 'python3'),
    'python3',
  ].filter(Boolean) as string[]
}

let _resolved: string | null = null

export function resolvePython(): string {
  if (_resolved) return _resolved
  for (const c of candidates()) {
    if (c !== 'python3' && !existsSync(c)) continue
    try {
      execFileSync(c, ['-c', `import ${REQUIRED.replace(/, /g, ', ')}`],
                   { stdio: 'pipe' })
      _resolved = c
      return c
    } catch { /* lacks deps — try next */ }
  }
  throw new Error(
    'No usable Python found for E2E (needs uvicorn, fastapi, fpdf, ' +
    'docx). Set RAMA_PYTHON to a suitable interpreter or create ' +
    'rama-platform/.venv with the backend + document-import extras.')
}

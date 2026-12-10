/**
 * Server-side Pandoc conversion. Mount this behind POST /api/export/pandoc.
 *
 * Safety: pandoc is started with an argument array (no shell), in a fresh temp
 * directory, with raw HTML and raw TeX disabled and --sandbox enabled. Bundle
 * entries are checked for path traversal and size before anything is written,
 * and every run has a timeout. The temp directory is always removed.
 */
import { execFile } from 'node:child_process'
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join, normalize, sep } from 'node:path'
import JSZip from 'jszip'

export type Target = 'latex-pdf' | 'latex' | 'typst'

const MAX_BUNDLE_BYTES = 25 * 1024 * 1024
const MAX_UNPACKED_BYTES = 80 * 1024 * 1024
const MAX_ENTRIES = 500
const RUN_TIMEOUT_MS = 120_000

export interface PandocPlan {
  args: string[]
  output: string
  filename: string
  mime: string
}

export class BadRequestError extends Error {}

/** Rejects absolute paths, parent traversal, backslashes and NUL bytes. */
export function assertSafeEntryPath(name: string): string {
  if (!name || name.includes('\0') || name.includes('\\') || name.startsWith('/') || /^[a-zA-Z]:/.test(name)) {
    throw new BadRequestError(`Unsafe path in bundle: ${JSON.stringify(name)}`)
  }
  const cleaned = normalize(name)
  if (cleaned.split(sep).includes('..') || cleaned.startsWith('..')) {
    throw new BadRequestError(`Unsafe path in bundle: ${JSON.stringify(name)}`)
  }
  return cleaned
}

export function planPandoc(target: Target, title: string): PandocPlan {
  // The title travels as one argument value, so it cannot inject options or shell syntax.
  const common = ['--from=markdown-raw_html-raw_tex', '--standalone', '--sandbox', '--metadata', `title=${title.slice(0, 200)}`]
  if (target === 'latex-pdf') {
    return {
      args: ['document.md', ...common, '--pdf-engine=xelatex', '-o', 'out.pdf'],
      output: 'out.pdf',
      filename: 'document.pdf',
      mime: 'application/pdf',
    }
  }
  if (target === 'latex') {
    return { args: ['document.md', ...common, '--to=latex', '-o', 'out.tex'], output: 'out.tex', filename: 'document.tex', mime: 'application/x-latex' }
  }
  return { args: ['document.md', ...common, '--to=typst', '-o', 'out.typ'], output: 'out.typ', filename: 'document.typ', mime: 'text/plain' }
}

/** Writes the bundle into dir after validating every entry. */
export async function unpackBundle(bundle: Uint8Array, dir: string): Promise<void> {
  if (bundle.byteLength > MAX_BUNDLE_BYTES) throw new BadRequestError('Bundle is too large.')
  const zip = await JSZip.loadAsync(bundle)
  const entries = Object.values(zip.files).filter(entry => !entry.dir)
  if (entries.length > MAX_ENTRIES) throw new BadRequestError('Bundle has too many files.')
  let total = 0
  const planned: { path: string; data: Uint8Array }[] = []
  for (const entry of entries) {
    const safe = assertSafeEntryPath(entry.name)
    const data = await entry.async('uint8array')
    total += data.byteLength
    if (total > MAX_UNPACKED_BYTES) throw new BadRequestError('Bundle expands to too much data.')
    planned.push({ path: join(dir, safe), data })
  }
  if (!planned.some(file => file.path === join(dir, 'document.md'))) {
    throw new BadRequestError('Bundle must contain document.md.')
  }
  for (const file of planned) {
    await mkdir(dirname(file.path), { recursive: true })
    await writeFile(file.path, file.data)
  }
}

function runPandoc(bin: string, args: string[], cwd: string): Promise<void> {
  return new Promise((resolve, reject) => {
    execFile(bin, args, { cwd, timeout: RUN_TIMEOUT_MS, maxBuffer: 4 * 1024 * 1024, windowsHide: true }, (error, _stdout, stderr) => {
      if (error) {
        const detail = String(stderr || error.message).trim().slice(0, 500)
        reject(new Error(`Pandoc failed: ${detail}`))
        return
      }
      resolve()
    })
  })
}

export interface ExportRequestBody {
  target: string
  title: string
  bundle: string
}

export interface ExportResponse {
  filename: string
  mime: string
  data: string
}

/** Handles one request. Returns a JSON-serializable response or throws BadRequestError / Error. */
export async function handlePandocExport(body: ExportRequestBody, options: { pandocBin?: string } = {}): Promise<ExportResponse> {
  if (body.target !== 'latex-pdf' && body.target !== 'latex' && body.target !== 'typst') {
    throw new BadRequestError('Unknown export target.')
  }
  const bundle = Buffer.from(body.bundle, 'base64')
  const plan = planPandoc(body.target, body.title ?? 'Untitled')
  const dir = await mkdtemp(join(tmpdir(), 'rama-pandoc-'))
  try {
    await unpackBundle(new Uint8Array(bundle), dir)
    await runPandoc(options.pandocBin ?? 'pandoc', plan.args, dir)
    const { readFile } = await import('node:fs/promises')
    const output = await readFile(join(dir, plan.output))
    return { filename: plan.filename, mime: plan.mime, data: output.toString('base64') }
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
}

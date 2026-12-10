// RG-D.2.3-A — deterministic multimodal fixtures for the E2E journey.
// Generated under e2e-data/fixtures (test-owned, gitignored).
import { mkdirSync, writeFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { resolvePython } from './python'
const __dirname = dirname(fileURLToPath(import.meta.url))
import { execFileSync } from 'node:child_process'
import zlib from 'node:zlib'

const OUT = process.env.RAMA_E2E_DATA
  ? join(process.env.RAMA_E2E_DATA, 'fixtures')
  : join(__dirname, '..', '..', 'e2e-data', 'fixtures')

// minimal valid PNG (same construction as backend tests)
function chunk(t: string, d: Buffer) {
  const len = Buffer.alloc(4); len.writeUInt32BE(d.length)
  const td = Buffer.concat([Buffer.from(t), d])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(zlib.crc32 ? zlib.crc32(td) : crc32(td))
  return Buffer.concat([len, td, crc])
}
function crc32(buf: Buffer): number {
  let c, table = (crc32 as any).t ?? ((crc32 as any).t = (() => {
    const t = new Uint32Array(256)
    for (let n = 0; n < 256; n++) {
      c = n
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
      t[n] = c >>> 0
    }
    return t
  })())
  c = 0xffffffff
  for (const b of buf) c = table[(c ^ b) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}
export function makePng(w = 8, h = 8, rgb: [number, number, number] = [200, 40, 40]): Buffer {
  const sig = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4)
  ihdr[8] = 8; ihdr[9] = 2 // 8-bit RGB
  const raw = Buffer.alloc(h * (1 + w * 3))
  for (let y = 0; y < h; y++) {
    const row = y * (1 + w * 3)
    raw[row] = 0 // filter none
    for (let x = 0; x < w; x++) {
      const p = row + 1 + x * 3
      raw[p] = rgb[0]; raw[p + 1] = rgb[1]; raw[p + 2] = rgb[2]
    }
  }
  return Buffer.concat([sig, chunk('IHDR', ihdr),
    chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))])
}

export function ensureFixtures(): string {
  mkdirSync(OUT, { recursive: true })
  const imgDir = join(OUT, 'img'); mkdirSync(imgDir, { recursive: true })
  const png = makePng(16, 16, [30, 120, 220])
  writeFileSync(join(imgDir, 'newton.png'), png)
  writeFileSync(join(imgDir, 'diagram.png'), makePng(16, 16, [220, 120, 30]))

  // Markdown: prose + heading + table + code + relative image
  writeFileSync(join(OUT, 'multimodal.md'), `# Newton — Life and Discoveries

Sir Isaac Newton (1643–1727) formulated the laws of motion and universal
gravitation. This record pairs his biography with original imagery.

| Year | Event |
| ---- | ----- |
| 1643 | Born in Woolsthorpe |
| 1687 | *Principia Mathematica* published |
| 1727 | Died in London |

\`\`\`python
def gravity(m1, m2, r):
    return G * m1 * m2 / (r * r)
\`\`\`

## Portrait

![Newton portrait](img/newton.png)

The portrait above is the record-embedded original.
`)

  // JSONL: multiple identified records with image refs
  writeFileSync(join(OUT, 'records.jsonl'), [
    { id: 'rec-newton-1', topic: 'newton', name: 'Isaac Newton',
      text: 'English physicist; laws of motion and gravitation.',
      image: 'img/newton.png' },
    { id: 'rec-newton-2', topic: 'newton', name: 'Principia',
      text: '1687 masterwork on motion and gravity.',
      image: 'img/diagram.png' },
    { id: 'rec-other', topic: 'other', name: 'Unrelated',
      text: 'A record about something else entirely.',
      image: 'img/newton.png' },
  ].map(r => JSON.stringify(r)).join('\n') + '\n')

  // PDF + DOCX via python helper (deterministic)
  const py = resolvePython()
  execFileSync(py, [join(__dirname, 'fixtures_py', 'make_docs.py'),
                    join(OUT, 'report.pdf'), join(imgDir, 'newton.png'),
                    join(OUT, 'notes.docx'), join(imgDir, 'diagram.png')],
               { stdio: 'inherit' })

  return OUT
}

// RG-D.2.7 — ensure at least one asset blob exists in the shared E2E
// data root by ingesting multimodal.md through the real intake path.
// Idempotent: content-addressed put rewrites the same blob.
export async function ensureAssetBlobs(request: any, csrf: string): Promise<void> {
  const { existsSync, readdirSync } = await import('node:fs')
  const { join } = await import('node:path')
  const DATA = process.env.RAMA_E2E_DATA ??
    join(__dirname, '..', '..', 'e2e-data')
  const blobDir = join(DATA, 'assets', 'sha256')
  if (existsSync(blobDir) && readdirSync(blobDir).length > 0) return
  const H = { 'X-CSRF-Token': csrf }
  const fx = ensureFixtures()
  const col = await (await request.post('/api/knowledge/collections',
    { headers: H, data: { name: `blob-ensure-${Date.now()}`, scope: 'personal' } })).json()
  const src = await (await request.post('/api/v5/intake/sources',
    { headers: H, data: { kind: 'local_doc', uri: join(fx, 'multimodal.md'),
      name: 'multimodal.md' } })).json()
  const sid = src.source_id ?? src.source?.source_id
  await request.post(`/api/v5/intake/sources/${sid}/capture`, { headers: H, data: {} })
  await request.post(`/api/v5/intake/sources/${sid}/import`,
    { headers: H, data: { collection_id: col.collection_id ?? col.collection?.collection_id } })
  await request.post(`/api/v5/intake/sources/${sid}/index`, { headers: H, data: {} })
  // /index only ENQUEUES v5.intake_index — assets land when the job
  // finishes. Poll the real contract instead of assuming sync index.
  await waitForSourceIndexed(request, sid)
}

/** Poll intake source until status=indexed (index job completed). */
export async function waitForSourceIndexed(request: any,
    sourceId: string, timeoutMs = 90_000): Promise<void> {
  const deadline = Date.now() + timeoutMs
  for (;;) {
    const r = await request.get(`/api/v5/intake/sources/${sourceId}`)
    if (r.ok()) {
      const b = await r.json()
      const st = b.status ?? b.source?.status
      if (st === 'indexed' || st === 'ready') return
    }
    if (Date.now() > deadline) {
      throw new Error(`source ${sourceId} not indexed within ${timeoutMs}ms`)
    }
    await new Promise(r2 => setTimeout(r2, 1000))
  }
}

/** Poll document assets until at least one exists (index job may lag). */
export async function waitForDocumentAssets(request: any,
    documentId: string, timeoutMs = 90_000): Promise<any[]> {
  const deadline = Date.now() + timeoutMs
  for (;;) {
    const r = await request.get(`/api/v5/documents/${documentId}/assets`)
    if (r.ok()) {
      const b = await r.json()
      if (Array.isArray(b.assets) && b.assets.length > 0) return b.assets
    }
    if (Date.now() > deadline) {
      throw new Error(`document ${documentId} has no assets within ${timeoutMs}ms`)
    }
    await new Promise(r2 => setTimeout(r2, 1000))
  }
}

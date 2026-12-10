// Bundle budget ratchet: sums gzip size of the entry chunk + its static
// imports from dist/.vite/manifest.json and fails if it exceeds budget.json.
import { readFileSync, existsSync } from 'node:fs'
import { gzipSync } from 'node:zlib'
import { join } from 'node:path'

const dist = 'dist'
const manifestPath = join(dist, '.vite/manifest.json')
if (!existsSync(manifestPath)) {
  console.error('No manifest — run `vite build` first.')
  process.exit(2)
}
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
const entry = Object.values(manifest).find((c) => c.isEntry)
if (!entry) { console.error('No entry chunk in manifest.'); process.exit(2) }

const seen = new Set()
const queue = [entry.file]
let total = 0
const files = []
while (queue.length) {
  const f = queue.shift()
  if (seen.has(f)) continue
  seen.add(f)
  const chunk = manifest[Object.keys(manifest).find(k => manifest[k].file === f)]
  const imports = chunk?.imports ?? []
  for (const key of imports) {
    const dep = manifest[key]
    if (dep && !dep.dynamicImports) queue.push(dep.file)
  }
  const css = chunk?.css ?? []
  for (const c of css) files.push(c)
  files.push(f)
}
for (const f of files) {
  const p = join(dist, f)
  if (!existsSync(p)) continue
  total += gzipSync(readFileSync(p)).length
}
const budgetPath = 'perf/budget.json'
const budget = existsSync(budgetPath) ? JSON.parse(readFileSync(budgetPath, 'utf8')) : { entryGzipBytes: 400_000 }
const kb = Math.round(total / 1024)
console.log(`Entry closure gzip: ${kb} KB (budget ${Math.round(budget.entryGzipBytes / 1024)} KB)`)
if (total > budget.entryGzipBytes) {
  console.error(`OVER BUDGET by ${Math.round((total - budget.entryGzipBytes) / 1024)} KB`)
  process.exit(1)
}

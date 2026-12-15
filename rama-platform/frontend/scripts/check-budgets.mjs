#!/usr/bin/env node
/**
 * Budget gate — verifies the production bundle stays inside the budgets
 * declared in libraries.yaml. Run after `npm run build`:
 *
 *   npm run budget
 *
 * Reads eager_budget.initial_bundle_gzip_kb and
 * lazy_chunk_budget_gzip_kb, measures dist/ assets (gzip), and exits 1
 * when a budget is exceeded. Keeps lazy chunks honest as renderers accrete.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { gzipSync } from 'node:zlib'
import { join } from 'node:path'

const ROOT = new URL('..', import.meta.url).pathname
const DIST = join(ROOT, 'dist', 'assets')
const YAML = join(ROOT, 'libraries.yaml')

function budget(key) {
  const m = readFileSync(YAML, 'utf8').match(new RegExp(`${key}:\\s*(\\d+)`))
  if (!m) throw new Error(`libraries.yaml: missing ${key}`)
  return Number(m[1])
}

const INITIAL_KB = budget('initial_bundle_gzip_kb')
const LAZY_KB = budget('lazy_chunk_budget_gzip_kb')

// The entry chunk is the non-hashed "index-*.js" that index.html references;
// everything else under assets/ counts as lazy/vendor.
const html = readFileSync(join(ROOT, 'dist', 'index.html'), 'utf8')
const entryMatch = html.match(/src="([^"]*index-[^"]*\.js)"/)
const entryFile = entryMatch ? join(ROOT, 'dist', entryMatch[1].replace(/^\//, '')) : null

let entryGzip = 0
let lazyMax = { file: '', kb: 0 }
let lazyTotal = 0

for (const name of readdirSync(DIST)) {
  if (!name.endsWith('.js')) continue
  const file = join(DIST, name)
  const gz = gzipSync(readFileSync(file)).length / 1024
  const isEntry = entryFile && file === entryFile
  if (isEntry) {
    entryGzip = gz
  } else {
    lazyTotal += gz
    if (gz > lazyMax.kb) lazyMax = { file: name, kb: gz }
  }
}

// Initial bundle = entry chunk + the small always-loaded support chunks
// (vite browser-external, workers are lazy). Keep it simple: entry + anything
// index.html also preloads.
const preloadFiles = [...html.matchAll(/href="([^"]*\.js)"/g)]
  .map(m => join(ROOT, 'dist', m[1].replace(/^\//, '')))
  .filter(f => { try { statSync(f); return true } catch { return false } })
  .map(file => ({ file: file.replace(join(ROOT, 'dist') + '/', ''), kb: gzipSync(readFileSync(file)).length / 1024 }))
const preloadGzip = preloadFiles.reduce((sum, item) => sum + item.kb, 0)

const initialKb = Math.max(entryGzip, preloadGzip)

console.log(`budget check`)
console.log(`  initial bundle : ${initialKb.toFixed(0)} kB gzip (budget ${INITIAL_KB} kB)`)
console.log(`  largest lazy   : ${lazyMax.file} ${lazyMax.kb.toFixed(0)} kB gzip (budget ${LAZY_KB} kB)`)
console.log(`  lazy total     : ${lazyTotal.toFixed(0)} kB gzip across chunks`)
if (preloadFiles.length) console.log(`  preloaded      : ${preloadFiles.map(item => `${item.file} (${item.kb.toFixed(0)} kB)`).join(', ')}`)

let failed = false
if (initialKb > INITIAL_KB) {
  console.error(`FAIL: initial bundle ${initialKb.toFixed(0)} kB exceeds ${INITIAL_KB} kB`)
  failed = true
}
if (lazyMax.kb > LAZY_KB) {
  console.error(`FAIL: lazy chunk ${lazyMax.file} ${lazyMax.kb.toFixed(0)} kB exceeds ${LAZY_KB} kB`)
  failed = true
}
if (failed) process.exit(1)
console.log('OK: within budgets')

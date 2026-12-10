// focused: both E2E consumers share ONE cached resolver result
import { test, expect } from '@playwright/test'
import { resolvePython } from './python'
import { readFileSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
const __dirname = dirname(fileURLToPath(import.meta.url))

test('python resolver is shared and cached', () => {
  const a = resolvePython()
  const b = resolvePython()
  expect(b).toBe(a) // same cached executable
  // both consumers import the shared function
  for (const f of ['global-setup.ts', 'fixtures.ts']) {
    const src = readFileSync(join(__dirname, f), 'utf8')
    expect(src).toContain("from './python'")
    expect(src).toContain('resolvePython()')
  }
})

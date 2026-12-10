import { copyFileSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const target = resolve(root, 'public/vendor')
mkdirSync(target, { recursive: true })

const assets = [
  ['plotly.js-dist-min/plotly.min.js', 'plotly.min.js'],
  ['mermaid/dist/mermaid.min.js', 'mermaid.min.js'],
  ['3dmol/build/3Dmol.js', '3dmol.js'],
]

for (const [source, destination] of assets) {
  copyFileSync(require.resolve(source), resolve(target, destination))
}

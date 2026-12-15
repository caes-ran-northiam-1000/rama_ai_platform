import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const apiTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8798'
const require = createRequire(import.meta.url)
const vendorFiles = new Map([
  ['/vendor/plotly.min.js', require.resolve('plotly.js-dist-min/plotly.min.js')],
  ['/vendor/mermaid.min.js', require.resolve('mermaid/dist/mermaid.min.js')],
  ['/vendor/3dmol.js', require.resolve('3dmol/build/3Dmol.js')],
])

const localRendererAssets = {
  name: 'rama-local-renderer-assets',
  configureServer(server) {
    server.middlewares.use((req, res, next) => {
      const source = vendorFiles.get(new URL(req.url ?? '/', 'http://localhost').pathname)
      if (!source) return next()
      res.setHeader('Content-Type', 'text/javascript; charset=utf-8')
      res.setHeader('Cache-Control', 'no-cache')
      res.end(readFileSync(source))
    })
  },
}

export default defineConfig({
  plugins: [react(), localRendererAssets],
  build: {
    manifest: true,
    modulePreload: {
      // PDF and Vega are artifact-only renderers. Keep them out of the HTML's
      // eager preload list; their dynamic imports still fetch them on demand.
      resolveDependencies(_filename, deps, { hostType }) {
        if (hostType !== 'html') return deps
        return deps.filter(dep => !dep.includes('pdfjs-') && !dep.includes('vega-'))
      },
    },
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return
          if (/plotly\.js|react-plotly/.test(id)) return 'plotly'
          if (/monaco-editor|@monaco-editor/.test(id)) return 'monaco'
          if (/@codemirror/.test(id)) return 'codemirror'
          if (id.includes('@finos/perspective')) return 'perspective'
          if (/pyodide/.test(id)) return 'pyodide'
          if (/3dmol/.test(id)) return 'molecular'
          if (/maplibre-gl/.test(id)) return 'maplibre'
          if (/mermaid/.test(id)) return 'mermaid'
          if (/cytoscape/.test(id)) return 'cytoscape'
          if (/vega|react-vega/.test(id)) return 'vega'
          if (/pdfjs-dist/.test(id)) return 'pdfjs'
          if (/jspdf|pptxgenjs/.test(id)) return 'document-export'
        }
      },
      // Bound simultaneous module loads so the large lazy renderer graph fits
      // the default Node heap on developer machines.
      maxParallelFileOps: 4,
    }
  },
  worker: { format: 'es' },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: apiTarget, changeOrigin: false }
    }
  },
  preview: {
    proxy: {
      '/api': { target: apiTarget, changeOrigin: false }
    }
  }
})

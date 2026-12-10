import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const apiTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8798'

export default defineConfig({
  plugins: [react()],
  build: {
    manifest: true,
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
        }
      }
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

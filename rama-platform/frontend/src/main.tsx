import React from 'react'
import ReactDOM from 'react-dom/client'
const App = React.lazy(() => import('./App'))
import { markStale } from './artifacts/runtime/buildStatus'
import './styles/index'

// Stale hashed chunks after a deploy: leave uncancelled so lazy() failures
// reach error boundaries; the banner offers a manual reload.
window.addEventListener('vite:preloadError', () => markStale())

// Offline shell (static assets only — API calls always go to network).
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    void navigator.serviceWorker.register('/sw.js').catch(() => {})
  })
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <React.Suspense fallback={<div className="auth-page"><div className="auth-card auth-loading" role="status">Loading Rama workspace…</div></div>}>
      <App />
    </React.Suspense>
  </React.StrictMode>
)

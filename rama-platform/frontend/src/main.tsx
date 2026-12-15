import React from 'react'
import ReactDOM from 'react-dom/client'
import { markStale } from './artifacts/runtime/buildStatus'
import './styles/index'

const App = React.lazy(() => import('./App'))

class BootstrapBoundary extends React.Component<React.PropsWithChildren, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (this.state.failed) return <div className="auth-page"><div className="auth-card" role="alert"><h1>Rama could not load</h1><p>A cached or unavailable app bundle may be preventing startup.</p><button type="button" onClick={() => window.location.reload()}>Reload Rama</button></div></div>
    return this.props.children
  }
}

// Stale hashed chunks after a deploy: leave uncancelled so lazy() failures
// reach the bootstrap boundary and offer a manual recovery action.
window.addEventListener('vite:preloadError', () => markStale())

// Offline shell (static assets only — API calls always go to network).
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    void navigator.serviceWorker.register('/sw.js').catch(() => {})
  })
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BootstrapBoundary>
      <React.Suspense fallback={<div className="auth-page"><div className="auth-card auth-loading" role="status">Loading Rama workspace…</div></div>}>
        <App />
      </React.Suspense>
    </BootstrapBoundary>
  </React.StrictMode>
)

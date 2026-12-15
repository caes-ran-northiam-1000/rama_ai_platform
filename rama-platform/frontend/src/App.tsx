import { AppProvider, useApp } from './lib/store/AppStore'
import { lazy, Suspense } from 'react'

const AppShell = lazy(() => import('./components/layout/AppShell'))
const AuthPage = lazy(() => import('./components/auth/AuthPage'))
const ConfirmDialog = lazy(() => import('./components/common/ConfirmDialog'))
const LiveAnnouncer = lazy(() => import('./components/chat/LiveAnnouncer'))
const Environment = lazy(() => import('./components/common/Environment'))
const SharedArtifactLazy = lazy(() => import('./components/SharedArtifact'))

function shareTokenFromPath(): string | null {
  const m = /^\/share\/([A-Za-z0-9_-]{10,})\/?$/.exec(window.location.pathname)
  return m ? m[1] : null
}

function Gate() {
  const a = useApp()
  const shareToken = shareTokenFromPath()
  if (shareToken) {
    return (
      <Suspense fallback={<div className="auth-page"><div className="auth-card auth-loading" role="status">Loading shared artifact…</div></div>}>
        <SharedArtifactLazy token={shareToken} />
      </Suspense>
    )
  }
  if (!a.authReady) {
    return <div className="auth-page"><div className="auth-card auth-loading" role="status">Connecting to Rama…</div></div>
  }
  if (!a.user) {
    return <Suspense fallback={<div className="auth-page"><div className="auth-card auth-loading" role="status">Loading sign-in…</div></div>}><AuthPage /></Suspense>
  }
  return <Suspense fallback={<div className="page" role="status">Opening workspace…</div>}><AppShell /></Suspense>
}

export default function App() {
  return (
    <AppProvider>
      <Gate />
      <Suspense fallback={null}>
        <ConfirmDialog />
        <LiveAnnouncer />
        <Environment />
      </Suspense>
    </AppProvider>
  )
}

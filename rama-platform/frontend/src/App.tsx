import { AppProvider, useApp } from './lib/store/AppStore'
import AppShell from './components/layout/AppShell'
import AuthPage from './components/auth/AuthPage'
import ConfirmDialog from './components/common/ConfirmDialog'
import LiveAnnouncer from './components/chat/LiveAnnouncer'
import Environment from './components/common/Environment'
import { lazy, Suspense } from 'react'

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
  if (!a.user) return <AuthPage />
  return <AppShell />
}

export default function App() {
  return (
    <AppProvider>
      <Gate />
      <ConfirmDialog />
      <LiveAnnouncer />
      <Environment />
    </AppProvider>
  )
}

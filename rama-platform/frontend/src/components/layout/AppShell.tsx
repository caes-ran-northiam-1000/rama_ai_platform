import { Suspense, lazy, useEffect, useRef, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import Sidebar from './Sidebar'
import TopBar from './TopBar'
// RightPanel pulls the markdown/KaTeX stack — keep it out of the entry chunk.
const RightPanel = lazy(() => import('./RightPanel'))
const ArtifactWorkspace = lazy(() => import('../chat/ArtifactWorkspace'))
import { surfaceComponent } from '../../lib/navigation/surfaces'
import SurfaceErrorBoundary from '../common/SurfaceErrorBoundary'
import CommandPalette from '../command/CommandPalette'
import Toast from '../common/Toast'
import Onboarding from '../common/Onboarding'
import OfflineBanner from '../common/OfflineBanner'
import StaleBuildBanner from '../common/StaleBuildBanner'
import ShortcutsDialog from '../common/ShortcutsDialog'

// RG-I.0: the typed surface registry owns view→component mapping.
const Surface = () => {
  const a = useAppActions()
  const st = useAppState(s => ({ commandOpen: s.commandOpen, onboardingOpen: s.onboardingOpen, prefs: s.prefs, rightOpen: s.rightOpen, rightWidth: s.rightWidth, sidebarOpen: s.sidebarOpen, view: s.view }))
  
  const Def = surfaceComponent(st.view)
  return <Def.component />
}

const MOBILE_QUERY = '(max-width: 900px)'

/**
 * The right-hand research panel was permanently disabled
 * (RIGHT_PANEL_ENABLED = false) and has been removed from the shell, along
 * with its resize handle. RightPanel.tsx is no longer rendered and can be
 * deleted or restored when the feature returns.
 */
export default function AppShell() {
  const a = useAppActions()
  const st = useAppState(s => ({ commandOpen: s.commandOpen, onboardingOpen: s.onboardingOpen, prefs: s.prefs, rightOpen: s.rightOpen, rightWidth: s.rightWidth, sidebarOpen: s.sidebarOpen, view: s.view }))
  
  // Handlers read the latest state through a ref, so the keyboard listener
  // is bound once instead of being re-attached on every state change.
  const latest = useRef(a)
  latest.current = a

  const [shortcutsOpen, setShortcutsOpen] = useState(false)
  const mainRef = useRef<HTMLElement>(null)
  const firstView = useRef(true)

  // ---- global keyboard shortcuts (keep in sync with ShortcutsDialog) ----
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const s = latest.current
      if (s.pendingConfirm) return // a confirm dialog owns the keyboard

      const target = event.target as HTMLElement | null
      const typing = !!target && (/^(input|textarea|select)$/i.test(target.tagName) || target.isContentEditable)
      const mod = event.metaKey || event.ctrlKey
      const key = event.key.toLowerCase()

      if (mod && !event.altKey && key === 'k') {
        event.preventDefault()
        s.setCommandOpen(!s.commandOpen)
        return
      }
      // Alt+Shift+N is reliable; Mod+N is kept as a best effort (browsers
      // usually reserve it for "new window").
      if ((event.altKey && event.shiftKey && event.code === 'KeyN') || (mod && !event.shiftKey && !event.altKey && key === 'n')) {
        event.preventDefault()
        void s.newThread()
        return
      }
      if (mod && event.key === '\\') {
        event.preventDefault()
        s.setSidebar(!s.sidebarOpen)
        return
      }
      if (!typing && !mod && !event.altKey && event.key === '?') {
        event.preventDefault()
        setShortcutsOpen(true)
        return
      }
      // Fallback only: dialogs close themselves through useFocusTrap.
      if (event.key === 'Escape' && s.commandOpen) s.setCommandOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Palette / account menu / Home footer ask for the shortcut sheet by event.
  useEffect(() => {
    const open = () => setShortcutsOpen(true)
    window.addEventListener('rama:show-shortcuts', open)
    return () => window.removeEventListener('rama:show-shortcuts', open)
  }, [])

  // Collapse the drawer when the viewport shrinks to mobile width.
  useEffect(() => {
    const mq = window.matchMedia(MOBILE_QUERY)
    const onChange = (event: MediaQueryListEvent) => { if (event.matches) latest.current.setSidebar(false) }
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  // After navigating to another surface, move focus to the page so keyboard
  // and screen-reader users start at the top of the new content.
  useEffect(() => {
    if (firstView.current) { firstView.current = false; return }
    mainRef.current?.focus({ preventScroll: true })
  }, [st.view])

  return (
    <div className="app">
      <a
        className="skip-link"
        href="#main-content"
        onClick={event => { event.preventDefault(); mainRef.current?.focus() }}
      >
        Skip to main content
      </a>

      <OfflineBanner />
      <StaleBuildBanner />
      <Sidebar />
      {st.sidebarOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => a.setSidebar(false)} />}

      <div className="main">
        <TopBar />
        <main className="content edge-fade" id="main-content" tabIndex={-1} ref={mainRef} key={st.view}>
          <Suspense fallback={<div className="page" role="status" aria-live="polite">Opening workspace…</div>}>
            {/* key resets the boundary per surface so one page's crash can't
                poison the next page the user opens */}
            <SurfaceErrorBoundary key={st.view}><Surface /></SurfaceErrorBoundary>
          </Suspense>
        </main>
      </div>

      {st.view === 'chat' && st.prefs.canvasOpen && (
        <Suspense fallback={null}><ArtifactWorkspace onClose={() => a.setPref('canvasOpen', false)} /></Suspense>
      )}

      {st.rightOpen && <div className="resize-handle" role="separator" tabIndex={0} aria-label="Resize research panel" aria-orientation="vertical" aria-valuemin={320} aria-valuemax={780} aria-valuenow={st.rightWidth} onKeyDown={event => {
        if (event.key === 'ArrowLeft') { event.preventDefault(); a.setRightWidth(Math.min(780, st.rightWidth + 16)) }
        if (event.key === 'ArrowRight') { event.preventDefault(); a.setRightWidth(Math.max(320, st.rightWidth - 16)) }
      }} onMouseDown={event => {
        event.preventDefault(); const startX = event.clientX, startWidth = st.rightWidth
        const move = (e: MouseEvent) => a.setRightWidth(Math.min(780, Math.max(320, startWidth - (e.clientX - startX))))
        const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up) }
        window.addEventListener('mousemove', move); window.addEventListener('mouseup', up)
      }} />}
      {st.rightOpen && <Suspense fallback={null}><RightPanel /></Suspense>}
      {st.commandOpen && <CommandPalette onClose={() => a.setCommandOpen(false)} />}
      {shortcutsOpen && <ShortcutsDialog onClose={() => setShortcutsOpen(false)} />}
      {st.onboardingOpen && <Onboarding />}
      <Toast />
    </div>
  )
}

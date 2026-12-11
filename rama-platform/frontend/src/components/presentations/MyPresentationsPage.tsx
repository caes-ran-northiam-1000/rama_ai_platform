import { useEffect, useMemo, useState } from 'react'
import {
  SlidesDeckList,
  SlidesEditor,
  SlidesPresent,
  SlidesPresenterConsole,
} from '../../slides'
import type { Id } from '../../slides/core/types'
import { useAppState } from '../../lib/store/AppStore'
import { createRamaArtifactStorage } from '../../slides/adapters/storage/ramaArtifactStorage'
import './presentations.css'

type PresentationsScreen =
  | { type: 'library' }
  | { type: 'editor'; deckId: Id }
  | { type: 'present'; deckId: Id; slideIndex: number }
  | { type: 'console'; deckId: Id }

export default function MyPresentationsPage() {
  const { userId } = useAppState(state => ({ userId: state.user?.user_id ?? 'local' }))
  const storage = useMemo(() => createRamaArtifactStorage(userId), [userId])
  const [screen, setScreen] = useState<PresentationsScreen>({ type: 'library' })
  const [syncStatus, setSyncStatus] = useState(storage.syncStatus())
  const [syncError, setSyncError] = useState(storage.syncError())
  const features = useMemo(() => ({
    exportPptx: true,
    exportPdf: true,
    fileSystemAccess: typeof window !== 'undefined'
      && 'showSaveFilePicker' in window
      && 'showOpenFilePicker' in window,
  }), [])

  useEffect(() => () => storage.close(), [storage])
  useEffect(() => storage.subscribeSync(() => {
    setSyncStatus(storage.syncStatus())
    setSyncError(storage.syncError())
  }), [storage])
  useEffect(() => {
    if (screen.type !== 'library') return
    const sync = () => {
      if (document.visibilityState === 'visible') void storage.sync()
    }
    void storage.sync()
    const timer = window.setInterval(sync, 30_000)
    window.addEventListener('focus', sync)
    window.addEventListener('online', sync)
    document.addEventListener('visibilitychange', sync)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', sync)
      window.removeEventListener('online', sync)
      document.removeEventListener('visibilitychange', sync)
    }
  }, [screen.type, storage])

  return (
    <div className="page mypresentations-page">
      <div className="mypresentations-workspace">
        <div className={`mypresentations-syncbar${syncStatus === 'error' ? ' is-error' : ''}`} role="status" aria-live="polite">
          <span>{syncError || (syncStatus === 'syncing' ? 'Syncing presentations to Rama…'
            : syncStatus === 'synced' ? 'Presentations are saved to Rama and synced across devices.'
              : 'Presentations will sync with Rama when online.')}</span>
          {syncStatus === 'error' && <button type="button" onClick={() => void storage.sync()}>Retry sync</button>}
        </div>
        {screen.type === 'library' && (
          <SlidesDeckList
            storage={storage}
            onOpen={deckId => setScreen({ type: 'editor', deckId })}
            onPresent={deckId => setScreen({ type: 'present', deckId, slideIndex: 0 })}
            onPresentWithNotes={deckId => setScreen({ type: 'console', deckId })}
          />
        )}
        {screen.type === 'editor' && (
          <SlidesEditor
            key={screen.deckId}
            deckId={screen.deckId}
            storage={storage}
            features={features}
            onExit={() => setScreen({ type: 'library' })}
            onPresent={slideIndex => setScreen({ type: 'present', deckId: screen.deckId, slideIndex })}
            onOpenDeck={deckId => setScreen({ type: 'editor', deckId })}
          />
        )}
        {screen.type === 'present' && (
          <SlidesPresent
            key={`${screen.deckId}:${screen.slideIndex}`}
            deckId={screen.deckId}
            storage={storage}
            startAt={screen.slideIndex}
            onExit={() => setScreen({ type: 'editor', deckId: screen.deckId })}
          />
        )}
        {screen.type === 'console' && (
          <SlidesPresenterConsole
            key={screen.deckId}
            deckId={screen.deckId}
            storage={storage}
            onExit={() => setScreen({ type: 'library' })}
          />
        )}
      </div>
    </div>
  )
}

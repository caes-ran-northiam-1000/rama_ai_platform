import { useEffect, useState } from 'react'
import { api } from '../lib/api/client'
import { ArtifactPreview } from './chat/artifactRegistry'
import { toCanvasItem } from '../lib/chat/canvas'
import type { Artifact } from '../types'

/** Public read-only artifact view for /share/:token links. No auth required —
 *  the token itself is the capability (server resolves and revokes it). */
export default function SharedArtifact({ token }: { token: string }) {
  const [artifact, setArtifact] = useState<(Artifact & { shared?: boolean }) | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let cancelled = false
    api.artifacts.getShared(token)
      .then(a => { if (!cancelled) setArtifact(a) })
      .catch(e => { if (!cancelled) setError(e instanceof Error ? e.message : 'This share link is unavailable.') })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [token])

  const item = artifact ? toCanvasItem(artifact) : null

  return (
    <div className="share-page">
      <header className="share-header">
        <span className="share-brand">Rama</span>
        <span className="share-badge">Shared artifact · read-only</span>
      </header>
      <main className="share-body">
        {loading && <p role="status">Loading shared artifact…</p>}
        {error && <p role="alert" className="share-error">{error}</p>}
        {artifact && item && (
          <article className="share-artifact">
            <h1>{artifact.title}</h1>
            <ArtifactPreview item={item} content={artifact.content} dark={false} />
            <footer className="share-footer">
              Shared via Rama · {new Date(artifact.updatedAt).toLocaleDateString()}
            </footer>
          </article>
        )}
      </main>
    </div>
  )
}

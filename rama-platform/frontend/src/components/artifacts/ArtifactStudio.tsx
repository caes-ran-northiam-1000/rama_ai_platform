import { useMemo, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import { selectThreadItems, canvasKindLabel } from '../../lib/chat/canvas'
import { filterArtifacts } from '../../lib/artifacts/artifact-library'
import { clockTime } from '../../lib/chat/time'
import ArtifactEditor from './ArtifactEditor'
import ArtifactExportCenter from './ArtifactExportCenter'
import ArtifactRelationshipMap from './ArtifactRelationshipMap'
import './artifacts.css'

export default function ArtifactStudio() {
  const app = useAppActions()
  const st = useAppState(s => ({ artifacts: s.artifacts }))
  
  const [query, setQuery] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const items = useMemo(() => selectThreadItems(st.artifacts, null), [st.artifacts])
  const filtered = useMemo(() => filterArtifacts(st.artifacts, { query }), [st.artifacts, query])
  const selected = items.find(item => item.id === selectedId) ?? items[0] ?? null

  return (
    <div className="artifact-studio">
      <header className="artifact-studio-head">
        <div>
          <span className="artifact-eyebrow">Workspace</span>
          <h1>Artifact Studio</h1>
          <p>{items.length} artifact{items.length === 1 ? '' : 's'} in the local workspace store</p>
        </div>
        <div className="artifact-studio-tools">
          <input value={query} onChange={event => setQuery(event.target.value)} placeholder="Search artifacts…" aria-label="Search artifacts" />
        </div>
      </header>

      <div className="artifact-layout">
        <aside className="artifact-list" aria-label="Artifact library">
          {filtered.length ? filtered.map(artifact => {
            const item = items.find(candidate => candidate.id === artifact.id)
            return (
              <button key={artifact.id} type="button" className={`artifact-list-item${selected?.id === artifact.id ? ' is-active' : ''}`} onClick={() => setSelectedId(artifact.id)}>
                <strong>{artifact.title}</strong>
                <small>{item ? canvasKindLabel(item.canvasKind) : artifact.kind} · {clockTime(artifact.updatedAt)}</small>
              </button>
            )
          }) : <p className="artifact-muted">No artifacts match this search.</p>}
        </aside>

        <div className="artifact-detail">
          <ArtifactEditor artifact={selected} />
          <ArtifactExportCenter selected={selected} artifacts={st.artifacts} onPreview={artifact => setSelectedId(artifact.id)} />
          <ArtifactRelationshipMap selected={selected} artifacts={st.artifacts} onSelect={artifact => setSelectedId(artifact.id)} />
        </div>
      </div>
    </div>
  )
}

import { useMemo } from 'react'
import type { Artifact } from '../../types'
import { getLineage, getReferences, saveState, syncState } from '../../lib/artifacts/workspace-states'
import { childrenOf, getArtifactMetrics } from '../../lib/artifacts/artifact-library'
import { canvasKindLabel, canvasKindOf } from '../../lib/chat/canvas'
import { clockTime } from '../../lib/chat/time'
import Icon, { type IconName } from '../common/Icon'
import './artifacts.css'

interface ArtifactRelationshipMapProps {
  selected: Artifact | null
  artifacts: Artifact[]
  onSelect?: (artifact: Artifact) => void
}

function stateIcon(state: string): IconName {
  if (state === 'dirty' || state === 'failed') return 'help'
  if (state === 'syncing' || state === 'pending') return 'refresh'
  return 'check'
}

function ArtifactNode({ artifact, active, onSelect }: { artifact: Artifact; active?: boolean; onSelect?: (artifact: Artifact) => void }) {
  const item = { ...artifact, canvasKind: canvasKindOf(artifact) }
  const state = syncState(artifact)
  return (
    <button type="button" className={`artifact-node${active ? ' is-active' : ''}`} onClick={() => onSelect?.(artifact)}>
      <span className="artifact-node-icon"><Icon name={stateIcon(state)} size={12} /></span>
      <span className="artifact-node-copy">
        <strong>{artifact.title}</strong>
        <small>{canvasKindLabel(item.canvasKind)} · {clockTime(artifact.updatedAt)}</small>
      </span>
    </button>
  )
}

export default function ArtifactRelationshipMap({ selected, artifacts, onSelect }: ArtifactRelationshipMapProps) {
  const lineage = useMemo(() => selected ? getLineage(selected, artifacts) : [], [selected, artifacts])
  const references = useMemo(() => selected ? getReferences(selected, artifacts) : [], [selected, artifacts])
  const derived = useMemo(() => selected ? childrenOf(selected, artifacts) : [], [selected, artifacts])

  if (!selected) {
    return <section className="artifact-map artifact-empty"><p>Select an artifact to inspect its relationship map.</p></section>
  }

  const metrics = getArtifactMetrics(selected)
  const state = syncState(selected)
  const save = saveState(selected)

  return (
    <section className="artifact-map" aria-label="Artifact relationship map">
      <div className="artifact-map-head">
        <div>
          <span className="artifact-eyebrow">Relationship map</span>
          <h3>{selected.title}</h3>
        </div>
        <span className={`artifact-map-state is-${state}`}><Icon name={stateIcon(state)} size={12} />{state}</span>
      </div>

      <div className="artifact-map-grid">
        <div className="artifact-map-column">
          <div className="artifact-map-label">Sources</div>
          {lineage.length ? lineage.map(artifact => <ArtifactNode key={artifact.id} artifact={artifact} onSelect={onSelect} />) : <p className="artifact-muted">None</p>}
        </div>
        <div className="artifact-map-column is-selected">
          <div className="artifact-map-label">Selected</div>
          <ArtifactNode artifact={selected} active />
          <div className="artifact-map-metrics">
            <span>{metrics.versions} version{metrics.versions === 1 ? '' : 's'}</span>
            <span>{metrics.lines} lines</span>
            <span>{metrics.characters.toLocaleString()} chars</span>
            <span>{save}</span>
          </div>
        </div>
        <div className="artifact-map-column">
          <div className="artifact-map-label">Derived</div>
          {derived.length ? derived.map(artifact => <ArtifactNode key={artifact.id} artifact={artifact} onSelect={onSelect} />) : <p className="artifact-muted">None</p>}
        </div>
        <div className="artifact-map-column">
          <div className="artifact-map-label">References</div>
          {references.length ? references.map(relation => <ArtifactNode key={relation.id} artifact={relation.artifact} onSelect={onSelect} />) : <p className="artifact-muted">None</p>}
        </div>
      </div>
    </section>
  )
}

/**
 * ContextSettingsPopover — the scope/depth selector popover that lets users
 * control knowledge context (all/selected/none) and response depth.
 */
import { useEffect, useState } from 'react'
import { api } from '../../lib/api/client'
import Icon from '../common/Icon'
import { usePopover } from './usePopover'
import { DEPTH_LABEL, type ComposerContext, type Depth, type ScopeMode } from './constants'

interface Collection {
  collection_id: string
  name?: string
  description?: string
  documents?: number
  chunks?: number
}

interface ContextSettingsPopoverProps {
  ctx: ComposerContext
  updateCtx: (patch: Partial<ComposerContext>) => void
  projectId: string
}

export function ContextSettingsPopover({
  ctx,
  updateCtx,
  projectId,
}: ContextSettingsPopoverProps) {
  const popover = usePopover({ arrowNav: false })
  const [collections, setCollections] = useState<Collection[]>([])
  const { depth, scopeMode, selected: selectedCollections } = ctx

  // Fetch authorized collections once on mount
  useEffect(() => {
    void api.intake.collections()
      .then(rows => setCollections(rows as unknown as Collection[]))
      .catch(() => setCollections([]))
  }, [])

  const scopeSummary =
    scopeMode === 'all'
      ? 'All sources'
      : scopeMode === 'none'
        ? 'No library'
        : `${selectedCollections.length} collection${selectedCollections.length === 1 ? '' : 's'}`
  const contextSummary =
    depth === 'auto' ? scopeSummary : `${scopeSummary} · ${DEPTH_LABEL[depth]}`

  return (
    <div className="menu-wrap" ref={popover.wrapRef}>
      <button
        ref={popover.btnRef}
        type="button"
        className="composer-chip"
        aria-haspopup="dialog"
        aria-expanded={popover.open}
        title="Knowledge context and response depth"
        onClick={() => popover.setOpen(o => !o)}
      >
        <Icon name="sources" size={12} /> <span>{contextSummary}</span> <Icon name="chevron-down" size={10} />
      </button>
      {popover.open && (
        <div
          className="menu-pop up"
          role="dialog"
          aria-label="Context and depth"
          style={{ minWidth: 260, display: 'grid', gap: 6, padding: 10 }}
        >
          <label className="menu-field">
            Knowledge context
            <select
              className="input"
              value={scopeMode}
              aria-label="Knowledge context scope"
              onChange={event => updateCtx({ scopeMode: event.target.value as ScopeMode })}
            >
              <option value="all">All authorized collections</option>
              <option value="selected">Selected collections</option>
              <option value="none">No Library context</option>
            </select>
          </label>

          {scopeMode === 'selected' && (
            <fieldset
              className="menu-field"
              aria-label="Selected collection scope"
              style={{ border: 0, margin: 0, minWidth: 0 }}
            >
              <legend style={{ padding: 0, fontSize: 12 }}>Use only these collections</legend>
              {collections.map(collection => (
                <label
                  key={collection.collection_id}
                  style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: 13, color: 'var(--text-2)', padding: '4px 0' }}
                >
                  <input
                    type="checkbox"
                    checked={selectedCollections.includes(collection.collection_id)}
                    onChange={event =>
                      updateCtx({
                        selected: event.target.checked
                          ? [...selectedCollections, collection.collection_id]
                          : selectedCollections.filter(id => id !== collection.collection_id),
                      })
                    }
                  />
                  <span style={{ display: 'grid', gap: 2 }}>
                    <strong>{collection.name ?? collection.collection_id}</strong>
                    {collection.description && <span className="muted" style={{ fontSize: 11 }}>{collection.description}</span>}
                    {(collection.documents != null || collection.chunks != null) &&
                      <span className="muted" style={{ fontSize: 10 }}>
                        {collection.documents ?? 0} documents · {collection.chunks ?? 0} chunks
                      </span>}
                  </span>
                </label>
              ))}
              {!collections.length && (
                <span className="muted">No authorized collections are available.</span>
              )}
              {!!collections.length && selectedCollections.length === 0 && (
                <span className="muted">
                  No collection selected; this message will not retrieve Library documents.
                </span>
              )}
            </fieldset>
          )}

          <label className="menu-field">
            Response depth
            <select
              className="input"
              value={depth}
              aria-label="Response depth selector"
              onChange={event => updateCtx({ depth: event.target.value as Depth })}
            >
              {(Object.keys(DEPTH_LABEL) as Depth[]).map(d => (
                <option key={d} value={d}>{DEPTH_LABEL[d]}</option>
              ))}
            </select>
          </label>

          {projectId && (
            <p className="muted" style={{ fontSize: 12, margin: '2px 10px' }}>
              This conversation is project-linked. Authorized project collections apply when
              project references are enabled; otherwise the scope above applies.
            </p>
          )}
        </div>
      )}
    </div>
  )
}

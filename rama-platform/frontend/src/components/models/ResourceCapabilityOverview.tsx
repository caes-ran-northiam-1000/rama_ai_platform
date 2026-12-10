type CapabilitySummary = { id: string; kind: string; provider: string; status: string; enabled?: boolean | null; locality: string; data_class_ceiling: string }
type ProviderSummary = { name: string; source: string; locality: string; health: string; capabilities: string[] }
type Snapshot = { schema_version: string; capabilities: CapabilitySummary[]; providers: ProviderSummary[]; counts: Record<string, number> }

const HEALTH_LABEL: Record<string, string> = {
  ready: 'Ready', 'not-probed': 'Not probed', degraded: 'Degraded',
  unavailable: 'Unavailable', unknown: 'Unknown',
}

export default function ResourceCapabilityOverview({ snapshot, loading, onRefresh }: {
  snapshot: Snapshot | null; loading: boolean; onRefresh: () => void
}) {
  const capsById = new Map((snapshot?.capabilities ?? []).map(cap => [cap.id, cap]))
  return <section className="card md-stack md-capability-overview" aria-label="Live model and compute capabilities">
    <div className="md-row between">
      <div><h2 className="card-title">Live capabilities &amp; resource health</h2>
        <p className="md-mu md-sm">This catalog combines live model, media, compute, and connector capabilities. Remote provider status is cached and is not probed during refresh.</p></div>
      <button className="btn sm" type="button" onClick={onRefresh} disabled={loading}>{loading ? 'Refreshing…' : 'Refresh'}</button>
    </div>
    {!snapshot ? <p className="md-mu md-sm" role="status">Capability catalog is unavailable. Check that the V5 capability registry is enabled for this server.</p> : <>
      <div className="md-capability-counts" aria-label="Capability totals">
        <span><b>{snapshot.counts.available ?? 0}</b> available</span>
        <span><b>{snapshot.counts.unavailable ?? 0}</b> unavailable</span>
        <span><b>{snapshot.counts.declared_only ?? 0}</b> declared only</span>
        <span><b>{snapshot.providers.length}</b> providers</span>
      </div>
      <div className="md-capability-providers">
        {snapshot.providers.map(provider => {
          const capabilities = provider.capabilities.map(id => capsById.get(id)).filter((cap): cap is CapabilitySummary => Boolean(cap))
          return <article className="md-capability-provider" key={provider.name}>
            <div className="md-provider-heading"><strong>{provider.name}</strong>
              <span className={`md-live-badge ${provider.health === 'ready' ? 'ready' : ''}`}>{HEALTH_LABEL[provider.health] ?? provider.health}</span></div>
            <div className="md-provider-meta">{provider.locality} · {capabilities.map(cap => cap.kind).join(', ') || 'No advertised capability'}</div>
          </article>
        })}
      </div>
      <details className="md-capability-details"><summary>Inspect capability contract</summary>
        <ul>{snapshot.capabilities.map(cap => <li key={cap.id}>
          <code>{cap.id}</code><span>{cap.status}{cap.enabled === false ? ' · feature disabled' : ''} · {cap.data_class_ceiling} data</span>
        </li>)}</ul>
      </details>
    </>}
  </section>
}

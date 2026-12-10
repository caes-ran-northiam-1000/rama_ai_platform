import { useStaleBuild } from '../../artifacts/runtime/buildStatus'

export default function StaleBuildBanner() {
  const stale = useStaleBuild()
  if (!stale) return null
  return (
    <div role="status" style={{
      position: 'fixed', bottom: 16, left: '50%', transform: 'translateX(-50%)',
      zIndex: 9999, display: 'flex', gap: 10, alignItems: 'center',
      padding: '8px 14px', borderRadius: 10, fontSize: 13,
      background: 'var(--surface-2, #1e293b)', color: 'var(--text, #e2e8f0)',
      border: '1px solid var(--border, #334155)', boxShadow: '0 8px 24px rgb(0 0 0 / 0.25)',
    }}>
      <span>A new version is available.</span>
      <button
        type="button"
        onClick={() => window.location.reload()}
        style={{ padding: '4px 10px', borderRadius: 6, border: '1px solid currentColor', background: 'transparent', color: 'inherit', cursor: 'pointer', fontSize: 12 }}
      >
        Reload
      </button>
    </div>
  )
}

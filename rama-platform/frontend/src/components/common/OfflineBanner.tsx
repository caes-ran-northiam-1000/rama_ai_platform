import { useAppSelector } from '../../lib/store/AppStore'

// Offline notice only — failed sends surface as subtle queued rows inside
// the conversation itself (see ChatView), not as banners.
export default function OfflineBanner() {
  const offline = useAppSelector(s => s.offline)
  if (!offline) return null
  return <div className="offline-banner" role="status">You are offline. Drafts are saved locally.</div>
}

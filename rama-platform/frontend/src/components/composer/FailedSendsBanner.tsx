/**
 * FailedSendsBanner — shows a banner when messages failed to send, with a
 * retry button. Appears above the composer.
 */
import Icon from '../common/Icon'

interface FailedSendsBannerProps {
  count: number
  onRetry: () => void
}

export function FailedSendsBanner({ count, onRetry }: FailedSendsBannerProps) {
  if (count === 0) return null

  return (
    <div className="failed-sends-banner" role="alert" aria-live="polite">
      <Icon name="bell" size={14} />
      <span>
        {count} message{count > 1 ? 's' : ''} failed to send.
      </span>
      <button type="button" className="text-button" onClick={onRetry}>
        Retry
      </button>
    </div>
  )
}
